package main

import (
	"bytes"
	"embed"
	"errors"
	"fmt"
	"html/template"
	"io"
	"log/slog"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	maxPasswordBytes = 1024
	maxInFlight      = 64
	formOverhead     = 64 << 10
	insertAttempts   = 10
)

//go:embed web
var webFiles embed.FS

var pages = template.Must(template.ParseFS(webFiles, "web/*.html"))

// failure is an error that is safe to show to the client.
type failure struct {
	status  int
	message string
	retry   time.Duration
}

func (f *failure) Error() string { return f.message }

var (
	errGone          = &failure{status: 404, message: "Not found. It may have expired or already been read."}
	errTooLarge      = &failure{status: 413, message: "The text is too large."}
	errNeedPassword  = &failure{status: 401, message: "A password is required."}
	errWrongPassword = &failure{status: 401, message: "Wrong password. The message has not been destroyed."}
)

func invalid(message string) *failure { return &failure{status: 400, message: message} }

func limited(wait time.Duration) *failure {
	return &failure{status: 429, message: "Too many requests. Try again later.", retry: wait}
}

type server struct {
	config config
	store  *store
	sealer *sealer
	now    func() time.Time
	newID  func() string

	uploads, dailyUploads, retrievals, passwords *limiter
}

func newServer(c config, db *store, now func() time.Time) *server {
	return &server{
		config:       c,
		store:        db,
		sealer:       newSealer(c.encryptionKey),
		now:          now,
		newID:        func() string { return newMnemonic(c.wordCount) },
		uploads:      newLimiter(c.anonymous.uploadsPerMinute, time.Minute, now),
		dailyUploads: newLimiter(c.anonymous.uploadsPerDay, 24*time.Hour, now),
		retrievals:   newLimiter(c.retrievalsPerMinute, time.Minute, now),
		passwords:    newLimiter(c.passwordsPerMinute, time.Minute, now),
	}
}

func (s *server) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /{$}", s.index)
	mux.HandleFunc("POST /{$}", s.uploadRaw)
	mux.HandleFunc("POST /create", s.uploadForm)
	mux.HandleFunc("POST /open", s.openCode)
	mux.HandleFunc("GET /{id}", s.confirm)
	mux.HandleFunc("POST /{id}", s.reveal)
	mux.HandleFunc("GET /{id}/raw", s.raw)
	// Without this, the GET pattern would also match HEAD and consume.
	mux.HandleFunc("HEAD /{id}/raw", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Allow", "GET")
		w.WriteHeader(http.StatusMethodNotAllowed)
	})
	mux.HandleFunc("GET /healthz", s.health)
	for _, name := range []string{"style.css", "app.js"} {
		mux.HandleFunc("GET /static/"+name, func(w http.ResponseWriter, r *http.Request) {
			http.ServeFileFS(w, r, webFiles, "web/"+name)
		})
	}
	return s.wrap(http.NewCrossOriginProtection().Handler(mux))
}

// wrap adds security headers, a concurrency cap and logging.
func (s *server) wrap(next http.Handler) http.Handler {
	slots := make(chan struct{}, maxInFlight)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("Cache-Control", "no-store")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("X-Robots-Tag", "noindex")
		h.Set("Content-Security-Policy", "default-src 'none'; style-src 'self'; script-src 'self'; "+
			"form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

		started := time.Now()
		recorder := &statusRecorder{ResponseWriter: w, status: 200}
		if r.URL.Path == "/healthz" {
			next.ServeHTTP(recorder, r)
			return
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
			next.ServeHTTP(recorder, r)
		default:
			writeText(recorder, &failure{status: 503, message: "The server is busy.", retry: 5 * time.Second})
		}
		// Log the route pattern, never the path: the path holds the mnemonic.
		slog.Info("request", "route", r.Pattern, "status", recorder.status,
			"ms", time.Since(started).Milliseconds())
	})
}

type statusRecorder struct {
	http.ResponseWriter
	status int
}

func (r *statusRecorder) WriteHeader(status int) {
	r.status = status
	r.ResponseWriter.WriteHeader(status)
}

func (r *statusRecorder) Unwrap() http.ResponseWriter { return r.ResponseWriter }

// planFor is where accounts and paid plans would plug in.
func (s *server) planFor(*http.Request) plan { return s.config.anonymous }

