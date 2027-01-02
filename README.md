# zeppiservices

A home for small, self-hosted services. They share a repo for ease of
development and delegation, but each folder stands alone: its own
dependencies, tests, Dockerfile, and README. Nothing imports across folders.

| Service | What it does | Endpoint | Local port |
|---|---|---|---|
| [`bg-remove`](bg-remove/) | Image in, transparent PNG out (`rembg`) | `POST /v1/remove-background` | 8000 |
| [`rapidocr-service`](rapidocr-service/) | Image or PDF in, text out (RapidOCR); works with Open WebUI | `POST /v1/ocr`, `PUT /process` | 8001 |
| [`shareburn`](shareburn/) | Share text that can be read once; a public website | `POST /`, `GET /{id}/raw` | 8002 |

## Deploy with Docker

You need git and Docker Engine with Compose 2.30+. Run these on the machine that
will host the services.

```sh
git clone git@github.com:jessopb/zeppiservices.git
cd zeppiservices
```

Every service deploys the same way: a `.env` file in its own folder, which git
ignores, then `docker compose up -d --build`. The commands below create the
`.env` with a random key if it does not exist. Other settings are listed in each
folder's `.env.example`.

Each block starts from the repo root.

### bg-remove

Your client app sends the key in `.env`.

```sh
cd bg-remove
(umask 077; test -e .env || sed "s/^BG_REMOVAL_API_KEY=.*/&$(openssl rand -hex 32)/" .env.example > .env)
docker compose up -d --build
```

### rapidocr-service

Your client app sends the key in `.env`.

```sh
cd rapidocr-service
(umask 077; test -e .env || sed "s/^OCR_API_KEY=.*/&$(openssl rand -hex 32)/" .env.example > .env)
docker compose up -d --build
```

### Use an NVIDIA GPU

`bg-remove` and `rapidocr-service` run on the CPU unless you choose the GPU:

1. Set up the NVIDIA driver and container toolkit once: see
   [RTX 2060 on Linux](bg-remove/README.md#rtx-2060-on-linux).
   `rapidocr-service` needs driver 575 or newer.
2. In the service's `.env`, uncomment this line, or add it if it is missing:

   ```sh
   COMPOSE_FILE=compose.gpu.yaml
   ```
3. Run `docker compose up -d --build`. All other commands are the same as on CPU.

**If you already run `rapidocr-service` on a GPU**, add that line before you update.
The GPU used to be its default. If you set `COMPOSE_FILE` for its CPU version, stop
doing that.

### shareburn

```sh
cd shareburn
(umask 077; test -e .env || sed "s/^SHAREBURN_ENCRYPTION_KEY=.*/&$(openssl rand -hex 32)/" .env.example > .env)
docker compose up -d --build
curl -d 'Hello world' http://localhost:8002
```

This is a public website, so to go live it needs a domain and an HTTPS proxy: see
[its README](shareburn/README.md#deploy-with-docker).

If you use [d.rymcg.tech](https://github.com/EnigmaCurry/d.rymcg.tech), deploy it
from your workstation instead, with Traefik set up for you:

```sh
cd shareburn
make config     # asks for the domain
make install
```

For staging, add `instance=staging` to both commands. Details are in
[Deploy with d.rymcg.tech](shareburn/README.md#deploy-with-drymcgtech).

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

From the service's folder:

```sh
git pull && docker compose up -d --build   # update
docker compose logs -f                     # logs
docker compose down                        # stop
```

- **shareburn with d.rymcg.tech:** `git pull && make install`, `make logs` and
  `make stop`.
- **bg-remove started with `docker run`**, as this page used to say: run
  `docker rm -f bg-remove` once, then deploy it as above. It downloads its model
  again.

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
Dockerfile, `compose.yaml`, `.env.example`, and tests. Pick the next free port and
add a row to the table above.

- Once `.env` exists, `docker compose up -d --build` must be enough to run the
  service on any machine, without a GPU, a proxy or other tooling.
- A GPU version goes in `compose.gpu.yaml`, chosen with `COMPOSE_FILE` in `.env`.
- Setups for a specific platform, such as d.rymcg.tech, are extras.
