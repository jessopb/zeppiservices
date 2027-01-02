package main

import (
	"encoding/hex"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

type config struct {
	baseURL        string
	port           int
	databasePath   string
	encryptionKey  []byte
	trustProxy     bool
	maxStoredBytes int64
	wordCount      int
	anonymous      plan

	retrievalsPerMinute int
	passwordsPerMinute  int
}

// plan is what one class of user may do. Everybody is anonymous for now;
// planFor in server.go is the only place that chooses a plan.
type plan struct {
	maxBytes         int64
	defaultExpiry    time.Duration
	maxExpiry        time.Duration
	uploadsPerMinute int
	uploadsPerDay    int
}

func loadConfig() (config, error) {
	var errs []error
	get := func(name, fallback string) string {
		if value := strings.TrimSpace(os.Getenv("SHAREBURN_" + name)); value != "" {
			return value
		}
		return fallback
	}
	integer := func(name string, fallback, low, high int64) int64 {
		n, err := strconv.ParseInt(get(name, strconv.FormatInt(fallback, 10)), 10, 64)
		if err != nil || n < low || n > high {
			errs = append(errs, fmt.Errorf("SHAREBURN_%s must be a whole number from %d to %d", name, low, high))
		}
		return n
	}
	duration := func(name, fallback string) time.Duration {
		d, err := time.ParseDuration(get(name, fallback))
		if err != nil || d < time.Minute {
			errs = append(errs, fmt.Errorf("SHAREBURN_%s must be a duration of at least 1m, such as 24h", name))
		}
		return d
	}

	// Accounts can later load a second plan with their own prefix, and defaults.
	loadPlan := func(prefix string, fallback plan) plan {
		p := plan{
			maxBytes:         integer(prefix+"_MAX_BYTES", fallback.maxBytes, 1, 100<<20),
			defaultExpiry:    duration(prefix+"_DEFAULT_EXPIRY", fallback.defaultExpiry.String()),
			maxExpiry:        duration(prefix+"_MAX_EXPIRY", fallback.maxExpiry.String()),
			uploadsPerMinute: int(integer(prefix+"_UPLOADS_PER_MINUTE", int64(fallback.uploadsPerMinute), 0, 1e9)),
			uploadsPerDay:    int(integer(prefix+"_UPLOADS_PER_DAY", int64(fallback.uploadsPerDay), 0, 1e9)),
		}
		if p.defaultExpiry > p.maxExpiry {
			errs = append(errs, fmt.Errorf("SHAREBURN_%s_DEFAULT_EXPIRY must not exceed SHAREBURN_%s_MAX_EXPIRY", prefix, prefix))
		}
		return p
	}

	c := config{
		baseURL:        strings.TrimRight(get("BASE_URL", "http://localhost:8080"), "/"),
		port:           int(integer("PORT", 8080, 1, 65535)),
		databasePath:   get("DATABASE_PATH", "shareburn.sqlite"),
		maxStoredBytes: integer("MAX_STORED_BYTES", 1<<30, 1<<20, 1<<40),
		wordCount:      int(integer("WORD_COUNT", 3, 2, 6)),
		anonymous: loadPlan("ANON", plan{
			maxBytes:         64 << 10,
			defaultExpiry:    10 * time.Minute,
			maxExpiry:        10 * time.Minute,
			uploadsPerMinute: 1,
			uploadsPerDay:    20,
		}),
		retrievalsPerMinute: int(integer("RETRIEVALS_PER_MINUTE", 30, 0, 1e9)),
		passwordsPerMinute:  int(integer("PASSWORDS_PER_MINUTE", 5, 0, 1e9)),
	}

	if u, err := url.Parse(c.baseURL); err != nil || u.Host == "" || u.Path != "" || (u.Scheme != "http" && u.Scheme != "https") {
		errs = append(errs, errors.New("SHAREBURN_BASE_URL must look like https://shareburn.com"))
	}
	var err error
	if c.encryptionKey, err = hex.DecodeString(get("ENCRYPTION_KEY", "")); err != nil || len(c.encryptionKey) != 32 {
		errs = append(errs, errors.New("SHAREBURN_ENCRYPTION_KEY must be 64 hex digits; create one with: openssl rand -hex 32"))
	}
	if c.trustProxy, err = strconv.ParseBool(get("TRUST_PROXY", "false")); err != nil {
		errs = append(errs, errors.New("SHAREBURN_TRUST_PROXY must be true or false"))
	}
	return c, errors.Join(errs...)
}
