package main

import (
	"crypto/rand"
	_ "embed"
	"math/big"
	"regexp"
	"strings"
)

// words.txt is the EFF Diceware lists with offensive words, sound-alikes and
// hyphenated words removed. See DECISIONS.md.
//
//go:embed words.txt
var wordData string

var wordlist = strings.Fields(wordData)

var idPattern = regexp.MustCompile(`^[a-z]{3,10}(-[a-z]{3,10}){1,5}$`)

func newMnemonic(count int) string {
	picked := make([]string, count)
	size := big.NewInt(int64(len(wordlist)))
	for i := range picked {
		n, err := rand.Int(rand.Reader, size)
		if err != nil {
			panic(err) // Never happens: crypto/rand aborts the program instead.
		}
		picked[i] = wordlist[n.Int64()]
	}
	return strings.Join(picked, "-")
}
