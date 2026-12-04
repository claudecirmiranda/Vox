"""Captura do microfone com detecção de voz (VAD) e transcrição local.

Fluxo: lê quadros de 30 ms do microfone → webrtcvad marca fala/silêncio →
quando há fala seguida de `silencio_fim_ms` de silêncio, devolve o áudio da
fala inteira → faster-whisper transcreve localmente.
"""

from __future__ import annotations

import collections
import queue
import threading

import numpy as np

from .config import MicCfg, SttCfg

QUADRO_MS = 30


def _dispositivo_whisper(preferencia: str) -> tuple[str, str]:
    """Escolhe dispositivo e precisão: CUDA em float16 se houver GPU NVIDIA, senão CPU int8."""
    if preferencia == "cpu":
        return "cpu", "int8"
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    if preferencia == "cuda":
        print("[vox] CUDA pedida mas não encontrada; usando CPU.")
    return "cpu", "int8"


def diagnosticar_audio(audio_int16: np.ndarray) -> str | None:
    """Devolve um aviso se o áudio capturado parece inutilizável, ou None se está ok.

    - saturado: muitas amostras no limite (ganho alto demais ou entrada travada);
    - baixo demais: volume quase nulo (microfone errado, mudo ou longe).
    """
    if audio_int16.size == 0:
        return "nenhum áudio capturado"
    absoluto = np.abs(audio_int16.astype(np.int32))
    saturadas = float(np.mean(absoluto >= 32000))
    rms = float(np.sqrt(np.mean(absoluto.astype(np.float64) ** 2)))
    if saturadas > 0.01:
        return (f"áudio saturado ({saturadas:.0%} das amostras no limite). "
                "Baixe o ganho do microfone ou verifique a entrada.")
    if rms < 100:
        return "áudio muito baixo. Verifique se o microfone certo está selecionado e ativo."
    return None


class Transcritor:
    def __init__(self, cfg: SttCfg) -> None:
        self.cfg = cfg
        self.idioma = cfg.idioma
        dispositivo, precisao = _dispositivo_whisper(cfg.dispositivo)
        self.modelo = self._carregar(dispositivo, precisao)
        if dispositivo == "cuda":
            self._validar_gpu()

    def _carregar(self, dispositivo: str, precisao: str):
        from faster_whisper import WhisperModel

        print(f"[vox] Whisper '{self.cfg.modelo}' em {dispositivo}/{precisao} (1ª vez baixa o modelo)…")
        self.dispositivo = dispositivo
        return WhisperModel(self.cfg.modelo, device=dispositivo, compute_type=precisao)

    def _validar_gpu(self) -> None:
        """A GPU pode ser detectada e ainda assim faltar uma biblioteca da CUDA
        (ex.: cublas64_12.dll no Windows). O erro só aparece na primeira
        transcrição, então testamos com 1 s de silêncio e voltamos para a CPU."""
        try:
            self._transcrever_float(np.zeros(16000, dtype=np.float32))
        except Exception as erro:  # RuntimeError/OSError da CUDA
            print(f"[vox] GPU indisponível ({str(erro).splitlines()[0]}). Usando CPU.")
            self.modelo = self._carregar("cpu", "int8")

    def _transcrever_float(self, audio: np.ndarray, dica: str | None = None, so_fala: bool = False) -> str:
        segmentos, _ = self.modelo.transcribe(
            audio, language=self.idioma, beam_size=1, vad_filter=False, initial_prompt=dica
        )
        partes = []
        for s in segmentos:
            # Com uma dica, o Whisper às vezes "ouve" a dica em ruído. so_fala descarta trechos
            # que o próprio modelo acha que não são fala, ou de que tem pouca certeza.
            if so_fala and (getattr(s, "no_speech_prob", 0) > 0.6 or getattr(s, "avg_logprob", 0) < -1.0):
                continue
            partes.append(s.text.strip())
        return " ".join(partes).strip()

    def transcrever(self, audio_int16: np.ndarray, dica: str | None = None, so_fala: bool = False) -> str:
        """`dica` orienta o Whisper (ex.: o nome do assistente, para reconhecer "Vox")."""
        return self._transcrever_float(audio_int16.astype(np.float32) / 32768.0, dica, so_fala)


def escolher_dispositivo(preferencia: int | str) -> int | None:
    """Índice do PortAudio para o dispositivo pedido (índice ou trecho do nome); None = padrão."""
    if preferencia in ("", None):
        return None
    import sounddevice as sd

    dispositivos = sd.query_devices()
    if isinstance(preferencia, int) or str(preferencia).isdigit():
        i = int(preferencia)
        if 0 <= i < len(dispositivos) and dispositivos[i]["max_input_channels"] > 0:
            return i
        raise ValueError(f"O dispositivo {i} não é uma entrada de áudio. Rode: python -m vox.diagnostico_mic")
    alvo = str(preferencia).lower()
    for i, d in enumerate(dispositivos):
        if d["max_input_channels"] > 0 and alvo in d["name"].lower():
            return i
    raise ValueError(f"Nenhuma entrada com {preferencia!r} no nome. Rode: python -m vox.diagnostico_mic")


