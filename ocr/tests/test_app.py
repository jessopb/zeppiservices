from io import BytesIO
import threading
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from ocr_service.app import create_app
from ocr_service.config import Settings
from ocr_service.engine import Line

AUTH = {"Authorization": "Bearer secret"}


class FakeEngine:
    version = "fake-1"

    def read(self, image: Image.Image) -> list[Line]:
        box = [[0.0, 0.0], [4.0, 0.0], [4.0, 2.0], [0.0, 2.0]]
        return [Line("SKU", 0.9, box), Line("123456", 0.8, box)]


def image_file(format="PNG", size=(8, 4), media_type=None, **save):
    output = BytesIO()
    Image.new("RGB", size, "red").save(output, format, **save)
    return {"image": ("input", output.getvalue(), media_type or f"image/{format.lower()}")}


def wait_ready(client):
    deadline = time.monotonic() + 30
    while client.get("/healthz").status_code != 200:
        assert time.monotonic() < deadline, "engine never loaded"
        time.sleep(0.01)


@pytest.fixture
def make_client():
    clients = []

    def make(engine=FakeEngine, **overrides):
        client = TestClient(
            create_app(Settings(api_key="secret", **overrides), engine),
            raise_server_exceptions=False,
        )
        client.__enter__()
        clients.append(client)
        wait_ready(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize("format", ["PNG", "JPEG", "WEBP"])
def test_reads_text(make_client, format):
    response = make_client().post(
        "/v1/ocr", headers={**AUTH, "X-Request-Id": "req-1"}, files=image_file(format)
    )
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-1"
    assert response.headers["x-processing-version"] == "fake-1"
    body = response.json()
    assert body["text"] == "SKU\n123456"
    assert (body["width"], body["height"]) == (8, 4)
    assert body["lines"][0]["box"][2] == [4.0, 2.0]


def test_applies_exif_orientation(make_client):
    exif = Image.Exif()
    exif[0x0112] = 6
    response = make_client().post(
        "/v1/ocr", headers=AUTH, files=image_file("JPEG", exif=exif)
    )
    assert (response.json()["width"], response.json()["height"]) == (4, 8)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_rejects_bad_token(make_client, headers):
    response = make_client().post("/v1/ocr", headers=headers, files=image_file())
    assert_error(response, 401, "invalid_token")


def test_rejects_missing_image(make_client):
    assert_error(make_client().post("/v1/ocr", headers=AUTH), 400, "invalid_request")


def test_rejects_mismatched_type(make_client):
    files = image_file("PNG", media_type="image/webp")
    response = make_client().post("/v1/ocr", headers=AUTH, files=files)
    assert_error(response, 415, "unsupported_image_type")


def test_rejects_large_dimensions(make_client):
    client = make_client(max_dimension=4)
    response = client.post("/v1/ocr", headers=AUTH, files=image_file())
    assert_error(response, 422, "image_dimensions_exceeded")


def test_rejects_large_body_by_content_length(make_client):
    client = make_client(max_body_bytes=10)
    response = client.post("/v1/ocr", headers=AUTH, files=image_file())
    assert_error(response, 413, "image_too_large")


def test_rejects_large_body_without_content_length(make_client):
    client = make_client(max_body_bytes=10)
    headers = {**AUTH, "Content-Type": "multipart/form-data; boundary=x"}
    response = client.post("/v1/ocr", headers=headers, content=iter([b"--x\r\n" * 9]))
    assert_error(response, 413, "image_too_large")


def test_unavailable_while_loading():
    release = threading.Event()

    def slow_engine():
        release.wait(30)
        return FakeEngine()

    with TestClient(create_app(Settings(api_key="secret"), slow_engine)) as client:
        try:
            assert client.get("/healthz").status_code == 503
            response = client.post("/v1/ocr", headers=AUTH, files=image_file())
            assert_error(response, 503, "model_unavailable")
        finally:
            release.set()


def test_busy_then_recovers(make_client):
    started, release = threading.Event(), threading.Event()

    class SlowEngine(FakeEngine):
        def read(self, image):
            started.set()
            release.wait(30)
            return []

    client = make_client(SlowEngine)
    first = threading.Thread(
        target=client.post, args=("/v1/ocr",), kwargs={"headers": AUTH, "files": image_file()}
    )
    first.start()
    try:
        assert started.wait(10)
        response = client.post("/v1/ocr", headers=AUTH, files=image_file())
        assert_error(response, 429, "too_busy")
        assert response.headers["retry-after"] == "5"
    finally:
        release.set()
        first.join()
    assert client.post("/v1/ocr", headers=AUTH, files=image_file()).status_code == 200


def test_engine_failure(make_client):
    class BrokenEngine(FakeEngine):
        def read(self, image):
            raise RuntimeError("boom")

    response = make_client(BrokenEngine).post("/v1/ocr", headers=AUTH, files=image_file())
    assert_error(response, 500, "processing_failed")
