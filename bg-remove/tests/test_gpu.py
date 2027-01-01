import sys
from unittest.mock import Mock

import pytest

from bg_remove_service.processor import RembgProcessor


@pytest.mark.parametrize("cuda", [True, False])
def test_gpu_requires_cuda(monkeypatch, cuda):
    runtime, rembg = Mock(), Mock()
    monkeypatch.setitem(sys.modules, "onnxruntime", runtime)
    monkeypatch.setitem(sys.modules, "rembg", rembg)
    session = rembg.new_session.return_value.inner_session
    providers = ["CPUExecutionProvider"]
    if cuda:
        providers.insert(0, "CUDAExecutionProvider")
    session.get_providers.return_value = providers
    if cuda:
        RembgProcessor("model", "version", "gpu")
        session.disable_fallback.assert_called_once()
        rembg.new_session.return_value.predict.assert_called_once()
    else:
        with pytest.raises(RuntimeError, match="CUDA"):
            RembgProcessor("model", "version", "gpu")
    runtime.preload_dlls.assert_called_once_with(directory="")


def test_gpu_warmup_failure_prevents_readiness(monkeypatch):
    rembg = Mock()
    monkeypatch.setitem(sys.modules, "onnxruntime", Mock())
    monkeypatch.setitem(sys.modules, "rembg", rembg)
    session = rembg.new_session.return_value
    session.inner_session.get_providers.return_value = ["CUDAExecutionProvider"]
    session.predict.side_effect = RuntimeError("out of memory")
    with pytest.raises(RuntimeError, match="out of memory"):
        RembgProcessor("model", "version", "gpu")


def test_invalid_backend_rejected(monkeypatch):
    from bg_remove_service.config import Settings

    monkeypatch.setenv("BG_REMOVAL_API_KEY", "test")
    monkeypatch.setenv("BG_REMOVAL_BACKEND", "gup")
    with pytest.raises(ValueError, match="BG_REMOVAL_BACKEND"):
        Settings.from_env()
