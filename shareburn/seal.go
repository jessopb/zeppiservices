package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"errors"

	"golang.org/x/crypto/argon2"
)

// Argon2id settings from RFC 9106, section 4 (second recommended option).
// Changing them makes stored password-protected messages unreadable.
const (
	argonTime    = 3
	argonMemory  = 64 * 1024 // KiB
	argonThreads = 4
	argonSlots   = 2 // Concurrent derivations, to bound memory use.
)

var errDecrypt = errors.New("cannot decrypt")

// message is a stored row. It never holds the mnemonic, only its HMAC.
type message struct {
	lookup     []byte
	salt       []byte // Empty unless password-protected.
	nonce      []byte
	ciphertext []byte
}

func (m message) protected() bool { return len(m.salt) > 0 }

type sealer struct {
	lookupKey, openKey, passwordKey []byte
	slots                           chan struct{}
}

func newSealer(master []byte) *sealer {
	return &sealer{
		lookupKey:   mac(master, []byte("shareburn lookup v1")),
		openKey:     mac(master, []byte("shareburn payload v1")),
		passwordKey: mac(master, []byte("shareburn password v1")),
		slots:       make(chan struct{}, argonSlots),
	}
}

func mac(key, data []byte) []byte {
	h := hmac.New(sha256.New, key)
	h.Write(data)
	return h.Sum(nil)
}

func (s *sealer) lookup(id string) []byte { return mac(s.lookupKey, []byte(id)) }

func (s *sealer) cipher(salt []byte, password string) (cipher.AEAD, error) {
	key := s.openKey
	if len(salt) > 0 {
		s.slots <- struct{}{}
		derived := argon2.IDKey([]byte(password), salt, argonTime, argonMemory, argonThreads, 32)
		<-s.slots
		// Mixing in the server key means a stolen database alone is not
		// enough to start guessing passwords.
		key = mac(s.passwordKey, derived)
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

// seal encrypts text. An empty password means the message is unprotected.
// The returned function binds the result to an identifier, so that a collision
// can be retried without repeating the password derivation.
func (s *sealer) seal(text []byte, password string) (func(id string) message, error) {
	var salt []byte
	if password != "" {
		salt = randomBytes(16)
	}
	aead, err := s.cipher(salt, password)
	if err != nil {
		return nil, err
	}
	return func(id string) message {
		m := message{lookup: s.lookup(id), salt: salt, nonce: randomBytes(aead.NonceSize())}
		m.ciphertext = aead.Seal(nil, m.nonce, text, m.lookup)
		return m
	}, nil
}

func (s *sealer) open(m message, password string) ([]byte, error) {
	aead, err := s.cipher(m.salt, password)
	if err != nil {
		return nil, err
	}
	if len(m.nonce) != aead.NonceSize() {
		return nil, errDecrypt
	}
	text, err := aead.Open(nil, m.nonce, m.ciphertext, m.lookup)
	if err != nil {
		return nil, errDecrypt
	}
	return text, nil
}

func randomBytes(n int) []byte {
	b := make([]byte, n)
	rand.Read(b) // Never returns an error.
	return b
}
