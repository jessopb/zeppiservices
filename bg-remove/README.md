# Background-removal service

A stateless, authenticated HTTP wrapper around `rembg`, implementing
[`docs/image-processing-service-spec.md`](docs/image-processing-service-spec.md).

## Run locally

Python 3.11+ is required. The first startup downloads the configured model
weights into the runtime user's cache.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
export BG_REMOVAL_API_KEY="$(openssl rand -hex 32)"
uvicorn bg_remove_service.main:app --host 127.0.0.1 --port 8000
```

```sh
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS \
  -H "Authorization: Bearer $BG_REMOVAL_API_KEY" \
  -H "X-Request-Id: local-test" \
  -F image=@product.webp \
  http://127.0.0.1:8000/v1/remove-background \
  --output cutout.png
```

## Container

```sh
docker build -t background-removal-service .
docker run --rm -p 127.0.0.1:8000:8000 \
  -e BG_REMOVAL_API_KEY \
  -v bg-model-cache:/home/app/.u2net \
  background-removal-service
```

This image installs the CPU build of ONNX Runtime. `OMP_NUM_THREADS` defaults
to `4`; adjust it to the number of CPU cores you want inference to use:

```sh
docker run --rm -p 127.0.0.1:8000:8000 \
  -e BG_REMOVAL_API_KEY \
  -e OMP_NUM_THREADS=8 \
  -v bg-model-cache:/home/app/.u2net \
  background-removal-service
```

The first start downloads the model into the named `bg-model-cache` volume.
`/healthz` returns `503` until that download and model initialization finish,
then changes to `200`.

Terminate TLS with the chosen outbound tunnel. Do not expose the app directly
to the public internet or pass it storage/database credentials.

## Configuration

See [`.env.example`](.env.example). `BG_REMOVAL_API_KEY` is mandatory. Keep
`BG_REMOVAL_PROCESSING_VERSION` tied to the deployed library, model, and
weights revision so downstream reprocessing can distinguish outputs.

Run the contract tests with `pytest`.

## RTX 2060 on Linux

Use Docker Engine with Compose 2.30+ and a current NVIDIA driver supporting
CUDA 12. Install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
The GPU image includes CUDA and cuDNN libraries. For a standard rootful Docker
installation, configure the runtime once. Restarting Docker can interrupt
other containers.

```sh
nvidia-smi
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
docker run --rm --gpus all ubuntu:24.04 nvidia-smi
```

Both checks should list the RTX 2060. From this folder (`bg-remove/`) on the GPU PC,
generate a key once or set BG_REMOVAL_API_KEY in your existing .env.
Keep the key for your API client.

```sh
(umask 077; test -e .env || printf 'BG_REMOVAL_API_KEY=%s\n' "$(openssl rand -hex 32)" > .env)
docker compose -f compose.gpu.yaml up -d --build
docker compose -f compose.gpu.yaml logs -f
```

Ctrl+C stops following logs and leaves the service running. Allow time for
the initial model download. The GPU build requires the model session to
register CUDA. A CPU-only session leaves the service unavailable.

```sh
curl -fsS http://127.0.0.1:8000/healthz
nvidia-smi
```

Run the sample request above with the same key and a real product image.
Watch GPU usage with `watch -n 1 nvidia-smi` during repeated requests.
The port is local to the GPU PC. Use the authenticated tunnel for remote access.
Compose keeps the model cache and restarts the service after reboot.
Stop it with `docker compose -f compose.gpu.yaml down`.

The GPU service runs a warm-up prediction before reporting readiness. If model
loading or warm-up fails, it returns HTTP 503 and retries after 5 seconds,
doubling the delay up to 60 seconds. Check the logs for persistent errors.
Compose reads the settings in `.env.example` from your local `.env`. Keep
the processing version in sync when changing models.

A plain `pip install .` includes the CPU runtime. For a local GPU install
on Linux amd64 with Python 3.12, use a fresh virtual environment and run
the following from this folder. Keep CPU and GPU runtimes separate.

```sh
pip install -r requirements-gpu.txt
export BG_REMOVAL_BACKEND=gpu
uvicorn --app-dir src bg_remove_service.main:app --host 127.0.0.1 --port 8000
```

Set the API key in your shell before starting Uvicorn. When changing runtime
dependencies, update both the CPU package metadata and GPU pins as applicable.
