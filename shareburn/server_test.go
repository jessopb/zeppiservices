package main

import (
	"bytes"
	"io"
	"log/slog"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type fixture struct {
	*testing.T
	server *server
	store  *store
	url    string
	clock  atomic.Int64 // Seconds added to the real time.
}

func testConfig(t *testing.T) config {
	return config{
		baseURL:        "https://burn.test",
		databasePath:   filepath.Join(t.TempDir(), "test.sqlite"),
		encryptionKey:  bytes.Repeat([]byte{7}, 32),
		maxStoredBytes: 64 << 20,
		wordCount:      3,
		anonymous:      plan{maxBytes: 1 << 20, defaultExpiry: 24 * time.Hour, maxExpiry: 7 * 24 * time.Hour},
	}
}

func start(t *testing.T, change func(*config)) *fixture {
	t.Helper()
	c := testConfig(t)
	if change != nil {
		change(&c)
	}
	db, err := openStore(c.databasePath, c.maxStoredBytes)
	if err != nil {
		t.Fatal(err)
	}
	f := &fixture{T: t, store: db}
	f.server = newServer(c, db, func() time.Time { return time.Now().Add(time.Duration(f.clock.Load()) * time.Second) })
	web := httptest.NewServer(f.server.handler())
	f.url = web.URL
	t.Cleanup(func() { web.Close(); db.close() })
	return f
}

type reply struct {
	status int
	body   string
	header http.Header
}

var client = &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}

// do sends a request. Headers are "Name: value"; "auth: password" logs in.
func (f *fixture) do(method, path, body string, headers ...string) reply {
	f.Helper()
	r, err := http.NewRequest(method, f.url+path, strings.NewReader(body))
	if err != nil {
		f.Fatal(err)
	}
	for _, h := range headers {
		name, value, _ := strings.Cut(h, ": ")
		if name == "auth" {
			r.SetBasicAuth("burn", value)
		} else {
			r.Header.Set(name, value)
		}
	}
	response, err := client.Do(r)
	if err != nil {
		f.Fatal(err)
	}
	defer response.Body.Close()
	data, err := io.ReadAll(response.Body)
	if err != nil {
		f.Fatal(err)
	}
	return reply{response.StatusCode, string(data), response.Header}
}

func (f *fixture) want(r reply, status int) reply {
	f.Helper()
	if r.status != status {
		f.Fatalf("status %d, want %d: %s", r.status, status, r.body)
	}
	return r
}

// upload returns the path of the new message.
func (f *fixture) upload(text string, headers ...string) string {
	f.Helper()
	r := f.want(f.do("POST", "/", text, headers...), 201)
	path, ok := strings.CutPrefix(r.body, "https://burn.test")
	if !ok || !strings.HasSuffix(path, "\n") || !idPattern.MatchString(strings.Trim(path, "/\n")) {
		f.Fatalf("unexpected upload response %q", r.body)
	}
	return strings.TrimSpace(path)
}

func (f *fixture) form(fields map[string]string, file string) reply {
	f.Helper()
	var body bytes.Buffer
	w := multipart.NewWriter(&body)
	for name, value := range fields {
		w.WriteField(name, value)
	}
	filename := ""
	if file != "" {
		filename = "secret.txt"
	}
	part, _ := w.CreateFormFile("file", filename) // Browsers send an empty part too.
	io.WriteString(part, file)
	w.Close()
	return f.do("POST", "/create", body.String(), "Content-Type: "+w.FormDataContentType())
}

func TestRawUploadIsReadOnce(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	// curl -d labels the body as a form; --data-binary keeps newlines.
	for _, text := range []string{"Hello world", "a=b&c=%20d", "line 1\r\nline 2\n\n", "héllo ☃"} {
		path := f.upload(text, "Content-Type: application/x-www-form-urlencoded")
		got := f.want(f.do("GET", path+"/raw", ""), 200)
		if got.body != text {
			t.Errorf("got %q, want %q", got.body, text)
		}
		if got.header.Get("Cache-Control") != "no-store" || got.header.Get("Referrer-Policy") != "no-referrer" {
			t.Errorf("missing privacy headers: %v", got.header)
		}
		f.want(f.do("GET", path+"/raw", ""), 404)
		f.want(f.do("GET", path, ""), 404)
	}
}

