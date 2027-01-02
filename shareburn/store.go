package main

import (
	"database/sql"
	"errors"
	"fmt"
	"net/url"
	"time"

	"github.com/mattn/go-sqlite3"
)

var (
	errNotFound  = errors.New("not found")
	errCollision = errors.New("identifier already in use")
	errFull      = errors.New("storage is full")
)

const pageSize = 4096

type store struct{ db *sql.DB }

func openStore(path string, maxBytes int64) (*store, error) {
	// secure_delete zeroes freed pages. EXTRA syncs the directory after each
	// commit, so a power cut cannot bring a consumed message back.
	options := url.Values{
		"_journal_mode":  {"DELETE"},
		"_synchronous":   {"EXTRA"},
		"_secure_delete": {"true"},
		"_busy_timeout":  {"5000"},
		"_txlock":        {"immediate"},
	}
	db, err := sql.Open("sqlite3", (&url.URL{Scheme: "file", Opaque: url.PathEscape(path), RawQuery: options.Encode()}).String())
	if err != nil {
		return nil, err
	}
	// One connection that never expires: writes are serialized and the
	// max_page_count below stays in effect.
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(1)
	for _, statement := range []string{
		fmt.Sprintf("PRAGMA page_size = %d", pageSize),
		"PRAGMA temp_store = MEMORY",
		`CREATE TABLE IF NOT EXISTS messages (
			lookup     BLOB PRIMARY KEY,
			salt       BLOB NOT NULL,
			nonce      BLOB NOT NULL,
			ciphertext BLOB NOT NULL,
			expires_at INTEGER NOT NULL
		)`,
		"CREATE INDEX IF NOT EXISTS messages_expires_at ON messages (expires_at)",
		fmt.Sprintf("PRAGMA max_page_count = %d", maxBytes/pageSize),
	} {
		if _, err := db.Exec(statement); err != nil {
			db.Close()
			return nil, fmt.Errorf("open database: %w", err)
		}
	}
	return &store{db}, nil
}

func (s *store) insert(m message, expires time.Time) error {
	if m.salt == nil {
		m.salt = []byte{}
	}
	_, err := s.db.Exec("INSERT INTO messages VALUES (?, ?, ?, ?, ?)",
		m.lookup, m.salt, m.nonce, m.ciphertext, expires.Unix())
	var failure sqlite3.Error
	if errors.As(err, &failure) {
		switch failure.Code {
		case sqlite3.ErrConstraint:
			return errCollision
		case sqlite3.ErrFull:
			return errFull
		}
	}
	return err
}

// protected reports whether a message needs a password, without reading it.
func (s *store) protected(lookup []byte, now time.Time) (bool, error) {
	var protected bool
	err := s.db.QueryRow("SELECT length(salt) > 0 FROM messages WHERE lookup = ? AND expires_at > ?",
		lookup, now.Unix()).Scan(&protected)
	if errors.Is(err, sql.ErrNoRows) {
		return false, errNotFound
	}
	return protected, err
}

func (s *store) get(lookup []byte, now time.Time) (message, error) {
	m := message{lookup: lookup}
	err := s.db.QueryRow("SELECT salt, nonce, ciphertext FROM messages WHERE lookup = ? AND expires_at > ?",
		lookup, now.Unix()).Scan(&m.salt, &m.nonce, &m.ciphertext)
	if errors.Is(err, sql.ErrNoRows) {
		return m, errNotFound
	}
	return m, err
}

// consume deletes exactly the message that get returned. Of any number of
// concurrent callers, one gets nil and the others get errNotFound. The nonce
// guards against the identifier having been reused since get.
func (s *store) consume(m message, now time.Time) error {
	result, err := s.db.Exec("DELETE FROM messages WHERE lookup = ? AND nonce = ? AND expires_at > ?",
		m.lookup, m.nonce, now.Unix())
	if err != nil {
		return err
	}
	if n, err := result.RowsAffected(); err != nil {
		return err
	} else if n != 1 {
		return errNotFound
	}
	return nil
}

func (s *store) purge(now time.Time) error {
	_, err := s.db.Exec("DELETE FROM messages WHERE expires_at <= ?", now.Unix())
	return err
}

func (s *store) ping() error {
	var one int
	return s.db.QueryRow("SELECT 1 FROM sqlite_master LIMIT 1").Scan(&one)
}

func (s *store) close() error { return s.db.Close() }
