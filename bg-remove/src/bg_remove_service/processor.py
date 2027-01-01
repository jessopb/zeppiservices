from collections.abc import Callable
from io import BytesIO
from typing import Protocol

from PIL import Image


class NoForegroundDetected(Exception):
    """The model produced no non-transparent subject pixels."""


class Processor(Protocol):
    @property
    def version(self) -> str: ...

    def remove(self, image: Image.Image) -> bytes: ...


class RembgProcessor:
    def __init__(self, model_name: str, version: str, backend: str) -> None:
        from rembg import new_session, remove

        if backend == "gpu":
            import onnxruntime as ort

            ort.preload_dlls(directory="")
            self._session = new_session(
                model_name, providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
            )
            if "CUDAExecutionProvider" not in self._session.inner_session.get_providers():
                raise RuntimeError("GPU image requires an active CUDA execution provider")
            self._session.inner_session.disable_fallback()
            # Exercise inference before advertising readiness. An empty mask is fine.
            self._session.predict(Image.new("RGB", (64, 64), "gray"))
        else:
            self._session = new_session(model_name, providers=["CPUExecutionProvider"])
        self._remove: Callable[..., bytes] = remove
        self._version = version

    @property
    def version(self) -> str:
        return self._version

    def remove(self, image: Image.Image) -> bytes:
        source = BytesIO()
        image.save(source, format="PNG")
        result = self._remove(source.getvalue(), session=self._session)

        # Normalize the model output to the wire contract.
        with Image.open(BytesIO(result)) as output:
            output.seek(0)
            rgba = output.convert("RGBA")
            if rgba.getchannel("A").getbbox() is None:
                raise NoForegroundDetected
            encoded = BytesIO()
            rgba.save(encoded, format="PNG")
            return encoded.getvalue()