func TestPassword(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	path := f.upload("secret", "auth: correct horse")
	missing := f.want(f.do("GET", path+"/raw", ""), 401)
	if !strings.HasPrefix(missing.header.Get("WWW-Authenticate"), "Basic ") {
		t.Error("wget needs a WWW-Authenticate challenge")
	}
	f.want(f.do("GET", path+"/raw", "", "auth: wrong"), 401)
	f.want(f.do("POST", path, "password=wrong", "Content-Type: application/x-www-form-urlencoded"), 401)
	if got := f.want(f.do("GET", path+"/raw", "", "auth: correct horse"), 200); got.body != "secret" {
		t.Errorf("got %q", got.body)
	}
	f.want(f.do("GET", path+"/raw", "", "auth: correct horse"), 404)
}

func TestUploadRefusesCredentialsItCannotHonor(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	f.want(f.do("POST", "/", "x", "auth: "), 400)
	f.want(f.do("POST", "/", "x", "Authorization: Bearer token"), 400)
	f.want(f.do("POST", "/", "x", "Authorization: Basic c29tZW9uZTpwYXNz"), 400) // someone:pass
}

func TestBadUploads(t *testing.T) {
	t.Parallel()
	f := start(t, func(c *config) { c.anonymous.maxBytes = 1000 })
	f.want(f.do("POST", "/", ""), 400)
	f.want(f.do("POST", "/", "\xff\xfe"), 415)
	f.want(f.do("POST", "/", "x", "Content-Type: multipart/form-data; boundary=x"), 400)
	f.want(f.do("POST", "/", strings.Repeat("x", 1001)), 413)
	f.upload(strings.Repeat("x", 1000))

	// Without a Content-Length, the limit applies while reading.
	r, _ := http.NewRequest("POST", f.url, io.MultiReader(strings.NewReader(strings.Repeat("x", 1001))))
	response, err := client.Do(r)
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	if response.StatusCode != 413 {
		t.Errorf("chunked upload: status %d", response.StatusCode)
	}

	day := map[string]string{"text": strings.Repeat("x", 1001), "expiry": "24h"}
	f.want(f.form(day, ""), 413)
	day["text"] = strings.Repeat("\r\n", 1000) // 1000 bytes once normalized.
	f.want(f.form(day, ""), 201)
	day["text"] = ""
	f.want(f.form(day, ""), 400)
}

func TestConcurrentReadersGetOneCopy(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	for _, headers := range [][]string{nil, {"auth: pw"}} {
		path := f.upload("only once", headers...)
		var won, lost atomic.Int32
		var wait sync.WaitGroup
		for range 20 {
			wait.Go(func() {
				switch r := f.do("GET", path+"/raw", "", headers...); r.status {
				case 200:
					won.Add(1)
				case 404:
					lost.Add(1)
				default:
					t.Errorf("status %d", r.status)
				}
			})
		}
		wait.Wait()
		if won.Load() != 1 || lost.Load() != 19 {
			t.Errorf("%d succeeded and %d got 404", won.Load(), lost.Load())
		}
	}
}

func TestConsumeIgnoresReusedIdentifier(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	now := time.Now()
	insert := func(text string) message {
		seal, err := f.server.sealer.seal([]byte(text), "")
		if err != nil {
			t.Fatal(err)
		}
		if err := f.store.insert(seal("same-old-words"), now.Add(time.Hour)); err != nil {
			t.Fatal(err)
		}
		m, err := f.store.get(f.server.sealer.lookup("same-old-words"), now)
		if err != nil {
			t.Fatal(err)
		}
		return m
	}
	first := insert("first")
	if err := f.store.consume(first, now); err != nil {
		t.Fatal(err)
	}
	second := insert("second")
	if err := f.store.consume(first, now); err != errNotFound {
		t.Errorf("a stale reader destroyed the new message: %v", err)
	}
	if err := f.store.consume(second, now); err != nil {
		t.Error(err)
	}
}

