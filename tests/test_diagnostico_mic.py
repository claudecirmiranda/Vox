"""Diagnóstico do microfone e conversão de canal/taxa/ganho (sem hardware)."""

import queue
import types

import numpy as np

from vox.config import MicCfg
from vox.diagnostico_mic import fracao_de_fala, medir, reamostrar, veredito


def _tom(taxa, segundos=1.0, amp=0.3, freq=220):
    t = np.arange(int(taxa * segundos)) / taxa
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_reamostrar_e_medir():
    x = _tom(48000)
    y = reamostrar(x, 48000)
    assert abs(len(y) - 16000) <= 1
    m = medir(y)
    assert -14 < m["rms_db"] < -11 and m["saturado"] == 0     # seno de 0,3 ≈ -13,5 dBFS
    assert medir(np.ones(100, dtype=np.float32))["saturado"] == 1.0


def test_veredito():
    base = {"saturado": 0.0, "pico_db": -10, "rms_db": -25, "fala": 0.6}
    assert veredito(base) == "bom"
    assert veredito({**base, "pico_db": -60, "rms_db": -70, "fala": 0}).startswith("quase mudo")
    assert veredito({**base, "rms_db": -55, "fala": 0.05}).startswith("baixo demais")
    assert veredito({**base, "saturado": 0.2}).startswith("saturado")
    assert veredito({"erro": "x"}) == "não abre"
    assert fracao_de_fala(np.zeros(16000, dtype=np.float32)) == 0.0


def test_microfone_converte_canal_taxa_e_ganho(monkeypatch):
    import vox.ouvido as ouvido

    capturado = {}

    class Stream:
        def __init__(self, **kw):
            capturado.update(kw)

    sd = types.SimpleNamespace(
        query_devices=lambda dev=None, kind=None: (
            [{"name": "Matriz de microfones (Realtek)", "max_input_channels": 4, "default_samplerate": 48000}]
            if dev is None else {"name": "x", "max_input_channels": 4, "default_samplerate": 48000}),
        InputStream=Stream)
    monkeypatch.setitem(__import__("sys").modules, "sounddevice", sd)
    mic = ouvido.Microfone(MicCfg(dispositivo="matriz", canal=2, ganho_db=20))
    assert mic.dispositivo == 0 and mic.conversao
    fila = queue.Queue()
    mic._abrir(sd, fila)
    assert capturado["samplerate"] == 48000 and capturado["channels"] == 2 and capturado["blocksize"] == 1440
    bloco = np.zeros((1440, 2), dtype=np.float32)
    bloco[:, 1] = 0.01                                     # voz só no canal 2, bem baixa
    capturado["callback"](bloco, 1440, None, None)
    quadro = np.frombuffer(fila.get(), dtype=np.int16)
    assert len(quadro) == 480 and abs(int(quadro[0]) - 3276) <= 2   # 0,01 × 10 (20 dB) × 32767
