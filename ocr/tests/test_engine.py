"""Runs the real bundled models on rendered text."""

from PIL import Image, ImageDraw, ImageFont

from ocr_service.engine import RapidOcrEngine


def test_reads_rendered_label_and_blank_image():
    engine = RapidOcrEngine()
    image = Image.new("RGB", (640, 240), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=48)
    draw.text((40, 30), "SKU 483920", fill="black", font=font)
    draw.text((40, 140), "$12.99", fill="black", font=font)

    lines = engine.read(image)
    assert [line.text.replace(" ", "") for line in lines] == ["SKU483920", "$12.99"]
    assert all(line.score > 0.5 and len(line.box) == 4 for line in lines)

    assert engine.read(Image.new("RGB", (640, 240), "white")) == []