func TestExpiration(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	path := f.upload("x")
	f.clock.Store(24*3600 - 5)
	f.want(f.do("GET", path, ""), 200)
	f.clock.Store(24*3600 + 5)
	f.want(f.do("GET", path, ""), 404)
	f.want(f.do("GET", path+"/raw", ""), 404)

	if err := f.store.purge(f.server.now()); err != nil {
		t.Fatal(err)
	}
	var rows int
	f.store.db.QueryRow("SELECT count(*) FROM messages").Scan(&rows)
	if rows != 0 {
		t.Errorf("%d rows left after purge", rows)
	}

	f.want(f.form(map[string]string{"text": "x", "expiry": "168h"}, ""), 201)
	for _, bad := range []string{"169h", "-1h", "1s", "", "soon"} {
		f.want(f.form(map[string]string{"text": "x", "expiry": bad}, ""), 400)
	}
}

func TestMnemonicCollision(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	ids := []string{"amber-falcon-river", "amber-falcon-river", "other-falcon-river"}
	f.server.newID = func() string { id := ids[0]; ids = ids[1:]; return id }
	first, second := f.upload("one"), f.upload("two")
	if first == second {
		t.Fatal("identifier was reused")
	}
	if got := f.do("GET", first+"/raw", ""); got.body != "one" {
		t.Errorf("first message was overwritten: %q", got.body)
	}
	if got := f.do("GET", second+"/raw", ""); got.body != "two" {
		t.Errorf("got %q", got.body)
	}
}

func TestPreviewsDoNotConsume(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	path := f.upload("still here")
	f.want(f.do("GET", path, ""), 200)
	f.want(f.do("HEAD", path, ""), 200)
	f.want(f.do("HEAD", path+"/raw", ""), 405)
	f.want(f.do("OPTIONS", path, ""), 405)
	f.want(f.do("OPTIONS", path+"/raw", ""), 405)
	for _, h := range []string{"Accept: text/html,*/*", "Sec-Fetch-Mode: navigate", "Sec-Purpose: prefetch", "Purpose: prefetch"} {
		if got := f.want(f.do("GET", path+"/raw", "", h), 303); got.header.Get("Location") != path {
			t.Errorf("%s: redirected to %q", h, got.header.Get("Location"))
		}
	}
	// Another website must not be able to submit the form.
	f.want(f.do("POST", path, "", "Sec-Fetch-Site: cross-site"), 403)
	if got := f.want(f.do("GET", path+"/raw", "", "Accept: */*"), 200); got.body != "still here" {
		t.Errorf("got %q", got.body)
	}
}

func TestWebFlow(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	home := f.want(f.do("GET", "/", ""), 200)
	if !strings.Contains(home.body, `<option value="24h0m0s" selected>24 hours</option>`) || !strings.Contains(home.body, "7 days") ||
		strings.Contains(home.body, "30 days") {
		t.Errorf("wrong expiry options:\n%s", home.body)
	}
	if !strings.Contains(home.header.Get("Content-Security-Policy"), "default-src 'none'") {
		t.Error("missing CSP")
	}

	const text = "\n<script>alert(1)</script> & </pre>"
	for _, r := range []reply{
		f.form(map[string]string{"text": strings.ReplaceAll(text, "\n", "\r\n"), "expiry": "1h0m0s", "password": "pw"}, ""),
		f.form(map[string]string{"text": "", "expiry": "1h0m0s", "password": "pw"}, text),
	} {
		f.want(r, 201)
		_, rest, _ := strings.Cut(r.body, "https://burn.test")
		path, _, _ := strings.Cut(rest, "<")
		if page := f.want(f.do("GET", path, ""), 200); !strings.Contains(page.body, `type="password"`) {
			t.Error("no password field")
		}
		body := url.Values{"password": {"pw"}}.Encode()
		got := f.want(f.do("POST", path, body, "Content-Type: application/x-www-form-urlencoded"), 200)
		// HTML drops the first newline inside <pre>, so there must be two.
		if !strings.Contains(got.body, "<pre id=\"result\">\n\n&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;/pre&gt;</pre>") {
			t.Errorf("text is not escaped exactly:\n%s", got.body)
		}
		f.want(f.do("POST", path, body, "Content-Type: application/x-www-form-urlencoded"), 404)
	}
	f.want(f.form(map[string]string{"text": "a", "expiry": "1h"}, "b"), 400)
}