func (s *server) client(r *http.Request) string { return clientKey(r, s.config.trustProxy) }

// --- Uploading ---

func (s *server) uploadRaw(w http.ResponseWriter, r *http.Request) {
	url, err := s.acceptRaw(w, r)
	if err != nil {
		writeText(w, err)
		return
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.WriteHeader(http.StatusCreated)
	io.WriteString(w, url+"\n")
}

func (s *server) acceptRaw(w http.ResponseWriter, r *http.Request) (string, error) {
	password, given, err := basicPassword(r)
	if err != nil {
		return "", err
	}
	if given && password == "" {
		return "", invalid("The password is empty.")
	}
	if strings.HasPrefix(r.Header.Get("Content-Type"), "multipart/") {
		return "", invalid("Send the text itself, with curl --data-binary @file instead of -F.")
	}
	p := s.planFor(r)
	if r.ContentLength > p.maxBytes {
		return "", errTooLarge
	}
	text, err := io.ReadAll(http.MaxBytesReader(w, r.Body, p.maxBytes))
	if err != nil {
		return "", bodyError(err)
	}
	return s.create(r, p, text, password, p.defaultExpiry)
}

func (s *server) uploadForm(w http.ResponseWriter, r *http.Request) {
	url, expiry, err := s.acceptForm(w, r)
	if err != nil {
		s.errorPage(w, err)
		return
	}
	password := r.PostFormValue("password")
	data := map[string]any{"URL": url, "Expiry": describe(expiry), "Protected": password != ""}
	if r.PostFormValue("generated") != "" { // Only repeat a password the user did not choose.
		data["Password"] = password
	}
	s.page(w, http.StatusCreated, "created.html", data)
}

func (s *server) acceptForm(w http.ResponseWriter, r *http.Request) (string, time.Duration, error) {
	p := s.planFor(r)
	// Browsers send each newline in a text area as two bytes.
	limit := 2*p.maxBytes + formOverhead
	if r.ContentLength > limit {
		return "", 0, errTooLarge
	}
	r.Body = http.MaxBytesReader(w, r.Body, limit)
	if err := r.ParseMultipartForm(limit); err != nil { // Stays in memory: limit covers the whole body.
		return "", 0, bodyError(err)
	}
	text := []byte(strings.ReplaceAll(r.PostFormValue("text"), "\r\n", "\n"))
	if file, header, err := r.FormFile("file"); err == nil {
		defer file.Close()
		if header.Filename != "" {
			if len(text) > 0 {
				return "", 0, invalid("Enter text or choose a file, not both.")
			}
			if text, err = io.ReadAll(file); err != nil {
				return "", 0, bodyError(err)
			}
		}
	}
	expiry, err := time.ParseDuration(r.PostFormValue("expiry"))
	if err != nil || expiry < time.Minute || expiry > p.maxExpiry {
		return "", 0, invalid("Choose one of the offered expiration times.")
	}
	url, err := s.create(r, p, text, r.PostFormValue("password"), expiry)
	return url, expiry, err
}

func (s *server) create(r *http.Request, p plan, text []byte, password string, expiry time.Duration) (string, error) {
	switch {
	case len(text) == 0:
		return "", invalid("There is no text to share.")
	case int64(len(text)) > p.maxBytes:
		return "", errTooLarge
	case !utf8.Valid(text):
		return "", &failure{status: 415, message: "Only UTF-8 text can be shared."}
	case len(password) > maxPasswordBytes:
		return "", invalid("The password is too long.")
	}
	// Counted only now, so that a rejected upload does not use up the quota.
	for _, limit := range []*limiter{s.uploads, s.dailyUploads} {
		if wait := limit.allow(s.client(r)); wait > 0 {
			return "", limited(wait)
		}
	}
	seal, err := s.sealer.seal(text, password)
	if err != nil {
		return "", err
	}
	for range insertAttempts {
		id := s.newID()
		err = s.store.insert(seal(id), s.now().Add(expiry))
		if err == nil {
			return s.config.baseURL + "/" + id, nil
		}
		if !errors.Is(err, errCollision) {
			break
		}
	}
	if errors.Is(err, errFull) {
		return "", &failure{status: 503, message: "Storage is full. Try again in a few minutes.", retry: time.Minute}
	}
	return "", err
}

// --- Retrieving ---

// openCode sends a typed code or pasted link to its confirmation page.
func (s *server) openCode(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 8<<10)
	if err := r.ParseForm(); err != nil {
		s.errorPage(w, bodyError(err))
		return
	}
	code := strings.TrimRight(strings.ToLower(strings.TrimSpace(r.PostForm.Get("code"))), "/")
	code = strings.TrimSuffix(code, "/raw")
	code = code[strings.LastIndex(code, "/")+1:]
	id := strings.Join(strings.FieldsFunc(code, func(c rune) bool { return c == ' ' || c == '-' }), "-")
	if !idPattern.MatchString(id) {
		s.errorPage(w, invalid("That is not a code. It should look like: amber-falcon-river"))
		return
	}
	w.Header().Set("Location", "/"+id)
	w.WriteHeader(http.StatusSeeOther)
}

