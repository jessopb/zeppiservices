FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=4 \
    U2NET_HOME=/home/app/.u2net

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ARG BACKEND=cpu
ENV BG_REMOVAL_BACKEND=${BACKEND} PYTHONPATH=/app/src
COPY pyproject.toml requirements-gpu.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    case "$BACKEND" in \
      cpu) python -c 'import tomllib; print(*tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"], sep="\n")' > requirements-cpu.txt ;; \
      gpu) ;; \
      *) exit 1 ;; \
    esac && pip install -r "requirements-${BACKEND}.txt" && pip check

RUN useradd --create-home --uid 10001 app
RUN mkdir -p /home/app/.u2net && chown -R app:app /home/app
COPY src ./src
USER app

EXPOSE 8000
CMD ["uvicorn", "bg_remove_service.main:app", "--host", "0.0.0.0", "--port", "8000"]