func TestOpenCode(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	for _, code := range []string{"amber-falcon-river", " Amber Falcon River ", "https://burn.test/amber-falcon-river", "https://burn.test/amber-falcon-river/raw"} {
		r := f.want(f.do("POST", "/open", url.Values{"code": {code}}.Encode(), "Content-Type: application/x-www-form-urlencoded"), 303)
		if got := r.header.Get("Location"); got != "/amber-falcon-river" {
			t.Errorf("%q leads to %q", code, got)
		}
	}
	for _, code := range []string{"", "amber", "//evil.test", "https://evil.test/", "a\r\nb-c"} {
		f.want(f.do("POST", "/open", url.Values{"code": {code}}.Encode(), "Content-Type: application/x-www-form-urlencoded"), 400)
	}
}

func TestOnlyGeneratedPasswordsAreShown(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	fields := map[string]string{"text": "x", "expiry": "1h", "password": "typed-marker"}
	if r := f.want(f.form(fields, ""), 201); strings.Contains(r.body, "typed-marker") || !strings.Contains(r.body, "curl -u burn https://") {
		t.Errorf("unexpected page:\n%s", r.body)
	}
	fields["generated"] = "1"
	if r := f.want(f.form(fields, ""), 201); !strings.Contains(r.body, "typed-marker") {
		t.Error("the generated password is not shown")
	}
}

func TestRateLimits(t *testing.T) {
	t.Parallel()
	f := start(t, func(c *config) {
		c.anonymous.uploadsPerMinute, c.anonymous.uploadsPerDay, c.retrievalsPerMinute, c.passwordsPerMinute = 3, 4, 6, 2
	})
	path := f.upload("x", "auth: pw")
	f.upload("x")
	f.want(f.do("POST", "/", ""), 400) // Rejected uploads are free.
	f.upload("x")
	if got := f.want(f.do("POST", "/", "x"), 429); got.header.Get("Retry-After") == "" {
		t.Error("no Retry-After")
	}
	for range 2 {
		f.want(f.do("GET", path+"/raw", "", "auth: wrong"), 401)
	}
	f.want(f.do("GET", path+"/raw", "", "auth: pw"), 429) // Too many guesses.
	f.want(f.do("GET", path, ""), 200)
	for range 2 {
		f.want(f.do("GET", "/no-such-message/raw", ""), 404)
	}
	f.want(f.do("GET", "/no-such-message/raw", ""), 429) // Too many lookups.

	f.clock.Store(61)
	f.want(f.do("GET", path+"/raw", "", "auth: pw"), 200)
	f.upload("x")
	f.want(f.do("POST", "/", "x"), 429) // Daily quota.
}

func TestClientKey(t *testing.T) {
	t.Parallel()
	r := httptest.NewRequest("GET", "/", nil)
	r.RemoteAddr = "192.0.2.1:1234"
	r.Header.Set("X-Forwarded-For", "203.0.113.9, 2001:db8:1:2:3::4")
	if got := clientKey(r, false); got != "192.0.2.1" {
		t.Errorf("untrusted header was used: %s", got)
	}
	if got := clientKey(r, true); got != "2001:db8:1:2::/64" {
		t.Errorf("got %s", got)
	}
}

func TestStorageLimitAndReuse(t *testing.T) {
	t.Parallel()
	f := start(t, func(c *config) { c.maxStoredBytes = 1 << 20 })
	text := strings.Repeat("x", 300_000)
	path := f.upload(text)
	f.upload(text)
	f.upload(text)
	f.want(f.do("POST", "/", text), 503) // Everyone is locked out, but can still read.
	f.want(f.do("GET", path+"/raw", ""), 200)
	f.upload(text)
}

