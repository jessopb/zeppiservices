from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    api_key: str
    max_body_bytes: int = 12 * 1024 * 1024
    max_dimension: int = 4096
    retry_after_seconds: int = 5

    @classmethod
    def from_env(cls) -> "Settings":
        api_key = os.getenv("OCR_API_KEY", "")
        if not api_key:
            raise RuntimeError("OCR_API_KEY must be set")
        return cls(
            api_key=api_key,
            max_body_bytes=int(os.getenv("OCR_MAX_BODY_BYTES", str(cls.max_body_bytes))),
            max_dimension=int(os.getenv("OCR_MAX_DIMENSION", str(cls.max_dimension))),
            retry_after_seconds=int(
                os.getenv("OCR_RETRY_AFTER_SECONDS", str(cls.retry_after_seconds))
            ),
        )
