"""The real models reading real images, on CPU."""

from fastapi.testclient import TestClient
import onnxruntime as ort
from PIL import Image
import pytest

from api import create_app
from config import Settings
import engine as engine_module
from engine import CPU, CUDA, OcrEngine, convolution_providers
from helpers import AUTH, DATA, KEY, make_pdf


@pytest.fixture(scope="module")
def engine():
    return OcrEngine("cpu")


@pytest.fixture(scope="module")
def client(engine):
    with TestClient(create_app(Settings(api_key=KEY), engine)) as client:
        yield client


def squash(text):
    return "".join(text.split())


def test_reads_printed_paragraph(client):
    response = client.post(
        "/v1/ocr", headers=AUTH, files={"image": (DATA / "en.jpg").read_bytes()}
    )
    body = response.json()
    assert "shottypeannotationsetthatcontains46Kshotsfrom7858movies" in squash(body["text"])
    for line in body["lines"]:
        assert line["score"] > 0.5
        assert all(-5 <= x <= body["width"] + 5 for x, _ in line["box"])


def test_reads_chinese_poster(engine):
    with Image.open(DATA / "ch_en_num.jpg") as image:
        text = squash("".join(line.text for line in engine.read(image)))
    assert "正品促销" in text and "5.8" in text


def test_explicit_rotation_fixes_sideways_image(client, tmp_path):
    sideways = tmp_path / "sideways.png"
    with Image.open(DATA / "en.jpg") as image:
        image.transpose(Image.Transpose.ROTATE_90).save(sideways)
    response = client.post(
        "/v1/ocr",
        headers=AUTH,
        params={"rotation": 90},
        files={"image": sideways.read_bytes()},
    )
    assert "7858movies" in squash(response.json()["text"])


def test_scanned_pdf_keeps_page_order(client):
    with Image.open(DATA / "en.jpg") as scan:
        pdf = make_pdf("This first page has plenty of embedded text to extract.", scan)
    pages = client.put("/process", headers=AUTH, content=pdf).json()
    assert [page["metadata"]["extraction"] for page in pages] == ["text", "ocr"]
    assert "7858movies" in squash(pages[1]["page_content"])


def test_blank_image_has_no_text(engine):
    assert engine.read(Image.new("RGB", (400, 200), "white")) == []


def test_profiler_reports_where_models_ran(engine):
    for name, session in engine._sessions().items():
        assert set(convolution_providers(session)) == {CPU}, name


def test_cuda_never_falls_back_to_cpu(monkeypatch):
    if CUDA not in ort.get_available_providers():
        with pytest.raises(RuntimeError, match="no CUDA support"):
            OcrEngine("cuda")
    # Even if the build claims CUDA, models that landed on CPU are refused.
    monkeypatch.setattr(engine_module.ort, "get_available_providers", lambda: [CUDA, CPU])
    with pytest.raises(RuntimeError, match="loaded on CPU"):
        OcrEngine("cuda")