func TestPersistenceAndEncryptionAtRest(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "kept ?#%.sqlite")
	keep := func(c *config) { c.databasePath = path }
	first := start(t, keep)
	open, locked := first.upload("plaintext-marker"), first.upload("plaintext-marker", "auth: password-marker")
	first.store.close()

	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, leak := range []string{"plaintext-marker", "password-marker", open[1:], locked[1:]} {
		if bytes.Contains(data, []byte(leak)) {
			t.Errorf("database contains %q", leak)
		}
	}

	second := start(t, keep)
	for _, r := range []reply{second.do("GET", open+"/raw", ""), second.do("GET", locked+"/raw", "", "auth: password-marker")} {
		if second.want(r, 200); r.body != "plaintext-marker" {
			t.Errorf("got %q", r.body)
		}
	}
	second.store.close()
	third := start(t, keep)
	third.want(third.do("GET", open+"/raw", ""), 404)
}

func TestLogsRevealNothing(t *testing.T) {
	var logs bytes.Buffer
	previous := slog.Default()
	var mu sync.Mutex
	slog.SetDefault(slog.New(slog.NewJSONHandler(writer(func(p []byte) (int, error) {
		mu.Lock()
		defer mu.Unlock()
		return logs.Write(p)
	}), nil)))
	defer slog.SetDefault(previous)

	f := start(t, nil)
	path := f.upload("payload-marker", "auth: password-marker")
	f.do("GET", path, "")
	f.do("GET", path+"/raw", "", "auth: wrong-marker")
	f.do("GET", path+"/raw", "", "auth: password-marker")
	f.do("GET", path+"/raw/extra", "")
	mu.Lock()
	defer mu.Unlock()
	if !strings.Contains(logs.String(), "GET /{id}/raw") {
		t.Errorf("requests are not logged: %s", logs.String())
	}
	for _, leak := range []string{path[1:], "marker", "Basic", "127.0.0.1"} {
		if strings.Contains(logs.String(), leak) {
			t.Errorf("logs contain %q: %s", leak, logs.String())
		}
	}
}

type writer func([]byte) (int, error)

func (w writer) Write(p []byte) (int, error) { return w(p) }

func TestHealth(t *testing.T) {
	t.Parallel()
	f := start(t, nil)
	f.want(f.do("GET", "/healthz", ""), 200)
	f.store.close()
	f.want(f.do("GET", "/healthz", ""), 503)
}

func TestWordlist(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for _, word := range wordlist {
		if seen[word] || !idPattern.MatchString(word+"-"+word) {
			t.Errorf("bad or repeated word %q", word)
		}
		seen[word] = true
	}
	if len(seen) < 7776 {
		t.Errorf("only %d words", len(seen))
	}
	for count := 2; count <= 6; count++ {
		if id := newMnemonic(count); strings.Count(id, "-") != count-1 || !idPattern.MatchString(id) {
			t.Errorf("bad mnemonic %q", id)
		}
	}
}

func TestConfig(t *testing.T) {
	if _, err := loadConfig(); err == nil {
		t.Error("started without an encryption key")
	}
	t.Setenv("SHAREBURN_ENCRYPTION_KEY", strings.Repeat("ab", 32))
	c, err := loadConfig()
	if err != nil {
		t.Fatal(err)
	}
	want := plan{maxBytes: 64 << 10, defaultExpiry: 10 * time.Minute, maxExpiry: 10 * time.Minute, uploadsPerMinute: 1, uploadsPerDay: 20}
	if c.anonymous != want || c.wordCount != 3 {
		t.Errorf("unexpected defaults: %+v", c)
	}
	for name, bad := range map[string]string{
		"BASE_URL": "shareburn.com", "PORT": "http", "ANON_MAX_BYTES": "0", "WORD_COUNT": "1",
		"ANON_DEFAULT_EXPIRY": "200h", "ANON_MAX_EXPIRY": "7d", "TRUST_PROXY": "maybe", "ENCRYPTION_KEY": "abcd",
	} {
		t.Run(name, func(t *testing.T) {
			t.Setenv("SHAREBURN_"+name, bad)
			if _, err := loadConfig(); err == nil {
				t.Errorf("accepted %q", bad)
			}
		})
	}
}