class Microfone:
    """Bloqueia até capturar uma fala completa e devolve o áudio (int16, mono, 16 kHz).

    Sem `dispositivo`, abre a entrada padrão direto em 16 kHz mono (como sempre).
    Com `dispositivo`, `canal` ou `ganho_db`, abre na taxa e nos canais nativos do
    dispositivo e converte cada quadro para 16 kHz mono: alguns drivers recusam 16 kHz
    ou entregam a voz só em um canal.
    """

    def __init__(self, cfg: MicCfg) -> None:
        import webrtcvad

        self.cfg = cfg
        self.vad = webrtcvad.Vad(cfg.vad_agressividade)
        self.amostras_quadro = cfg.taxa_amostragem * QUADRO_MS // 1000
        self.dispositivo = escolher_dispositivo(cfg.dispositivo)
        self.conversao = self.dispositivo is not None or cfg.canal > 0 or cfg.ganho_db != 0
        self.ganho = 10 ** (cfg.ganho_db / 20)

    def _abrir(self, sd, fila: "queue.Queue[bytes]"):
        if not self.conversao:
            return sd.RawInputStream(samplerate=self.cfg.taxa_amostragem, blocksize=self.amostras_quadro,
                                     channels=1, dtype="int16", callback=lambda d, *_: fila.put(bytes(d)))
        info = sd.query_devices(self.dispositivo, "input")
        taxa = int(info["default_samplerate"])
        canais = max(1, min(int(info["max_input_channels"]), max(self.cfg.canal, 1), 8))
        if self.cfg.canal == 0:
            canais = min(int(info["max_input_channels"]), 2)
        bloco = taxa * QUADRO_MS // 1000
        destino = np.linspace(0, bloco - 1, self.amostras_quadro)
        origem = np.arange(bloco)

        def _callback(indata, _frames, _time, _status):
            x = indata[:, self.cfg.canal - 1] if self.cfg.canal > 0 else indata.mean(axis=1)
            if len(x) != bloco:
                return
            y = np.interp(destino, origem, x) * self.ganho
            fila.put((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())

        return sd.InputStream(device=self.dispositivo, samplerate=taxa, blocksize=bloco, channels=canais,
                              dtype="float32", callback=_callback)

    def ouvir(self) -> np.ndarray:
        """Captura uma única fala (abre e fecha o microfone)."""
        parar = threading.Event()
        for audio in self.segmentos(parar):
            parar.set()
            return audio
        return np.zeros(0, dtype=np.int16)

    def segmentos(self, parar: threading.Event, ao_iniciar_fala=None, quadros_inicio: int = 8):
        """Mantém o microfone aberto e devolve cada fala completa (int16, 16 kHz) até `parar`.

        `ao_iniciar_fala()` é chamado quando a fala já dura `quadros_inicio` quadros
        seguidos (~240 ms): é o gancho do barge-in por voz.
        """
        import sounddevice as sd

        fila: queue.Queue[bytes] = queue.Queue()
        quadros_silencio_fim = self.cfg.silencio_fim_ms // QUADRO_MS
        max_quadros = self.cfg.duracao_max_s * 1000 // QUADRO_MS
        with self._abrir(sd, fila):
            while not parar.is_set():
                pre_roll: collections.deque[bytes] = collections.deque(maxlen=10)  # ~300 ms antes da fala
                fala: list[bytes] = []
                falando, silencio, seguidos, avisou = False, 0, 0, False
                while not parar.is_set():
                    try:
                        quadro = fila.get(timeout=0.3)
                    except queue.Empty:
                        continue
                    if len(quadro) < self.amostras_quadro * 2:
                        continue
                    eh_fala = self.vad.is_speech(quadro, self.cfg.taxa_amostragem)
                    if not falando:
                        pre_roll.append(quadro)
                        if eh_fala:
                            falando = True
                            fala.extend(pre_roll)
                            silencio, seguidos = 0, 1
                        continue
                    fala.append(quadro)
                    seguidos = seguidos + 1 if eh_fala else 0
                    if not avisou and seguidos >= quadros_inicio and ao_iniciar_fala:
                        avisou = True
                        ao_iniciar_fala()
                    silencio = 0 if eh_fala else silencio + 1
                    if silencio >= quadros_silencio_fim or len(fala) >= max_quadros:
                        break
                if fala and not parar.is_set():
                    yield np.frombuffer(b"".join(fala), dtype=np.int16)
