import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
from hmac import compare_digest
from io import BytesIO
import json
import logging
import time
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI, File, Form, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from PIL import Image, UnidentifiedImageError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import Settings
from .processor import NoForegroundDetected, Processor, RembgProcessor

logger = logging.getLogger("bg_remove_service")
ALLOWED_MEDIA_TYPES = {"image/png", "image/webp"}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        try:
            content_length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            content_length = 0
        if content_length > self.max_bytes:
            await self._reject(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise ApiError(
                        413,
                        "image_too_large",
                        "The request body exceeds the maximum allowed size.",
                    )
            return message

        try:
            await self.app(scope, limited_receive, send)
        except ApiError as error:
            await api_error_response(scope, receive, send, error)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        error = ApiError(
            413,
            "image_too_large",
            "The request body exceeds the maximum allowed size.",
        )
        await api_error_response(scope, receive, send, error)


def request_id_from_scope(scope: Scope) -> str:
    for name, value in scope["headers"]:
        if name.lower() == b"x-request-id":
            return value.decode("latin-1")
    return str(uuid4())


async def api_error_response(
    scope: Scope, receive: Receive, send: Send, error: ApiError
) -> None:
    request_id = request_id_from_scope(scope)
    response = JSONResponse(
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
    await response(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    processor: Processor | None = None,
) -> FastAPI:
    configured = settings or Settings.from_env()

    async def load_model(app: FastAPI) -> None:
        delay = 5
        while app.state.processor is None:
            try:
                app.state.processor = await asyncio.to_thread(
                    RembgProcessor,
                    configured.model_name,
                    configured.model_version,
                    configured.backend,
                )
            except Exception:
                logger.exception("model_load_failed, retrying in %s seconds", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if processor is not None:
            yield
            return
        async with asyncio.TaskGroup() as tasks:
            loader = tasks.create_task(load_model(app))
            try:
                yield
            finally:
                loader.cancel()

    app = FastAPI(title="Background removal service", lifespan=lifespan)
    app.state.settings = configured
    app.state.processor = processor
    app.state.slots = asyncio.Semaphore(configured.concurrency)
    app.add_middleware(BodyLimitMiddleware, max_bytes=configured.max_body_bytes)

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        started = time.monotonic()
        request_id = request.headers.get("x-request-id") or str(uuid4())
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request_failed",
                extra={"method": request.method, "path": request.url.path},
            )
            raise
        logger.info(
            "request_complete",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
                "request_id": request_id,
            },
        )
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        request_id = request.headers.get("x-request-id") or str(uuid4())
        return JSONResponse(
            status_code=exc.status,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "requestId": request_id,
                }
            },
            headers={"X-Request-Id": request_id, **exc.headers},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return error_json(
            request, ApiError(400, "invalid_request", "The request is malformed.")
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if exc.status_code == 400:
            return error_json(
                request, ApiError(400, "invalid_request", "The request is malformed.")
            )
        request_id = request.headers.get("x-request-id") or str(uuid4())
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": "invalid_request",
                    "message": str(exc.detail),
                    "requestId": request_id,
                }
            },
            headers={"X-Request-Id": request_id},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        request_id = request.headers.get("x-request-id") or str(uuid4())
        logger.exception("processing_failed")
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "processing_failed",
                    "message": "Background removal failed.",
                    "requestId": request_id,
                }
            },
            headers={"X-Request-Id": request_id},
        )

    @app.get("/healthz")
    async def health() -> JSONResponse:
        available = app.state.processor is not None
        return JSONResponse(
            status_code=200 if available else 503,
            content={"status": "ok" if available else "unavailable", "modelLoaded": available},
        )

    @app.post("/v1/remove-background")
    async def remove_background(
        request: Request,
        image: Annotated[UploadFile | None, File()] = None,
        options: Annotated[str | None, Form()] = None,
        authorization: Annotated[str | None, Header()] = None,
        x_request_id: Annotated[str | None, Header()] = None,
    ) -> Response:
        request_id = x_request_id or str(uuid4())
        expected = sha256(f"Bearer {configured.api_key}".encode()).digest()
        supplied = sha256((authorization or "").encode()).digest()
        if not compare_digest(supplied, expected):
            raise ApiError(401, "invalid_token", "Authentication failed.")

        if app.state.processor is None:
            raise ApiError(503, "model_unavailable", "The model is unavailable.")
        if image is None:
            raise ApiError(400, "invalid_request", "The image part is required.")
        if image.content_type not in ALLOWED_MEDIA_TYPES:
            raise ApiError(
                415,
                "unsupported_image_type",
                "Only static PNG and WebP images are supported.",
            )
        if options is not None:
            try:
                parsed: Any = json.loads(options)
            except json.JSONDecodeError:
                raise ApiError(400, "invalid_request", "Options must be valid JSON.")
            if not isinstance(parsed, dict):
                raise ApiError(400, "invalid_request", "Options must be a JSON object.")

        if app.state.slots.locked():
            raise ApiError(
                429,
                "too_busy",
                "The service is at its processing limit.",
                headers={"Retry-After": str(configured.retry_after_seconds)},
            )

        await app.state.slots.acquire()
        try:
            source = await image.read(configured.max_body_bytes + 1)
            if len(source) > configured.max_body_bytes:
                raise ApiError(
                    413,
                    "image_too_large",
                    "The image exceeds the maximum allowed size.",
                )
            decoded = decode_and_validate(source, image.content_type, configured)
            try:
                result = await asyncio.to_thread(app.state.processor.remove, decoded)
            except NoForegroundDetected:
                raise ApiError(
                    422,
                    "no_foreground_detected",
                    "No distinct foreground subject was found.",
                )
        finally:
            app.state.slots.release()
            await image.close()

        return Response(
            result,
            media_type="image/png",
            headers={
                "X-Processing-Version": app.state.processor.version,
                "X-Request-Id": request_id,
            },
        )

    return app


def error_json(request: Request, error: ApiError) -> JSONResponse:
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


def decode_and_validate(source: bytes, media_type: str, settings: Settings) -> Image.Image:
    try:
        with Image.open(BytesIO(source)) as decoded:
            expected_format = "PNG" if media_type == "image/png" else "WEBP"
            if decoded.format != expected_format:
                raise ApiError(
                    415,
                    "unsupported_image_type",
                    "The declared image type does not match its contents.",
                )
            if getattr(decoded, "n_frames", 1) != 1 or getattr(decoded, "is_animated", False):
                raise ApiError(
                    415,
                    "unsupported_image_type",
                    "Animated or multi-frame images are not supported.",
                )
            if decoded.mode == "CMYK":
                raise ApiError(
                    415,
                    "unsupported_image_type",
                    "CMYK images are not supported.",
                )
            if max(decoded.size) > settings.max_dimension:
                raise ApiError(
                    422,
                    "image_dimensions_exceeded",
                    "The image exceeds the maximum dimension.",
                )
            decoded.load()
            return decoded.convert("RGB")
    except ApiError:
        raise
    except (UnidentifiedImageError, OSError, ValueError):
        raise ApiError(415, "unsupported_image_type", "The image could not be decoded.")
