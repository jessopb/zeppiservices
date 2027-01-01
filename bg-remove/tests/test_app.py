from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from bg_remove_service.app import create_app
from bg_remove_service.config import Settings
from bg_remove_service.processor import NoForegroundDetected


class FakeProcessor:
    version = "fake-model+weights-1"

    def remove(self, image: Image.Image) -> bytes:
        output = BytesIO()
        image.convert("RGBA").save(output, "PNG")
        return output.getvalue()


def image_bytes(size: tuple[int, int] = (8, 8), format: str = "PNG") -> bytes:
    output = BytesIO()
    Image.new("RGB", size, "red").save(output, format)
    return output.getvalue()


def client(**overrides) -> TestClient:
    settings = Settings(api_key="secret", **overrides)
    return TestClient(create_app(settings, FakeProcessor()))


def test_health_reports_loaded_model() -> None:
    with client() as test_client:
        response = test_client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "modelLoaded": True}


def test_removes_background_and_echoes_request_id() -> None:
    with client() as test_client:
        response = test_client.post(
            "/v1/remove-background",
            headers={"Authorization": "Bearer secret", "X-Request-Id": "req-123"},
            files={"image": ("input.png", image_bytes(), "image/png")},
        )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-processing-version"] == "fake-model+weights-1"
    assert response.headers["x-request-id"] == "req-123"
    with Image.open(BytesIO(response.content)) as result:
        assert result.mode == "RGBA"


def test_rejects_bad_token_without_distinguishing_reason() -> None:
    with client() as test_client:
        response = test_client.post(
            "/v1/remove-background",
            files={"image": ("input.png", image_bytes(), "image/png")},
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_token"


def test_rejects_mismatched_media_type() -> None:
    with client() as test_client:
        response = test_client.post(
            "/v1/remove-background",
            headers={"Authorization": "Bearer secret"},
            files={"image": ("input.webp", image_bytes(), "image/webp")},
        )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_image_type"


def test_rejects_excessive_dimensions() -> None:
    with client(max_dimension=4) as test_client:
        response = test_client.post(
            "/v1/remove-background",
            headers={"Authorization": "Bearer secret"},
            files={"image": ("input.png", image_bytes(), "image/png")},
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "image_dimensions_exceeded"


def test_rejects_request_using_content_length() -> None:
    with client(max_body_bytes=10) as test_client:
        response = test_client.post(
            "/v1/remove-background",
            headers={"Authorization": "Bearer secret", "X-Request-Id": "large"},
            files={"image": ("input.png", image_bytes(), "image/png")},
        )
    assert response.status_code == 413
    assert response.json()["error"]["requestId"] == "large"


def test_rejects_invalid_options_json() -> None:
    with client() as test_client:
        response = test_client.post(
            "/v1/remove-background",
            headers={"Authorization": "Bearer secret"},
            files={"image": ("input.png", image_bytes(), "image/png")},
            data={"options": "[]"},
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


def test_reports_no_foreground() -> None:
    class EmptyProcessor(FakeProcessor):
        def remove(self, image: Image.Image) -> bytes:
            raise NoForegroundDetected

    app = create_app(Settings(api_key="secret"), EmptyProcessor())
    with TestClient(app) as test_client:
        response = test_client.post(
            "/v1/remove-background",
            headers={"Authorization": "Bearer secret"},
            files={"image": ("input.png", image_bytes(), "image/png")},
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_foreground_detected"


def test_model_retries_and_becomes_ready(monkeypatch):
    from threading import Event

    recovered = Event()
    attempts = []

    def load(model, version, backend):
        attempts.append(backend)
        if len(attempts) == 1:
            raise RuntimeError("temporary startup failure")
        recovered.set()
        return FakeProcessor()

    monkeypatch.setattr("bg_remove_service.app.RembgProcessor", load)
    app = create_app(Settings(api_key="secret", backend="gpu"))
    with TestClient(app) as service:
        assert service.get("/healthz").status_code == 503
        assert recovered.wait(timeout=10)
        for _ in range(20):
            if service.get("/healthz").status_code == 200:
                break
        else:
            raise AssertionError("model did not become ready")
    assert attempts == ["gpu", "gpu"]
