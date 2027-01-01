from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    api_key: str
    model_name: str = "isnet-general-use"
    model_version: str = "rembg-2.0.75+isnet-general-use"
    max_body_bytes: int = 12 * 1024 * 1024
    max_dimension: int = 4096
    concurrency: int = 1
    retry_after_seconds: int = 5
    backend: str = "cpu"

    def __post_init__(self) -> None:
        if self.backend not in {"cpu", "gpu"}:
            raise ValueError("BG_REMOVAL_BACKEND must be cpu or gpu")
        if self.concurrency < 1:
            raise ValueError("BG_REMOVAL_CONCURRENCY must be positive")

    @classmethod
    def from_env(cls) -> "Settings":
        api_key = os.getenv("BG_REMOVAL_API_KEY", "")
        if not api_key:
            raise RuntimeError("BG_REMOVAL_API_KEY must be set")

        model = os.getenv("BG_REMOVAL_MODEL", "isnet-general-use")
        return cls(
            backend=os.getenv("BG_REMOVAL_BACKEND", "cpu"),
            api_key=api_key,
            model_name=model,
            model_version=os.getenv(
                "BG_REMOVAL_PROCESSING_VERSION",
                f"rembg-2.0.75+{model}",
            ),
            max_body_bytes=int(
                os.getenv("BG_REMOVAL_MAX_BODY_BYTES", str(12 * 1024 * 1024))
            ),
            max_dimension=int(os.getenv("BG_REMOVAL_MAX_DIMENSION", "4096")),
            concurrency=int(os.getenv("BG_REMOVAL_CONCURRENCY", "1")),
            retry_after_seconds=int(os.getenv("BG_REMOVAL_RETRY_AFTER_SECONDS", "5")),
        )
