# zeppiservices

A home for small, self-hosted services. They share a repo for ease of
development and delegation, but each folder stands alone: its own
dependencies, tests, Dockerfile, and README. Nothing imports across folders.

| Service | What it does | Endpoint | Local port |
|---|---|---|---|
| [`bg-remove`](bg-remove/) | Image in, transparent PNG out (`rembg`) | `POST /v1/remove-background` | 8000 |
| [`rapidocr-service`](rapidocr-service/) | Image or PDF in, text out (RapidOCR); works with Open WebUI | `POST /v1/ocr`, `PUT /process` | 8001 |
| [`shareburn`](shareburn/) | Share text that can be read once; public, [deployed differently](shareburn/README.md#deploy-with-drymcgtech) | `POST /`, `GET /{id}/raw` | 8002 |

## Deploy with Docker

You need git and Docker Engine. Run these on the machine that will host the
services. `shareburn` is the exception: see [its section](#shareburn).

```sh
git clone git@github.com:jessopb/zeppiservices.git
cd zeppiservices
```

Each service reads its settings from a `.env` file in its own folder, which git
ignores. The commands below create one with a random API key if it does not
exist. Your client app sends that key. Other settings are listed in each
folder's `.env.example`.

Each block starts from the repo root.

### bg-remove on an NVIDIA GPU

Set up the NVIDIA driver and container toolkit first: see
[RTX 2060 on Linux](bg-remove/README.md#rtx-2060-on-linux). Needs Compose 2.30+.

```sh
cd bg-remove
(umask 077; test -e .env || echo "BG_REMOVAL_API_KEY=$(openssl rand -hex 32)" > .env)
docker compose -f compose.gpu.yaml up -d --build
docker compose -f compose.gpu.yaml logs -f   # Ctrl+C stops following
```

### bg-remove on CPU

Use this instead of the GPU version, not alongside it: both use port 8000.

```sh
cd bg-remove
(umask 077; test -e .env || echo "BG_REMOVAL_API_KEY=$(openssl rand -hex 32)" > .env)
docker build -t bg-remove .
docker run -d --name bg-remove --restart unless-stopped \
  -p 127.0.0.1:8000:8000 --env-file .env \
  -v bg-model-cache:/home/app/.u2net bg-remove
```

### rapidocr-service

The GPU version has the same prerequisites as `bg-remove`. To run on CPU, uncomment
the `COMPOSE_FILE` line.

```sh
cd rapidocr-service
(umask 077; test -e .env || sed "s/^OCR_API_KEY=.*/OCR_API_KEY=$(openssl rand -hex 32)/" .env.example > .env)
# export COMPOSE_FILE=compose.yaml:compose.cpu.yaml
docker compose up -d --build
```

### shareburn

This one is a public website, deployed from your workstation with
[d.rymcg.tech](https://github.com/EnigmaCurry/d.rymcg.tech) and Traefik:

```sh
cd shareburn
make config     # asks for the domain
make install
```

Read [Before going live](shareburn/README.md#before-going-live) first. For
staging, add `instance=staging` to both commands. To try it on your own machine
with only Docker, see [Run it locally](shareburn/README.md#run-it-locally).

### Check it works

For `bg-remove` and `rapidocr-service`:

```sh
./smoke-test.sh        # or: ./smoke-test.sh bg, ./smoke-test.sh ocr
```

This sends a sample image to each service, checks the results, and prints the
timings. It needs `curl` and `python3`, and reads the keys from the `.env` files.
On its first start `bg-remove` downloads its model, and its health check fails
until that finishes. On a GPU machine, check that the OCR test says
`running on CUDA`.

To run the same test from another machine, such as through a tunnel, set the
addresses and keys yourself. Leave out the two `CF_` lines if you don't use
Cloudflare Access.

```sh
export BG_URL=https://bg.example.com OCR_URL=https://ocr.example.com
export BG_REMOVAL_API_KEY=... OCR_API_KEY=...
export CF_ACCESS_CLIENT_ID=...
export CF_ACCESS_CLIENT_SECRET=...
./smoke-test.sh
```

The ports are only reachable from the host itself. For remote access, put an
HTTPS tunnel (Cloudflare Tunnel or Tailscale) in front.

### Update, logs, stop

- **GPU bg-remove**, from `bg-remove/`: run `git pull`, then the same
  `up -d --build` command. Stop it with
  `docker compose -f compose.gpu.yaml down`.
- **CPU bg-remove:** run `git pull`, then `docker rm -f bg-remove`, then the
  same `build` and `run` commands. Logs: `docker logs -f bg-remove`.
  Stop: `docker stop bg-remove`.
- **rapidocr-service**, from its folder: run `git pull`, then
  `docker compose up -d --build`. Logs: `docker compose logs -f`.
  Stop: `docker compose down`.
- **shareburn**, from its folder: run `git pull`, then `make install`. Logs:
  `make logs`. Stop: `make stop`.

## Working on a service

```sh
cd bg-remove
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'   # rapidocr-service: pip install -r requirements-dev.txt
pytest
```

`shareburn` is written in Go. Run its tests with `./test.sh`, which needs only
Docker.

See the service's README for configuration and how to run it. The root
`.gitignore` covers every service.

## Conventions

`shareburn` is a public website, so it differs on state, auth, errors and
request IDs: see its [DECISIONS.md](shareburn/DECISIONS.md#deployment).

- **Stateless.** Request in, response out. No database, no stored uploads, and
  no credentials or business context from the calling app.
- **Auth.** `Authorization: Bearer <key>` on everything except the
  health check.
  The service refuses to start without a key.
- **Health.** `GET /healthz` (`/health` in `rapidocr-service`) returns 200 only
  when ready to serve.
- **Request IDs.** `X-Request-Id` is echoed back, or generated if absent.
- **Errors.** `{"error": {"code", "message", "requestId"}}`.
- **Busy.** Return 429 with `Retry-After`. `rapidocr-service` first waits for a
  free slot, because Open WebUI does not retry.
- **Logs.** Never log keys, image bytes, or extracted content.
- **Network.** Bind to localhost and use a tunnel for remote access.

## Adding a service

Create a folder with its own README, `pyproject.toml` (or equivalent),
Dockerfile, `.env.example`, and tests. Pick the next free port and add a row
to the table above.
