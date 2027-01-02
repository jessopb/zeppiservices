# Shareburn

Share text that can be read once. Upload from a browser or with curl, send the
link, and the text is destroyed when it is read. No accounts.

[PLAN.md](PLAN.md) is the specification. [DECISIONS.md](DECISIONS.md) explains
the choices it left open and the security assumptions.

## Use it from a terminal

```sh
curl -d 'Hello world' https://shareburn.com                # a string
curl --data-binary @secret.txt https://shareburn.com       # a file
some-command | curl --data-binary @- https://shareburn.com # stdin
```

The reply is the link. To read and destroy the text, add `/raw`:

```sh
curl https://shareburn.com/amber-falcon-river/raw
```

With a password, which curl asks for, or `-u 'burn:mypassword'` in a script:

```sh
curl -u burn --data-binary @secret.txt https://shareburn.com
curl -u burn https://shareburn.com/amber-falcon-river/raw
```

The same with wget:

```sh
wget -qO- --post-file=secret.txt https://shareburn.com
wget -qO- https://shareburn.com/amber-falcon-river/raw

wget -qO- --auth-no-challenge --user=burn --ask-password --post-file=secret.txt https://shareburn.com
wget -qO- --user=burn --ask-password https://shareburn.com/amber-falcon-river/raw
```

**Do not leave out `--auth-no-challenge` when uploading with wget.** Without it
wget never sends the password, and the text is stored unprotected.

- Always type `https://`. With plain `http://`, the text crosses the network
  unencrypted before any redirect.
- `curl -d @file` strips newlines. Use `--data-binary`.
- Text must be UTF-8, up to 64 KiB. By default it is deleted after 10 minutes,
  and each address can upload once per minute. The server can change these.
- Share the link without `/raw`. Opening it in a browser or a chat preview does
  not destroy the text, but any tool that fetches `/raw` like curl does.

## What it does not protect against

- **Interrupted downloads are lost.** The text is destroyed before it is sent.
- **The link is the secret.** Three words are about 39 bits. Rate limits make
  guessing impractical, but use a password for anything sensitive and send it
  separately.
- **Deletion is logical.** SQLite overwrites deleted data, but SSDs, snapshots
  and backups may keep old blocks.
- **The server operator can read unprotected messages.**

## Run it locally

Needs only Docker. From this folder:

```sh
(umask 077; test -e .env || sed "s/^SHAREBURN_ENCRYPTION_KEY=.*/&$(openssl rand -hex 32)/" .env.example > .env)
docker compose -f docker-compose.yaml -f docker-compose.local.yaml up -d --build
curl -d 'Hello world' http://localhost:8002
```

Stop it with the same command and `down` (add `-v` to delete the messages).

## Test

```sh
./test.sh            # everything
./test.sh unit       # gofmt, go vet, go test -race
./test.sh container  # real curl uploads against a container that is replaced
```

The first run compiles SQLite and takes a few minutes. With Go 1.27 and a C
compiler installed, `go test ./...` also works.

## Deploy with d.rymcg.tech

You need a working
[d.rymcg.tech](https://github.com/EnigmaCurry/d.rymcg.tech) setup, with the
checkout in `~/git/vendor/enigmacurry/d.rymcg.tech`, and Traefik installed on
the current Docker context. Point the domain's DNS at the server and make sure
Traefik's certificates cover it.

```sh
make config    # asks for the domain, sets the base URL, creates the key
make install
make open
```

Staging is a separate instance with its own domain, key, volume and settings:

```sh
make config instance=staging
make install instance=staging
```

Without the interactive wizard (`config-dist` overwrites an existing config):

```sh
make config-dist
make reconfigure var=SHAREBURN_TRAEFIK_HOST=shareburn.com
make reconfigure var=SHAREBURN_INSTANCE=default
make install
```

To update, `git pull` and `make install`. Messages survive.

- For production, set `SHAREBURN_DEPLOY_BRANCH=master` with `make reconfigure`.
  `make install` then refuses other branches and uncommitted changes.
- `make uninstall` and `make destroy` (which deletes the messages) refuse to run
  until `SHAREBURN_INSTANCE_PROTECTION=false`.
- The container has labels for a
  [Homepage](https://github.com/EnigmaCurry/d.rymcg.tech/tree/master/homepage)
  dashboard. Change them with the `SHAREBURN_HOMEPAGE_*` settings.

### Before going live

- **Keep Traefik's access log off** (`TRAEFIK_ACCESS_LOGS_ENABLED=false`, the
  default). Shareburn turns it off for its own route, but while the container is
  stopped or starting that route does not exist, and Traefik would log the
  requested links.
- **Check the free disk space.** Messages can take up to
  `SHAREBURN_MAX_STORED_BYTES` (1 GiB). Past that, all uploads are refused until
  messages are read or expire.
- **Leave the volume out of backups.** Do not add `shareburn_data` or
  `shareburn_staging_data` to `BACKUP_VOLUMES`.
- **If something sits in front of Traefik**, such as a load balancer, configure
  its proxy protocol. Otherwise all clients share one rate limit.

## Settings

Every setting is an environment variable, documented in
[`.env-dist`](.env-dist). `.env.example` is a link to the same file. The
container also accepts `SHAREBURN_PORT` (8080) and `SHAREBURN_DATABASE_PATH`.

`GET /healthz` returns 200 when the database is usable.
