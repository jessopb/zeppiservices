import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256
from hmac import compare_digest
from io import BytesIO
import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from PIL import Image, ImageOps
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Message

from .config import Settings
from .engine import Engine, RapidOcrEngine

logger = logging.getLogger("ocr_service")
FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


def error_response(request: Request, error: ApiError) -> JSONResponse:
    request_id = request.headers.get("x-request-id") or str(uuid4())
    return JSONResponse(
        status_code=error.status,
        content={
            "error": {
                "code": error.code,
                "message": error.message,
                "requestId": request_id,
            }
        },
        headers={"X-Request-Id": request_id, **error.headers},
    )


def create_app(
    settings: Settings | None = None,
    engine_factory: Callable[[], Engine] = RapidOcrEngine,
) -> FastAPI:
    config = settings or Settings.from_env()
    expected_auth = sha256(f"Bearer {config.api_key}".encode()).digest()
    engine: Engine | None = None
    busy = asyncio.Lock()

    async def load_engine() -> None:
        nonlocal engine
        try:
            engine = await asyncio.to_thread(engine_factory)
        except Exception:
            logger.exception("engine_load_failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Load in the background so /healthz can report 503 meanwhile.
        loading = asyncio.create_task(load_engine())
        yield
        await loading

    app = FastAPI(title="OCR service", lifespan=lifespan)

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(request, exc)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return error_response(
            request,
            ApiError(
                exc.status_code, "invalid_request", str(exc.detail), dict(exc.headers or {})
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, _: Exception) -> JSONResponse:
        return error_response(
            request, ApiError(500, "processing_failed", "Text recognition failed.")
        )

    @app.get("/healthz")
    async def health() -> JSONResponse:
        ready = engine is not None
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ok" if ready else "unavailable", "modelLoaded": ready},
        )

    @app.post("/v1/ocr")
    async def ocr(request: Request) -> JSONResponse:
        # Authenticate before reading the body, so the form is parsed by hand
        # below instead of through FastAPI's File() parameters.
        supplied = sha256(request.headers.get("authorization", "").encode()).digest()
        if not compare_digest(supplied, expected_auth):
            raise ApiError(401, "invalid_token", "Authentication failed.")
        if engine is None:
            raise ApiError(503, "model_unavailable", "The model is unavailable.")
        if busy.locked():
            raise ApiError(
                429,
                "too_busy",
                "The service is at its processing limit.",
                {"Retry-After": str(config.retry_after_seconds)},
            )

        async with busy:
            limited = Request(request.scope, limit_body(request, config.max_body_bytes))
            async with limited.form(max_files=1) as form:
                upload = form.get("image")
                if not isinstance(upload, UploadFile):
                    raise ApiError(400, "invalid_request", "The image part is required.")
                source = await upload.read()
                media_type = upload.content_type
            image = await asyncio.to_thread(
                decode, source, media_type, config.max_dimension
            )
            lines = await asyncio.to_thread(engine.read, image)

        return JSONResponse(
            {
                "text": "\n".join(line.text for line in lines),
                "width": image.width,
                "height": image.height,
                "lines": [asdict(line) for line in lines],
            },
            headers={
                "X-Processing-Version": engine.version,
                "X-Request-Id": request.headers.get("x-request-id") or str(uuid4()),
            },
        )

    return app


def limit_body(request: Request, max_bytes: int):
    error = ApiError(413, "image_too_large", "The request body is too large.")
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > max_bytes:
        raise error
    received = 0

    async def receive() -> Message:
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > max_bytes:
            raise error
        return message

    return receive


def decode(source: bytes, media_type: str | None, max_dimension: int) -> Image.Image:
    expected = FORMATS.get(media_type or "")
    if expected is None:
        raise ApiError(
            415, "unsupported_image_type", "Only JPEG, PNG and WebP images are supported."
        )
    try:
        with Image.open(BytesIO(source), formats=[expected]) as image:
            if getattr(image, "n_frames", 1) != 1:
                raise ApiError(
                    415, "unsupported_image_type", "Animated images are not supported."
                )
            if max(image.size) > max_dimension:
                raise ApiError(
                    422,
                    "image_dimensions_exceeded",
                    "The image exceeds the maximum dimension.",
                )
            # Phone photos are often stored sideways with an EXIF rotation.
            upright = ImageOps.exif_transpose(image)
            if "A" in upright.getbands() or "transparency" in upright.info:
                # Put transparency on white, or dark text can land on black.
                rgba = upright.convert("RGBA")
                white = Image.new("RGBA", rgba.size, "white")
                return Image.alpha_composite(white, rgba).convert("RGB")
            return upright.convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise ApiError(
            415, "unsupported_image_type", "The image could not be decoded."
        ) from None
