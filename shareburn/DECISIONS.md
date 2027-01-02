# Decisions

`PLAN.md` is the specification. This records what it left open.

## Architecture

One Go binary, one SQLite file, one process. `server.go` handles HTTP,
`seal.go` encryption, `store.go` the database, `limit.go` rate limits.

- **Dependencies:** `mattn/go-sqlite3` and `golang.org/x/crypto` (Argon2id). The
  pure Go SQLite port avoids a C compiler but adds many more modules to audit.
- **Accounts later:** `planFor` in `server.go` is the only place that picks
  limits. Phases 2 and 3 have no other code.

## Limits

These replace the defaults in the plan, to protect the server first:

- **Anonymous users:** 64 KiB, deleted after 10 minutes, 1 upload per minute and
  20 per day for each address. All are `SHAREBURN_ANON_*` settings.
- **Global lockout:** when stored messages reach `SHAREBURN_MAX_STORED_BYTES`,
  all uploads get 503 until messages are read or expire. Reading still works. An
  attacker with many addresses can therefore block uploads, but not fill the
  disk.
- **Logged-in users** will get the same settings under their own prefix.
  `loadPlan` in `config.go` supports that; the settings are not there yet because
  nothing would read them.
- **No limit on unread messages per client.** It would mean storing who owns
  each message.

## Security

- **Exactly one reader.** The message is read and decrypted, then deleted with a
  single `DELETE`. Only the request whose `DELETE` removed the row sends the
  text. The commit is synced to disk first.
- **Keys.** Separate keys for lookup, payloads and passwords are derived from
  `SHAREBURN_ENCRYPTION_KEY`. Password-derived keys are also mixed with the
  server key, so a stolen database alone does not allow password guessing.
- **Identifiers are not stored**, only their HMAC.
- **Bad credentials on upload are an error**, never ignored: a user who tried to
  set a password must not end up with an unprotected message.
- **`/raw` consumes on GET**, as curl needs. Requests that look like a browser
  or prefetch are redirected to the confirmation page, and HEAD gets 405. A
  preview bot that looks exactly like curl would consume the message.
- **Rate limits live in memory.** No addresses reach the disk, and a restart
  resets the counts. IPv6 clients are counted by /64. Password attempts are also
  counted per message, so someone with the link can delay its reader, but not
  read or destroy the text.
- **Logs** contain the route pattern, status and duration. No paths or
  addresses.
- **`POST /open`** is an addition to the plan. It turns a typed code or pasted
  link into a redirect to the confirmation page. It reads and destroys nothing.
- **Generated passwords** are random words, shown once with the link. A password
  the user typed is never shown back.
- **UTF-8 only.** This is a text service, and it keeps the browser view exact.

## Deployment

- `compose.yaml` is the standard deployment and assumes nothing about the proxy.
  It extends `docker-compose.yaml`, which d.rymcg.tech requires by that name.
- Traefik's basic auth, OAuth2 and mTLS options are left out of the instance
  template. They break anonymous use, and basic auth would take the header that
  carries message passwords.
- Differences from the other services in this repo: it has a database, no API
  key, and plain-text errors, because its clients are people.

## Wordlist

`words.txt` combines the EFF large and short Diceware lists (CC BY 3.0 US,
<https://www.eff.org/dice>). Hyphenated, offensive, brand and easily confused
words were removed by hand and with a sound-alike check, leaving 7,941.
