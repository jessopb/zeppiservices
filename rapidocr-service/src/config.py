"""Settings, read from OCR_* environment variables."""

from dataclasses import dataclass, fields
import os


@dataclass(frozen=True)
class Settings:
    api_key: str
    provider: str = "cuda"
    gpu_device: int = 0
    model: str = "small"
    max_upload_mb: int = 50
    max_image_dimension: int = 10000
    max_pdf_pages: int = 200
    pdf_dpi: int = 200
    concurrency: int = 1
    queue_timeout: int = 300
    log_level: str = "info"

    def __post_init__(self) -> None:
        if not self.api_key:
            raise ValueError("OCR_API_KEY must be set")
        if self.provider not in {"cpu", "cuda"}:
            raise ValueError("OCR_PROVIDER must be cpu or cuda")
        if self.model not in {"tiny", "small", "medium"}:
            raise ValueError("OCR_MODEL must be tiny, small or medium")
        if self.log_level not in {"debug", "info", "warning", "error"}:
            raise ValueError("OCR_LOG_LEVEL must be debug, info, warning or error")
        if self.gpu_device < 0 or self.queue_timeout < 0:
            raise ValueError("OCR_GPU_DEVICE and OCR_QUEUE_TIMEOUT cannot be negative")
        for name in (
            "max_upload_mb", "max_image_dimension", "max_pdf_pages", "pdf_dpi", "concurrency"
        ):
            if getattr(self, name) < 1:
                raise ValueError(f"OCR_{name.upper()} must be positive")

    @classmethod
    def from_env(cls) -> "Settings":
        values = {"api_key": ""}
        for field in fields(cls):
            value = os.getenv(f"OCR_{field.name.upper()}", "")
            if value:
                values[field.name] = field.type(value)
        return cls(**values)
