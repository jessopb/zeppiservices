"""HTTP and document behavior, using a stand-in for the OCR engine."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from api import create_app
from config import Settings
from engine import Line
from helpers import AUTH, KEY, image_bytes, make_pdf

LONG = "This sentence is embedded in the PDF and needs no OCR at all."


class FakeEngine:
    model, provider = "fake", "CPUExecutionProvider"

    def __init__(self, text="scanned"):
        self.text, self.seen = text, []

    def read(self, image):
        self.seen.append(image)
        box = [[0.0, 0.0], [4.0, 0.0], [4.0, 2.0], [0.0, 2.0]]
        return [Line(self.text, 0.9, box)] if self.text else []


@pytest.fixture
def serve():
    opened = []

    def start(engine=None, **settings):
        app = create_app(Settings(api_key=KEY, **settings), engine or FakeEngine())
        client = TestClient(app, raise_server_exceptions=False)
        opened.append(client)
        return client.__enter__()

    yield start
    for client in opened:
        client.__exit__(None, None, None)


def post(client, data=None, **kwargs):
    files = {"image": ("x", image_bytes() if data is None else data)}
    return client.post("/v1/ocr", headers=AUTH, files=files, **kwargs)


def put(client, data, **headers):
    return client.put("/process", headers={**AUTH, **headers}, content=data)


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


def test_health_is_public(serve):
    response = serve().get("/health")
    assert response.json() == {
        "status": "ok",
        "modelLoaded": True,
        "model": "fake",
        "provider": "CPUExecutionProvider",
    }


def test_openapi_describes_both_endpoints(serve):
    schema = serve().get("/openapi.json").json()
    assert "requestBody" in schema["paths"]["/process"]["put"]
    assert schema["paths"]["/v1/ocr"]["post"]["security"]


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_requires_key(serve, headers):
    client = serve()
    assert_error(client.post("/v1/ocr", headers=headers), 401, "invalid_token")
    assert_error(client.put("/process", headers=headers), 401, "invalid_token")


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_reads_image(serve, format):
    response = post(serve(), image_bytes(format=format))
    body = response.json()
    assert response.status_code == 200
    assert (body["text"], body["width"], body["height"]) == ("scanned", 8, 4)
    assert body["lines"][0]["score"] == 0.9 and len(body["lines"][0]["box"]) == 4
    assert body["durationMs"] >= 0


def test_exif_then_clockwise_rotation(serve):
    engine = FakeEngine()
    client = serve(engine)
    picture = Image.new("RGB", (64, 32), "white")
    picture.paste("black", (0, 0, 16, 16))  # Top-left corner.
    from io import BytesIO

    plain, tagged, exif = BytesIO(), BytesIO(), Image.Exif()
    exif[0x0112] = 6  # Display turned 90 degrees clockwise.
    picture.save(plain, "PNG")
    picture.save(tagged, "JPEG", exif=exif)

    post(client, plain.getvalue(), params={"rotation": 90})
    post(client, tagged.getvalue())
    for seen in engine.seen:
        assert seen.size == (32, 64)
        assert seen.getpixel((28, 4))[0] < 60  # Now top-right.
    assert post(client, params={"rotation": 45}).status_code == 400


def test_transparency_becomes_white(serve):
    from io import BytesIO

    engine, output = FakeEngine(), BytesIO()
    Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(output, "PNG")
    post(serve(engine), output.getvalue())
    assert engine.seen[0].getpixel((4, 4)) == (255, 255, 255)


def test_rejects_bad_images(serve):
    client = serve(max_image_dimension=100)
    assert_error(client.post("/v1/ocr", headers=AUTH), 400, "invalid_request")
    assert_error(post(client, b"not an image"), 415, "unsupported_type")
    assert_error(post(client, image_bytes(format="GIF")), 415, "unsupported_type")
    assert_error(post(client, image_bytes((64, 64))[:-30]), 422, "invalid_image")
    assert_error(post(client, image_bytes((101, 4))), 422, "image_too_large")


def test_rejects_large_uploads(serve):
    client, data = serve(max_upload_mb=1), b"x" * (1024 * 1024 + 1)
    assert_error(post(client, data), 413, "upload_too_large")
    assert_error(put(client, data), 413, "upload_too_large")
    # Without a Content-Length header.
    assert_error(put(client, iter([data])), 413, "upload_too_large")


def test_pdf_uses_ocr_only_for_scanned_pages(serve):
    engine = FakeEngine()
    pdf = make_pdf(LONG, Image.new("RGB", (600, 400), "red"), LONG)
    headers = {"Content-Type": "application/pdf", "X-Filename": "id_a%20b.pdf"}
    pages = put(serve(engine), pdf, **headers).json()
    assert [page["page_content"] for page in pages] == [LONG, "scanned", LONG]
    assert [page["metadata"]["extraction"] for page in pages] == ["text", "ocr", "text"]
    assert [page["metadata"]["page"] for page in pages] == [0, 1, 2]
    assert len(engine.seen) == 1
    assert engine.seen[0].size == (1700, 2200)  # US Letter at 200 DPI.


def test_pdf_render_respects_dimension_limit(serve):
    engine = FakeEngine()
    put(serve(engine, max_image_dimension=500), make_pdf(None))
    assert max(engine.seen[0].size) <= 501


def test_short_embedded_text_survives_empty_ocr(serve):
    pages = put(serve(FakeEngine("")), make_pdf("Chapter 1", None)).json()
    assert [page["page_content"] for page in pages] == ["Chapter 1"]


def test_process_accepts_images(serve):
    assert put(serve(), image_bytes()).json()[0]["page_content"] == "scanned"


def test_process_errors(serve):
    client = serve(FakeEngine(""), max_pdf_pages=2)
    assert_error(put(client, b""), 400, "invalid_request")
    assert_error(put(client, b"PK\x03\x04 a docx"), 415, "unsupported_type")
    assert_error(put(client, b"%PDF-1.4 garbage"), 422, "invalid_pdf")
    assert_error(put(client, make_pdf(None, None, None)), 422, "too_many_pages")
    assert_error(put(client, make_pdf(None)), 422, "no_text_found")


class SlowEngine(FakeEngine):
    def __init__(self):
        super().__init__()
        self.lock, self.active, self.peak = Lock(), 0, 0
        self.started, self.release = Event(), Event()

    def read(self, image):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        self.started.set()
        self.release.wait(10)
        with self.lock:
            self.active -= 1
        return super().read(image)


@pytest.mark.parametrize("limit", [1, 2])
def test_concurrent_requests_wait_their_turn(serve, limit):
    engine = SlowEngine()
    client = serve(engine, concurrency=limit)
    with ThreadPoolExecutor(6) as pool:
        futures = [pool.submit(post, client) for _ in range(6)]
        assert engine.started.wait(10)
        time.sleep(0.3)
        assert client.get("/health").status_code == 200  # Still responsive.
        engine.release.set()
        assert [future.result().status_code for future in futures] == [200] * 6
    assert engine.peak == limit


def test_busy_after_queue_timeout(serve):
    engine = SlowEngine()
    client = serve(engine, queue_timeout=0)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(post, client)
        assert engine.started.wait(10)
        response = post(client)
        engine.release.set()
        assert first.result().status_code == 200
    assert_error(response, 429, "busy")
    assert response.headers["retry-after"]


def test_engine_failure_reveals_nothing(serve):
    class Broken(FakeEngine):
        def read(self, image):
            raise RuntimeError("private details")

    client = serve(Broken())
    response = client.post(
        "/v1/ocr", headers={**AUTH, "X-Request-Id": "abc"}, files={"image": image_bytes()}
    )
    assert_error(response, 500, "processing_failed")
    assert "private" not in response.text
    assert response.json()["error"]["requestId"] == "abc"


@pytest.mark.parametrize(
    "name,value", [("API_KEY", ""), ("PROVIDER", "gpu"), ("MODEL", "huge"), ("CONCURRENCY", "0")]
)
def test_invalid_settings_rejected(monkeypatch, name, value):
    monkeypatch.setenv("OCR_API_KEY", "x")
    monkeypatch.setenv(f"OCR_{name}", value)
    with pytest.raises(ValueError, match=f"OCR_{name}"):
        Settings.from_env()
