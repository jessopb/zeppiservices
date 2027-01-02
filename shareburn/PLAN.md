# Shareburn — Implementation Specification

Build Shareburn, a minimal, anonymous, burn-after-reading text sharing service at `shareburn.com`.

## Architecture

- Go backend using the standard library wherever practical.
- SQLite for persistence.
- Minimal server-rendered HTML and CSS.
- Single Docker container with persistent storage.
- No Node.js, Redis, accounts, API keys or unnecessary dependencies.
- Deploy using `d.rymcg.tech`, leveraging its existing Traefik reverse proxy and TLS infrastructure.
- Inspect existing d.rymcg.tech conventions before implementing deployment configuration.

## Terminal interface

Upload a string:

```bash
curl -d 'Hello world' https://shareburn.com
```

Upload a file:

```bash
curl --data-binary @secret.txt https://shareburn.com
```

Upload from stdin:

```bash
cat secret.txt | curl --data-binary @- https://shareburn.com
```

Password-protected upload:

```bash
curl -u burn --data-binary @secret.txt https://shareburn.com
```

Curl prompts for the password. Also support noninteractive usage:

```bash
curl -u 'burn:mypassword' -d 'secret' https://shareburn.com
```

Successful uploads return only the URL and a trailing newline:

```text
https://shareburn.com/amber-falcon-river
```

Retrieve and destroy:

```bash
curl https://shareburn.com/amber-falcon-river/raw
```

Retrieve password-protected content:

```bash
curl -u burn https://shareburn.com/amber-falcon-river/raw
```

Support equivalent wget commands. Do not require a custom client.

## Mnemonic identifiers

- Generate three hyphen-separated words using a cryptographically secure random number generator.
- Use a bundled, curated wordlist of at least 7,776 distinct words.
- Avoid offensive words, punctuation and ambiguous spellings.
- Check for collisions before insertion.
- Never derive identifiers from uploaded content.
- Optionally allow two-word identifiers through server configuration, disabled by default.
- Treat mnemonic identifiers as bearer secrets with limited entropy, not as strong authentication.

## HTTP API

| Method | Path        | Purpose                            |
| ------ | ----------- | ---------------------------------- |
| GET    | `/`         | Upload interface                   |
| POST   | `/`         | Upload raw text                    |
| POST   | `/create`   | Browser form submission            |
| GET    | `/{id}`     | Reveal confirmation page           |
| POST   | `/{id}`     | Browser retrieval and destruction  |
| GET    | `/{id}/raw` | Terminal retrieval and destruction |

Use HTTP Basic authentication with the conventional username `burn` for password-protected API requests.

Return appropriate HTTP status codes:

- 201: Created
- 401: Missing or incorrect password
- 404: Unknown, expired or consumed identifier
- 413: Payload too large
- 429: Rate limited

Incorrect passwords must never consume a message.

HEAD, OPTIONS, ordinary page previews and browser prefetches must never consume a message.

## Web interface

Create a restrained, minimalist, mobile-friendly interface.

Upload page:

- Large text area.
- Optional text-file upload.
- Optional password field.
- Expiration selector.
- Create button.
- Result URL with copy button.
- Collapsible terminal usage examples.

Retrieval page:

- Password field when required.
- Explicit "Reveal and destroy" button.
- Clear warning that content can only be retrieved once.
- Display revealed content as escaped plain text.
- Copy button.

Never render uploaded HTML as executable markup.

## Security

- Encrypt stored payloads using AES-256-GCM with unique random nonces.
- For password-protected messages, derive encryption keys using Argon2id and unique random salts.
- For unprotected messages, use a persistent server-side encryption key supplied through deployment secrets.
- Perform retrieval and deletion atomically. Concurrent requests must never successfully retrieve the same message twice.
- Consume messages before sending their contents. Document that interrupted downloads cannot be recovered.
- Never log payloads, passwords, authorization headers or mnemonic identifiers.
- Ensure reverse-proxy access logging does not expose identifiers.
- Disable caching with `Cache-Control: no-store`.
- Set `Referrer-Policy: no-referrer` and restrictive CSP headers.
- No third-party scripts, analytics, fonts or external assets.
- Rate-limit uploads, retrieval attempts and password guesses.
- Protect against oversized requests and resource exhaustion.
- Use generic responses for nonexistent, expired and consumed messages.
- Explain that deletion is logical deletion, not guaranteed forensic erasure from disks or backups.
- Exclude the ephemeral message database from backups.

## Configuration

Provide environment variables for:

- Public base URL
- Listening port
- Database path
- Encryption key
- Maximum payload size (default 1 MiB)
- Default expiration (24 hours)
- Maximum expiration (7 days)
- Rate limits
- Mnemonic word count

Periodically purge expired messages.

## Deployment

Provide:

- Multi-stage Dockerfile with a minimal runtime image.
- Non-root container user.
- Docker Compose configuration.
- Persistent SQLite volume.
- Health-check endpoint.
- d.rymcg.tech-compatible configuration and installation workflow.
- `.env.example` without actual secrets.
- README with local development, production deployment and terminal usage instructions.

Support independent staging and production instances.

## Testing

Include automated tests covering:

- Raw string, file and stdin uploads.
- Password-protected uploads and retrieval.
- Incorrect passwords not consuming messages.
- Concurrent retrieval with exactly one successful request.
- Expiration.
- Mnemonic collisions.
- Payload limits.
- Browser previews not consuming messages.
- HTML escaping.
- Persistence across container restarts.

Keep the implementation small, auditable and dependency-light. Do not introduce a frontend framework or distributed architecture.

Before implementation, create `PLAN.md`, `DECISIONS.md` and `CLAUDE.md` documenting architecture, security assumptions and deployment conventions.



## Service Tiers and Future Monetization

Launch without accounts or payment processing, but design the service to accommodate authenticated users and paid subscriptions later.

### Proposed tiers

| Feature                | Anonymous | Free account |    Paid |
| ---------------------- | --------: | -----------: | ------: |
| Maximum payload        |    64 KiB |        1 MiB |  25 MiB |
| Uploads per day        |        20 |          100 |   1,000 |
| Maximum expiration     |  24 hours |       7 days | 30 days |
| Concurrent messages    |        10 |           50 |     500 |
| Password protection    |       Yes |          Yes |     Yes |
| Terminal access        |       Yes |          Yes |     Yes |
| API tokens             |        No |          Yes |     Yes |
| Revoke unread messages |        No |          Yes |     Yes |
| Custom mnemonic length |        No |          Yes |     Yes |
| Custom URL aliases     |        No |           No |     Yes |

All limits must be configurable server-side. These are provisional product defaults.

### Architectural preparation

- Centralize quota enforcement and feature entitlements.
- Keep anonymous access a first-class feature.
- Allow future integration with an external OIDC authentication provider.
- Support future API tokens for authenticated terminal usage.
- Keep account and billing records separate from ephemeral message storage.
- Never associate consumed message content with account history.
- Store only minimal aggregate usage statistics for quota enforcement.
- Anticipate Stripe subscription integration without implementing it yet.
- Allow administrators to configure plans without rebuilding the application.

### Implementation phases

1. Anonymous service, terminal API, web interface, security and configurable limits.
2. Authentication, account management, API tokens and message revocation.
3. Paid subscriptions, expanded quotas and additional features.

Do not implement phases 2 or 3 until explicitly requested. Avoid premature abstractions beyond a centralized entitlement and quota mechanism.

