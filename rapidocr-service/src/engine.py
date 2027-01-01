"""RapidOCR adapter. Knows nothing about HTTP or document formats."""

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageDraw, ImageFont
from rapidocr import ModelType, RapidOCR

CPU = "CPUExecutionProvider"
CUDA = "CUDAExecutionProvider"


@dataclass(frozen=True)
class Line:
    text: str
    score: float
    box: list[list[float]]  # Four [x, y] corners in image pixels.


class OcrEngine:
    """Loads the models once and keeps them in memory."""

    def __init__(self, provider: str = "cuda", device: int = 0, model: str = "small") -> None:
        self.provider = CUDA if provider == "cuda" else CPU
        self.model = f"PP-OCRv6-{model}"
        params = {
            # RapidOCR logs to stderr; errors only, so nothing about documents.
            "Global.log_level": "error",
            "Det.model_type": ModelType(model),
            "Rec.model_type": ModelType(model),
        }
        if self.provider == CUDA:
            if CUDA not in ort.get_available_providers():
                raise RuntimeError("CUDA requested, but this ONNX Runtime build has no CUDA support")
            prefix = "EngineConfig.onnxruntime."
            params |= {
                f"{prefix}use_cuda": True,
                f"{prefix}cuda_ep_cfg.device_id": device,
                # Grow VRAM by what is needed, since the GPU is shared.
                f"{prefix}cuda_ep_cfg.arena_extend_strategy": "kSameAsRequested",
                # Image sizes vary, and an exhaustive search reruns for each new one.
                f"{prefix}cuda_ep_cfg.cudnn_conv_algo_search": "HEURISTIC",
            }
        self._ocr = RapidOCR(params=params)

        # Models load on first use, so read a sample now. This also proves the
        # whole pipeline works before the service accepts requests.
        sample = Image.new("RGB", (480, 120), "white")
        ImageDraw.Draw(sample).text(
            (30, 30), "READY 2468", fill="black", font=ImageFont.load_default(size=48)
        )
        if "2468" not in "".join(line.text for line in self.read(sample)):
            raise RuntimeError("OCR self-test failed: the sample text was not recognized")
        if self.provider == CUDA:
            self._require_cuda()

    def read(self, image: Image.Image) -> list[Line]:
        # RapidOCR takes arrays in OpenCV's BGR channel order.
        bgr = np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1])
        result = self._ocr(bgr)
        if getattr(result, "txts", None) is None or result.boxes is None:
            return []
        return [
            Line(text, round(float(score), 4), [[float(x), float(y)] for x, y in box])
            for text, score, box in zip(result.txts, result.scores, result.boxes)
        ]

    def _sessions(self) -> dict[str, ort.InferenceSession]:
        return {
            "detection": self._ocr.text_det.session.session,
            "orientation": self._ocr.text_cls.session.session,
            "recognition": self._ocr.text_rec.session.session,
        }

    def _require_cuda(self) -> None:
        """ONNX Runtime falls back to CPU quietly, so check what really ran."""
        for name, session in self._sessions().items():
            if session.get_providers()[0] != CUDA:
                raise RuntimeError(f"CUDA requested, but the {name} model loaded on CPU")
            session.disable_fallback()
            used = convolution_providers(session)
            if set(used) != {CUDA}:
                raise RuntimeError(f"CUDA requested, but the {name} model ran on {dict(used)}")


def convolution_providers(session: ort.InferenceSession) -> Counter:
    """Profile one inference and count which provider ran each convolution.

    Only convolutions are checked: ONNX Runtime deliberately places small
    shape calculations on the CPU even when everything is healthy.
    """
    with tempfile.TemporaryDirectory() as directory:
        options = ort.SessionOptions()
        options.enable_profiling = True
        options.profile_file_prefix = str(Path(directory) / "profile")
        options.log_severity_level = 3
        provider = session.get_providers()[0]
        current = session.get_provider_options()[provider]
        needed = {
            key: current[key] for key in ("device_id", "cudnn_conv_algo_search") if key in current
        }
        probe = ort.InferenceSession(
            session._model_path, options, providers=[(provider, needed)]
        )
        model_input = probe.get_inputs()[0]
        _, _, height, width = model_input.shape
        shape = (
            1,
            3,
            height if isinstance(height, int) else 96,
            width if isinstance(width, int) else 320,
        )
        probe.run(None, {model_input.name: np.zeros(shape, np.float32)})
        events = json.loads(Path(probe.end_profiling()).read_text())
    return Counter(
        event["args"]["provider"]
        for event in events
        if event.get("cat") == "Node"
        and event["args"].get("provider")
        and "Conv" in event["args"].get("op_name", "")
    )