func (s *server) confirm(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if wait := s.retrievals.allow(s.client(r)); wait > 0 {
		s.errorPage(w, limited(wait))
		return
	}
	if !idPattern.MatchString(id) {
		s.errorPage(w, errGone)
		return
	}
	protected, err := s.store.protected(s.sealer.lookup(id), s.now())
	if err != nil {
		s.errorPage(w, err)
		return
	}
	s.page(w, http.StatusOK, "confirm.html", map[string]any{"Protected": protected})
}

func (s *server) reveal(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 8<<10)
	if err := r.ParseForm(); err != nil {
		s.errorPage(w, bodyError(err))
		return
	}
	password := r.PostForm.Get("password")
	text, err := s.take(r, password)
	if errors.Is(err, errWrongPassword) || errors.Is(err, errNeedPassword) {
		s.page(w, http.StatusUnauthorized, "confirm.html", map[string]any{"Protected": true, "Error": err.Error()})
		return
	}
	if err != nil {
		s.errorPage(w, err)
		return
	}
	s.page(w, http.StatusOK, "revealed.html", map[string]any{"Text": string(text)})
}

func (s *server) raw(w http.ResponseWriter, r *http.Request) {
	// Browsers and link previews ask for HTML or send Sec-Fetch headers; curl
	// and wget do neither. Send the former to the confirmation page.
	if r.Header.Get("Sec-Fetch-Mode") != "" || r.Header.Get("Sec-Purpose") != "" || r.Header.Get("Purpose") != "" ||
		strings.Contains(r.Header.Get("Accept"), "text/html") {
		id := r.PathValue("id")
		if !idPattern.MatchString(id) {
			s.errorPage(w, errGone)
			return
		}
		w.Header().Set("Location", "/"+id)
		w.WriteHeader(http.StatusSeeOther)
		return
	}
	password, _, err := basicPassword(r)
	var text []byte
	if err == nil {
		text, err = s.take(r, password)
	}
	if err != nil {
		writeText(w, err)
		return
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.Header().Set("Content-Length", strconv.Itoa(len(text)))
	w.Write(text)
}

// take returns a message after destroying it. It is the only caller of
// consume. A missing or wrong password leaves the message alone.
func (s *server) take(r *http.Request, password string) ([]byte, error) {
	client, id := s.client(r), r.PathValue("id")
	if wait := s.retrievals.allow(client); wait > 0 {
		return nil, limited(wait)
	}
	if !idPattern.MatchString(id) {
		return nil, errGone
	}
	m, err := s.store.get(s.sealer.lookup(id), s.now())
	if err != nil {
		return nil, err
	}
	if m.protected() {
		if password == "" {
			return nil, errNeedPassword
		}
		if len(password) > maxPasswordBytes {
			return nil, errWrongPassword
		}
		// Count every attempt up front, so parallel guesses can't slip by.
		for _, key := range []string{"client " + client, "message " + string(m.lookup)} {
			if wait := s.passwords.allow(key); wait > 0 {
				return nil, limited(wait)
			}
		}
	}
	text, err := s.sealer.open(m, password)
	if errors.Is(err, errDecrypt) && m.protected() {
		return nil, errWrongPassword
	}
	if err != nil {
		return nil, err
	}
	if err := s.store.consume(m, s.now()); err != nil {
		return nil, err
	}
	return text, nil
}

// --- Helpers ---

// basicPassword reads "Authorization: Basic" credentials. Anything it does not
// understand is an error, so that nobody uploads a secret believing it to be
// protected when it is not.
func basicPassword(r *http.Request) (password string, given bool, err error) {
	if r.Header.Get("Authorization") == "" {
		return "", false, nil
	}
	user, password, ok := r.BasicAuth()
	if !ok {
		return "", true, invalid("Only HTTP Basic authentication is supported.")
	}
	if user != "burn" {
		return "", true, invalid("The username must be: burn")
	}
	return password, true, nil
}

func bodyError(err error) error {
	var tooLarge *http.MaxBytesError
	if errors.As(err, &tooLarge) {
		return errTooLarge
	}
	return invalid("The request could not be read.")
}

// public turns any error into one that is safe to show.
func public(err error) *failure {
	var f *failure
	if errors.As(err, &f) {
		return f
	}
	if errors.Is(err, errNotFound) {
		return errGone
	}
	slog.Error("request failed", "error", err)
	return &failure{status: 500, message: "Something went wrong."}
}

func setRetry(w http.ResponseWriter, f *failure) {
	if f.retry > 0 {
		w.Header().Set("Retry-After", strconv.Itoa(int(math.Ceil(f.retry.Seconds()))))
	}
}

func writeText(w http.ResponseWriter, err error) {
	f := public(err)
	setRetry(w, f)
	if f.status == http.StatusUnauthorized {
		w.Header().Set("WWW-Authenticate", `Basic realm="shareburn", charset="UTF-8"`)
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.WriteHeader(f.status)
	io.WriteString(w, f.message+"\n")
}

func (s *server) errorPage(w http.ResponseWriter, err error) {
	f := public(err)
	setRetry(w, f)
	s.page(w, f.status, "error.html", map[string]any{"Message": f.message})
}

func (s *server) page(w http.ResponseWriter, status int, name string, data any) {
	var out bytes.Buffer
	if err := pages.ExecuteTemplate(&out, name, data); err != nil {
		slog.Error("template failed", "template", name)
		http.Error(w, "Something went wrong.", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	w.Write(out.Bytes())
}

type expiryOption struct {
	Value, Label string
	Selected     bool
}

func (s *server) index(w http.ResponseWriter, r *http.Request) {
	p := s.planFor(r)
	var options []expiryOption
	add := func(d time.Duration) {
		options = append(options, expiryOption{d.String(), describe(d), d == p.defaultExpiry})
	}
	offered := false
	for _, d := range []time.Duration{time.Hour, 6 * time.Hour, 24 * time.Hour, 3 * 24 * time.Hour, 7 * 24 * time.Hour, 30 * 24 * time.Hour} {
		if !offered && p.defaultExpiry <= d {
			offered = true
			if p.defaultExpiry < d {
				add(p.defaultExpiry)
			}
		}
		if d <= p.maxExpiry {
			add(d)
		}
	}
	if !offered {
		add(p.defaultExpiry)
	}
	s.page(w, http.StatusOK, "index.html", map[string]any{
		"BaseURL":  s.config.baseURL,
		"Password": newMnemonic(4), // Offered by the Generate button.
		"Expiry":   options,
		"Default":  describe(p.defaultExpiry),
		"MaxSize":  describeBytes(p.maxBytes),
	})
}

func (s *server) health(w http.ResponseWriter, r *http.Request) {
	if err := s.store.ping(); err != nil {
		slog.Error("health check failed", "error", err)
		http.Error(w, "unavailable", http.StatusServiceUnavailable)
		return
	}
	io.WriteString(w, "ok\n")
}

func describe(d time.Duration) string {
	count, unit := int64(d/time.Minute), "minute"
	if d%(24*time.Hour) == 0 && d > 24*time.Hour {
		count, unit = int64(d/(24*time.Hour)), "day"
	} else if d%time.Hour == 0 {
		count, unit = int64(d/time.Hour), "hour"
	}
	if count != 1 {
		unit += "s"
	}
	return fmt.Sprintf("%d %s", count, unit)
}

func describeBytes(n int64) string {
	switch {
	case n >= 1<<20 && n%(1<<20) == 0:
		return fmt.Sprintf("%d MiB", n>>20)
	case n >= 1<<10 && n%(1<<10) == 0:
		return fmt.Sprintf("%d KiB", n>>10)
	}
	return fmt.Sprintf("%d bytes", n)
}
