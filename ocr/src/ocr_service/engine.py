from dataclasses import dataclass
from importlib.metadata import version
from typing import Protocol

from PIL import Image


@dataclass(frozen=True)
class Line:
    text: str
    score: float
    box: list[list[float]]  # Four [x, y] corners in image pixels.


class Engine(Protocol):
    version: str

    def read(self, image: Image.Image) -> list[Line]: ...


class RapidOcrEngine:
    """RapidOCR with the default models bundled in its wheel."""

    def __init__(self) -> None:
        from rapidocr import RapidOCR

        # Warning level keeps recognised text and per-request noise out of logs.
        self._ocr = RapidOCR(params={"Global.log_level": "warning"})
        self.version = f"rapidocr-{version('rapidocr')}"

    def read(self, image: Image.Image) -> list[Line]:
        import numpy as np

        # RapidOCR expects arrays in OpenCV's BGR channel order.
        bgr = np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1])
        result = self._ocr(bgr)
        if result.txts is None or result.boxes is None or result.scores is None:
            return []
        return [
            Line(text, float(score), [[float(x), float(y)] for x, y in box])
            for text, score, box in zip(result.txts, result.scores, result.boxes)
        ]
