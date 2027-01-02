# RapidOCR service

A small HTTP wrapper around [RapidOCR](https://github.com/RapidAI/RapidOCR)
that reads text in images and scanned PDFs, on an NVIDIA GPU or on CPU. It works
as an [Open WebUI](https://openwebui.com) document extraction engine and as a
plain API for other programs.

Documents are never written to disk outside the container's in-memory `/tmp`,
kept after the response, or logged.

## Deploy

```sh
(umask 077; test -e .env || sed "s/^OCR_API_KEY=.*/&$(openssl rand -hex 32)/" .env.example > .env)
docker compose up -d --build
docker compose logs -f
```

This runs on CPU, from a 1 GB image with no CUDA libraries.

**NVIDIA GPU:** uncomment this line in `.env`, then run the same commands:

```sh
COMPOSE_FILE=compose.gpu.yaml
```

It needs Docker Compose 2.30+, the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html),
and NVIDIA driver 575 or newer. Check the toolkit first with
`docker run --rm --gpus all ubuntu:24.04 nvidia-smi`. The image takes about
10 GB of disk, mostly CUDA.

**Upgrading from a version with `compose.cpu.yaml`:** the default used to be the
GPU. On a GPU machine, add the line above to your `.env` before you update, or the
service moves to the CPU. On a CPU machine, stop setting `COMPOSE_FILE`.

Check it:

```sh
curl http://127.0.0.1:8001/health
. ./.env
curl -H "Authorization: Bearer $OCR_API_KEY" -F image=@tests/data/en.jpg \
  http://127.0.0.1:8001/v1/ocr
```

In GPU mode `/health` must show `"provider":"CUDAExecutionProvider"`.

### Share it on the LAN

By default only the host itself can connect. Set `OCR_BIND` in `.env` to the
host's LAN address (for example `192.168.1.20`) and run `docker compose up -d`
again. Ports published by Docker usually bypass firewalls such as `ufw`, so do
not use `0.0.0.0` on a machine with a public address. Traffic is plain HTTP.

### GPU mode never falls back to CPU

ONNX Runtime silently uses the CPU when CUDA fails to load. At startup this
service reads a sample image, then profiles each model and checks that its
convolutions ran on the GPU. If not, it exits with an error, and Docker keeps
restarting it: see `docker compose logs`.

## Configuration

Set these in `.env`, then run `docker compose up -d`.

| Variable | Default | Meaning |
|---|---|---|
| `OCR_API_KEY` | required | Key that clients send as a bearer token |
| `OCR_BIND`, `OCR_PORT` | `127.0.0.1`, `8001` | Address and port on the host |
| `OCR_GPU_DEVICE` | `0` | GPU number |
| `OCR_MODEL` | `small` | `tiny`, `small` or `medium` PP-OCRv6 models; all are in the image |
| `OCR_MAX_UPLOAD_MB` | `50` | Largest upload |
| `OCR_MAX_IMAGE_DIMENSION` | `10000` | Longest image side, in pixels |
| `OCR_MAX_PDF_PAGES` | `200` | Most pages in one PDF |
| `OCR_PDF_DPI` | `200` | Resolution for scanned PDF pages |
| `OCR_CONCURRENCY` | `1` | Requests processed at once; each adds to peak VRAM |
| `OCR_QUEUE_TIMEOUT` | `300` | Seconds to wait for a turn before a 429 |
| `OCR_LOG_LEVEL` | `info` | `debug`, `info`, `warning` or `error` |

`OCR_PROVIDER` (`cuda` or `cpu`) is set by the Compose files.

## API

Interactive docs are at `/docs` and the schema is at `/openapi.json`. Everything
except those and `/health` needs `Authorization: Bearer <key>`.

### `POST /v1/ocr`

Multipart form with an `image` part: JPEG, PNG or WebP. EXIF orientation is
applied automatically. Add `?rotation=90`, `180` or `270` to turn the image
clockwise as well.

```json
{
  "text": "SKU 483920",
  "lines": [
    {"text": "SKU 483920", "score": 0.9966, "box": [[34, 30], [316, 30], [316, 88], [34, 88]]}
  ],
  "width": 640,
  "height": 240,
  "durationMs": 41.3
}
```

`box` is four `[x, y]` corners in pixels of the upright image, whose size is
`width` by `height`. No text found is a 200 with empty `text` and `lines`.

### `PUT /process`

The Open WebUI contract: the body is the raw file, either a PDF or an image. The
response is a list with one `{"page_content", "metadata"}` entry per page that
has text, in page order. `metadata` holds the zero-based `page`, `page_label`,
`total_pages`, and `extraction` (`text` or `ocr`).

PDF pages with at least 32 letters or digits of embedded text use that text
directly. Other pages are rendered and read with OCR.

### Errors

`{"error": {"code", "message", "requestId"}}`, with the same ID in the
`X-Request-Id` header. Send your own `X-Request-Id` to trace a request.

| Status | Codes |
|---|---|
| 400 | `invalid_request` |
| 401 | `invalid_token` |
| 413 | `upload_too_large` |
| 415 | `unsupported_type` |
| 422 | `invalid_image`, `image_too_large`, `invalid_pdf`, `encrypted_pdf`, `too_many_pages`, `no_text_found` |
| 429 | `busy` (see `Retry-After`) |
| 500 | `processing_failed` |

## Open WebUI

In **Settings > Documents** (admin), set **Content Extraction Engine** to
**External**, then:

- **Document Loader URL:** `http://<host>:8001`, without `/process`.
- **API Key:** your `OCR_API_KEY`. If it is empty, Open WebUI silently uses its
  built-in loaders instead.

If Open WebUI runs in Docker, `127.0.0.1` means its own container. Use the LAN
address from `OCR_BIND`, or put both containers on one Docker network and use
`http://ocr:8001`.

**Limitations compared with the default engine:**

- **Open WebUI sends every file here, not just PDFs and images.** Uploads of
  Word, Excel, text, Markdown and other files fail with a 415 while this engine
  is selected.
- On a page with embedded text, text inside its pictures is not read.
- Tables, columns and headings come out as plain lines of text.
- Password-protected PDFs are rejected.
- A document with no text fails with `no_text_found`.

## Hardware compatibility

| Component | Version | Why |
|---|---|---|
| RapidOCR | 3.10.1 | PP-OCRv6 models |
| ONNX Runtime | 1.26.0 | Last PyPI release [built for CUDA 12](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#requirements) (12.8+) |
| CUDA, cuDNN | 12.9, 9.10 | From the NVIDIA base image |

**CPUs without AVX2 (Ivy Bridge, such as the i7-3770):** both images ran the
full OCR pipeline on CPU under QEMU's `IvyBridge` model, which rejects AVX2
instructions. Inference on such a CPU is slower than on one with AVX2.

**Not yet verified:** inference on a real GPU. This was developed on a machine
without one. The image's CUDA libraries all resolve, and it correctly refuses to
start without a GPU.

## Performance

`tests/data/ch_en_num.jpg` (323x430, about 17 lines), `small` model:

| | i5-4250U laptop, CPU | RTX 2060 |
|---|---|---|
| Cold start | 6.6 s | not measured |
| Median latency | 1.8 s | not measured |
| 4 clients | 0.55 images/s | not measured |
| RAM, idle / after load | 150 / 305 MB | not measured |
| VRAM | none | not measured |

To fill in the GPU column, with the service running:

```sh
. ./.env; export OCR_API_KEY
python3 tests/benchmark.py
docker stats --no-stream
nvidia-smi --query-compute-apps=name,used_memory --format=csv
```

On that CPU the `medium` model took 47 seconds just to start, so use it only with
a GPU.

## Development

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

- `src/engine.py`: RapidOCR and the CUDA checks.
- `src/documents.py`: image decoding and PDF pages.
- `src/api.py`: HTTP, authentication and limits.
- `src/config.py`: environment variables.

`tests/test_integration.py` uses the real models; the rest use a stand-in.

### Upgrading dependencies

1. Change the version in `requirements.txt`, or in both `requirements-cpu.txt`
   and `requirements-cuda.txt` for ONNX Runtime. Keep those two the same.
2. In a fresh virtual environment, install, run `pip check` and `pytest`, and
   update the transitive pins from `pip freeze`.
3. For ONNX Runtime 1.27 or newer, also move the `base-cuda` image in the
   `Dockerfile` to a CUDA 13 `cudnn-runtime` tag. CUDA 13 needs driver 580+.
4. Base images are pinned by digest. Get a new one with
   `docker buildx imagetools inspect <image>`.
5. Rebuild, then run the benchmark on the GPU machine.

RapidOCR pins the models: each release lists their SHA-256 and checks them as the
image is built. Ubuntu packages are not pinned.
