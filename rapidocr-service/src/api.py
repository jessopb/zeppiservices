"""HTTP layer: authentication, limits, and the two OCR endpoints."""

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from enum import Enum
from hmac import compare_digest
import logging
import time
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, Query, Request, Security, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send
import uvicorn

from config import Settings
from documents import DocumentError, is_pdf, load_image, read_pdf

logger = logging.getLogger("uvicorn.error")
PUBLIC_PATHS = {"/health", "/openapi.json", "/docs"}


class Rotation(str, Enum):
    none = "0"
    right = "90"
    half = "180"
    left = "270"


class Line(BaseModel):
    text: str
    score: float
    box: list[list[float]]


class OcrResponse(BaseModel):
    text: str
    lines: list[Line]
    width: int
    height: int
    durationMs: float


class ProcessedPage(BaseModel):
    page_content: str
    metadata: dict[str, Any]


class Health(BaseModel):
    status: str
    modelLoaded: bool
    model: str
    provider: str


def error_response(
    request_id: str, status: int, code: str, message: str, headers: dict | None = None
) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "requestId": request_id}},
        status_code=status,
        headers=headers,
    )


class Gate:
    """Checks the key and upload size before any of the body is parsed."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.authorization = f"Bearer {settings.api_key}".encode()
        self.max_bytes = settings.max_upload_mb * 1024 * 1024
        self.too_large = f"The upload exceeds {settings.max_upload_mb} MB."

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = dict(scope["headers"])
        request_id = headers.get(b"x-request-id", b"").decode("latin-1") or str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message["headers"],
                    (b"x-request-id", request_id.encode("latin-1")),
                ]
            await send(message)

        if scope["path"] not in PUBLIC_PATHS and not compare_digest(
            headers.get(b"authorization", b""), self.authorization
        ):
            response = error_response(request_id, 401, "invalid_token", "Authentication failed.")
            return await response(scope, receive, send_with_id)

        length = headers.get(b"content-length", b"")
        if length.isdigit() and int(length) > self.max_bytes:
            response = error_response(request_id, 413, "upload_too_large", self.too_large)
            return await response(scope, receive, send_with_id)

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                raise HTTPException(413, self.too_large)
            return message

        await self.app(scope, limited_receive, send_with_id)


def create_app(settings: Settings | None = None, engine=None) -> FastAPI:
    config = settings or Settings.from_env()
    slots = asyncio.Semaphore(config.concurrency)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # A failure here stops the process, so a bad GPU setup cannot go unnoticed.
        app.state.engine = engine or load_engine(config)
        logger.info("Ready: %s on %s", app.state.engine.model, app.state.engine.provider)
        yield

    app = FastAPI(
        title="RapidOCR service",
        version="1.0.0",
        description="Text recognition for images and scanned PDFs.",
        lifespan=lifespan,
        redoc_url=None,
    )
    app.add_middleware(Gate, settings=config)
    # The Gate enforces the key; this only describes it in the OpenAPI schema.
    secured = {"dependencies": [Security(HTTPBearer(auto_error=False))]}

    async def run(work: Callable[[], Any]) -> Any:
        """Run blocking work in a thread, holding one of the inference slots."""
        try:
            # With a zero timeout, wait_for would give up even when a slot is free.
            timeout = config.queue_timeout if slots.locked() else None
            await asyncio.wait_for(slots.acquire(), timeout)
        except TimeoutError:
            raise HTTPException(
                429, "The service is busy. Try again later.", {"Retry-After": "10"}
            ) from None
        try:
            return await asyncio.to_thread(work)
        finally:
            slots.release()

    @app.exception_handler(DocumentError)
    async def document_error(request: Request, exc: DocumentError) -> JSONResponse:
        return error_response(request.state.request_id, exc.status, exc.code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed", 413: "upload_too_large", 429: "busy"}
        return error_response(
            request.state.request_id,
            exc.status_code,
            code.get(exc.status_code, "invalid_request"),
            str(exc.detail),
            exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        return error_response(request.state.request_id, 400, "invalid_request", detail)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        return error_response(
            request.state.request_id, 500, "processing_failed", "Text recognition failed."
        )

    @app.get("/health")
    async def health() -> Health:
        """Answers only once the models are loaded and have passed a self-test."""
        loaded = app.state.engine
        return Health(
            status="ok", modelLoaded=True, model=loaded.model, provider=loaded.provider
        )

    @app.post("/v1/ocr", **secured)
    async def ocr(
        image: Annotated[UploadFile, File(description="JPEG, PNG or WebP")],
        rotation: Annotated[
            Rotation, Query(description="Degrees clockwise, applied after EXIF orientation")
        ] = Rotation.none,
    ) -> OcrResponse:
        """Read the text in one image."""
        data = await image.read()

        def work() -> OcrResponse:
            started = time.perf_counter()
            picture = load_image(data, config.max_image_dimension, int(rotation.value))
            lines = app.state.engine.read(picture)
            return OcrResponse(
                text="\n".join(line.text for line in lines),
                lines=[Line(text=x.text, score=x.score, box=x.box) for x in lines],
                width=picture.width,
                height=picture.height,
                durationMs=round((time.perf_counter() - started) * 1000, 1),
            )

        return await run(work)

    @app.put(
        "/process",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
        **secured,
    )
    async def process(request: Request) -> list[ProcessedPage]:
        """Open WebUI external document loader: the body is the raw file.

        Returns one entry per page that has text, in page order.
        """
        data = await request.body()
        if not data:
            raise HTTPException(400, "The request body is empty.")

        def read_text(picture) -> str:
            return "\n".join(line.text for line in app.state.engine.read(picture))

        def work() -> list[ProcessedPage]:
            if is_pdf(data):
                pages = read_pdf(
                    data,
                    read_text,
                    dpi=config.pdf_dpi,
                    max_pages=config.max_pdf_pages,
                    max_dimension=config.max_image_dimension,
                )
                return [
                    ProcessedPage(
                        page_content=page.text,
                        metadata={
                            "page": page.index,  # Zero-based, like Open WebUI's own loader.
                            "page_label": str(page.index + 1),
                            "total_pages": page.total,
                            "extraction": page.method,
                        },
                    )
                    for page in pages
                    if page.text
                ]
            try:
                text = read_text(load_image(data, config.max_image_dimension))
            except DocumentError as error:
                if error.code != "unsupported_type":
                    raise
                raise DocumentError(
                    415,
                    "unsupported_type",
                    "Unsupported file type. This service reads PDF, JPEG, PNG and WebP files.",
                ) from None
            return [ProcessedPage(page_content=text, metadata={"extraction": "ocr"})] if text else []

        result = await run(work)
        if not result:
            raise DocumentError(422, "no_text_found", "No text was found in the document.")
        return result

    return app


def load_engine(config: Settings):
    from engine import OcrEngine

    return OcrEngine(config.provider, config.gpu_device, config.model)


if __name__ == "__main__":
    # One process only: each extra worker would load its own copy of the models.
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host="0.0.0.0", port=8001, log_level=settings.log_level)
