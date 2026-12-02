"""Testa o diagnóstico de áudio e a volta automática da GPU para a CPU (sem Whisper real)."""

import sys
import types

import numpy as np

from vox import ouvido
from vox.config import SttCfg


def test_audio_saturado():
    audio = np.full(16000, 32767, dtype=np.int16)
    assert "saturado" in ouvido.diagnosticar_audio(audio)


def test_audio_baixo():
    audio = (np.random.default_rng(0).normal(0, 10, 16000)).astype(np.int16)
    assert "baixo" in ouvido.diagnosticar_audio(audio)


def test_audio_normal():
    t = np.arange(16000) / 16000
    audio = (8000 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)
    assert ouvido.diagnosticar_audio(audio) is None


def test_volta_para_cpu_quando_falta_biblioteca_cuda(monkeypatch):
    carregados = []

    class ModeloFalso:
        def __init__(self, nome, device, compute_type):
            carregados.append(device)
            self.device = device

        def transcribe(self, audio, **_):
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return iter([types.SimpleNamespace(text=" ok ")]), None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=ModeloFalso))
    monkeypatch.setattr(ouvido, "_dispositivo_whisper", lambda _pref: ("cuda", "float16"))

    t = ouvido.Transcritor(SttCfg(dispositivo="auto"))
    assert carregados == ["cuda", "cpu"]
    assert t.dispositivo == "cpu"
    assert t.transcrever(np.zeros(1600, dtype=np.int16)) == "ok"
