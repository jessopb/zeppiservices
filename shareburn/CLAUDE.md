# Shareburn

Read `PLAN.md` (specification) and `DECISIONS.md` (choices and security
assumptions) before changing behavior.

- Only phase 1 is in scope. Do not start accounts or payments unless asked.
- No new dependencies or frontend framework without asking.
- `server.take` is the only way to read a message. Any new route must not
  consume on HEAD, prefetch or a wrong password.
- Never log paths, identifiers, addresses, headers or bodies.
- Changing the Argon2 constants or key labels in `seal.go` makes stored messages
  unreadable.
- A new setting goes in `config.go`, `.env-dist` and `docker-compose.yaml`.
- `.env.example` is a symlink to `.env-dist`. `.env_*` files hold secrets: never
  commit or print them.
- Test with `./test.sh` (needs Docker, not Go). `./test.sh unit` is the fast part.
- Deployment follows d.rymcg.tech external projects: `make config`, then
  `make install`. Never run `config-dist` over an existing instance.
