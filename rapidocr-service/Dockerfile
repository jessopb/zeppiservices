# syntax=docker/dockerfile:1
# Build with --build-arg PROVIDER=cpu for an image without any CUDA libraries.
ARG PROVIDER=cuda

FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09 AS base-cpu
FROM nvidia/cuda:12.9.2-cudnn-runtime-ubuntu24.04@sha256:070f8f2672df1b05b84c0409a5fd1d54ddfd646e5b9d8dee7878131271b563fc AS base-cuda

FROM base-${PROVIDER}
ARG PROVIDER=cuda
ENV OCR_PROVIDER=${PROVIDER} \
    PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv

WORKDIR /app
COPY requirements.txt requirements-${PROVIDER}.txt ./
RUN pip install --no-cache-dir -r requirements-${PROVIDER}.txt && pip check

# Put every selectable model in the image. RapidOCR checks their SHA-256.
RUN python - <<'EOF'
from PIL import Image, ImageDraw, ImageFont
from rapidocr import ModelType, RapidOCR

sample = Image.new("RGB", (480, 120), "white")
ImageDraw.Draw(sample).text((30, 30), "READY", "black", ImageFont.load_default(size=48))
for size in ("tiny", "small", "medium"):
    model = ModelType(size)
    result = RapidOCR(params={"Det.model_type": model, "Rec.model_type": model})(sample)
    assert result.txts, size
EOF

COPY src ./src
RUN useradd --uid 10001 --no-create-home app
USER app

EXPOSE 8001
HEALTHCHECK --start-period=2m --interval=30s --timeout=5s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=4)"]
CMD ["python", "src/api.py"]
