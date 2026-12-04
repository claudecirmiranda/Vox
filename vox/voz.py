"""Síntese de voz local com Piper, tocando frase a frase numa thread própria.

As frases entram numa fila e são faladas em ordem, enquanto o Claude ainda
está gerando o restante da resposta.
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path

import numpy as np

from .config import TtsCfg

_FIM = object()
ENVELOPE_FPS = 30


def envelope(audio_int16: np.ndarray, taxa: int, fps: int = ENVELOPE_FPS) -> list[float]:
    """Volume da fala em janelas de 1/fps s, normalizado de 0 a 1.

    A interface usa esta curva para animar o avatar em sincronia com a voz,
    sem precisar transmitir o áudio.
    """
    janela = max(1, taxa // fps)
    n = len(audio_int16) // janela
    if n == 0:
        return []
    blocos = audio_int16[: n * janela].astype(np.float32).reshape(n, janela) / 32768.0
    rms = np.sqrt(np.mean(blocos**2, axis=1))
    pico = float(rms.max()) or 1.0
    return [round(float(v), 3) for v in (rms / pico)]


class Voz:
    def __init__(self, cfg: TtsCfg, caminho_voz: Path) -> None:
        from piper import PiperVoice, SynthesisConfig

        if not caminho_voz.exists():
            raise FileNotFoundError(
                f"Voz não encontrada em {caminho_voz}.\n"
                "Baixe com:  python -m piper.download_voices pt_BR-faber-medium --download-dir vozes"
            )
        self._voz = PiperVoice.load(str(caminho_voz))
        # length_scale > 1 fala mais devagar; invertemos para 'velocidade'.
        self._sintese = SynthesisConfig(length_scale=1.0 / max(cfg.velocidade, 0.1))
        self._fila: queue.Queue = queue.Queue()
        self._parar = threading.Event()
        self._ocioso = threading.Event()
        self._ocioso.set()
        # Chamado (na thread de áudio) quando uma frase começa a tocar: (envelope, fps).
        self.ao_falar = None
        threading.Thread(target=self._trabalhador, daemon=True).start()

    def sintetizar(self, texto: str) -> tuple[np.ndarray, int]:
        """Gera o áudio (int16) de um texto. Útil também para testes sem placa de som."""
        pedacos, taxa = [], 22050
        for chunk in self._voz.synthesize(texto, syn_config=self._sintese):
            taxa = chunk.sample_rate
            pedacos.append(chunk.audio_int16_array)
        audio = np.concatenate(pedacos) if pedacos else np.zeros(0, dtype=np.int16)
        return audio, taxa

    def falar(self, frase: str) -> None:
        self._ocioso.clear()
        self._fila.put(frase)

    def calar(self) -> None:
        """Interrompe a fala atual e descarta o que estava na fila (base do barge-in)."""
        import sounddevice as sd

        self._parar.set()
        while not self._fila.empty():
            try:
                self._fila.get_nowait()
            except queue.Empty:
                break
        sd.stop()
        # Recoloca o marcador de fim: libera quem estiver em aguardar() e zera o estado.
        self._fila.put(_FIM)

    def aguardar(self) -> None:
        """Espera terminar de falar tudo o que está na fila."""
        self._fila.put(_FIM)
        self._ocioso.wait()

    def _trabalhador(self) -> None:
        import sounddevice as sd

        while True:
            item = self._fila.get()
            if item is _FIM:
                self._parar.clear()
                self._ocioso.set()
                continue
            if self._parar.is_set():
                continue
            audio, taxa = self.sintetizar(item)
            if audio.size and not self._parar.is_set():
                if self.ao_falar:   # a interface sincroniza a legenda com esta frase
                    self.ao_falar(envelope(audio, taxa), ENVELOPE_FPS, item, audio.size / taxa)
                sd.play(audio, taxa)
                sd.wait()
