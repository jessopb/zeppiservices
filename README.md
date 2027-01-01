# zeppiservices

A home for small, self-hosted services. They share a repo for ease of
development and delegation, but each folder stands alone: its own
dependencies, tests, Dockerfile, and README. Nothing imports across folders.

| Service | What it does | Endpoint | Local port |
|---|---|---|---|
| [`bg-remove`](bg-remove/) | Image in, transparent PNG out (`rembg`) | `POST /v1/remove-background` | 8000 |
| [`ocr`](ocr/) | Image in, text lines with boxes and scores out (RapidOCR) | `POST /v1/ocr` | 8001 |

## Deploy with Docker

You need git and Docker Engine. Run these on the machine that will host the
services.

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

### ocr (CPU)

```sh
cd ocr
(umask 077; test -e .env || echo "OCR_API_KEY=$(openssl rand -hex 32)" > .env)
docker build -t ocr .
docker run -d --name ocr --restart unless-stopped \
  -p 127.0.0.1:8001:8001 --env-file .env ocr
```

### Check it works

```sh
curl http://127.0.0.1:8000/healthz   # bg-remove
curl http://127.0.0.1:8001/healthz   # ocr
```

Both should answer `{"status":"ok","modelLoaded":true}`. On its first start
`bg-remove` downloads its model, and reports `unavailable` until that finishes.
Then send a real image from the repo root:

```sh
. bg-remove/.env
curl -f -H "Authorization: Bearer $BG_REMOVAL_API_KEY" \
  -F "image=@photo.png;type=image/png" \
  http://127.0.0.1:8000/v1/remove-background -o cutout.png

. ocr/.env
curl -f -H "Authorization: Bearer $OCR_API_KEY" \
  -F "image=@photo.png;type=image/png" http://127.0.0.1:8001/v1/ocr
```

The ports are only reachable from the host itself. For remote access, put an
HTTPS tunnel (Cloudflare Tunnel or Tailscale) in front.

### Update, logs, stop

- **GPU bg-remove**, from `bg-remove/`: run `git pull`, then the same
  `up -d --build` command. Stop it with
  `docker compose -f compose.gpu.yaml down`.
- **CPU containers:** run `git pull`, then `docker rm -f bg-remove` (or `ocr`),
  then the same `build` and `run` commands. Logs: `docker logs -f bg-remove`.
  Stop: `docker stop bg-remove`.

## Working on a service

```sh
cd ocr   # or bg-remove
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[cpu,test]'   # bg-remove: '.[test]'
make test
```

See the service's README for configuration and how to run it. The root
`.gitignore` covers every service.

## Conventions

- **Stateless.** Request in, response out. No database, no stored uploads, and
  no credentials or business context from the calling app.
- **Auth.** `Authorization: Bearer <key>` on everything except `GET /healthz`.
  The service refuses to start without a key.
- **Health.** `GET /healthz` returns 200 when ready to serve, otherwise 503.
- **Request IDs.** `X-Request-Id` is echoed back, or generated if absent.
- **Errors.** `{"error": {"code", "message", "requestId"}}`.
- **Busy.** Return 429 with `Retry-After`; do not queue internally.
- **Logs.** Never log keys, image bytes, or extracted content.
- **Network.** Bind to localhost and use a tunnel for remote access.

## Adding a service

Create a folder with its own README, `pyproject.toml` (or equivalent),
Dockerfile, `.env.example`, and tests. Pick the next free port and add a row
to the table above.
