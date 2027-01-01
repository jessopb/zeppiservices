# OCR service

A stateless, authenticated HTTP wrapper around
[RapidOCR](https://github.com/RapidAI/RapidOCR) (PaddleOCR models on ONNX
Runtime). Send an image, get back text lines with positions and scores. It runs
on CPU, and the model weights ship with the package, so nothing is downloaded
at startup.

## Run locally

Python 3.11+ is required.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[cpu,test]'
export OCR_API_KEY="$(openssl rand -hex 32)"
make start
```

```sh
curl -fsS http://127.0.0.1:8001/healthz
curl -fsS \
  -H "Authorization: Bearer $OCR_API_KEY" \
  -F "image=@label.jpg;type=image/jpeg" \
  http://127.0.0.1:8001/v1/ocr
```

Run the tests with `make test`.

## Container

```sh
docker build -t ocr-service .
docker run --rm -p 127.0.0.1:8001:8001 -e OCR_API_KEY ocr-service
```

## API

`POST /v1/ocr` takes `multipart/form-data` with one `image` part: a static
JPEG, PNG, or WebP.

```json
{
  "text": "SKU 483920\n$12.99",
  "width": 640,
  "height": 240,
  "lines": [
    {
      "text": "SKU 483920",
      "score": 0.99,
      "box": [[38, 36], [318, 36], [318, 78], [38, 78]]
    }
  ]
}
```

- `box` is four `[x, y]` corners, in pixels of the `width` x `height` image.
  EXIF rotation is applied first, so that is the image as displayed.
- An image with no readable text returns 200 with empty `text` and `lines`.
- `X-Processing-Version` identifies the OCR release that produced the result.

| Status | Code | Retry? |
|---|---|---|
| 400 | `invalid_request` | no |
| 401 | `invalid_token` | no |
| 413 | `image_too_large` | no |
| 415 | `unsupported_image_type` | no |
| 422 | `image_dimensions_exceeded` | no |
| 429 | `too_busy` | yes, after `Retry-After` |
| 500 | `processing_failed` | yes |
| 503 | `model_unavailable` | yes |

One image is processed at a time. See [`.env.example`](.env.example) for
configuration; `OCR_API_KEY` is required.
