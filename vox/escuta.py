"""Escuta contínua: wake word ("Vox") e barge-in.

Com `[ativacao] modo = "palavra"`, o microfone fica aberto numa thread. Cada fala
detectada pelo VAD passa por um Whisper pequeno, que só procura o nome do
assistente no começo da frase. A decisão do que fazer com a fala fica em
`decidir()`, pura e testável sem microfone:

- "Vox" sozinho                 -> esperar o comando (o Vox responde "Sim?")
- "Vox, que horas são?"         -> o resto da frase já é o comando
- fala sem "Vox"                -> ignorar, a não ser que um comando esteja sendo esperado
- "Vox..." enquanto ele fala    -> interromper e atender (barge-in por palavra)
- qualquer fala enquanto fala   -> interromper (barge-in por voz, só com fone)

Nada sai do computador para reconhecer o nome: só o comando vai ao Claude.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .config import AtivacaoCfg


def _normalizar(texto: str) -> list[str]:
    t = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", t)


def _formas(palavras: list[str]) -> set[str]:
    return {w for p in palavras for w in _normalizar(p)}


def tem_palavra(texto: str, palavras: list[str], janela: int = 3) -> bool:
    """O nome aparece entre as primeiras `janela` palavras? ("Ei, Vox, ..." vale)."""
    formas = _formas(palavras)
    return any(w in formas for w in _normalizar(texto)[:janela])


def remover_palavra(texto: str, palavras: list[str]) -> str:
    """Tira o nome e vocativos das pontas.

    "Ei Vox, que horas são?" -> "que horas são?"   ·   "Bom dia, Vox." -> "Bom dia"
    """
    nomes = _formas(palavras)
    formas = nomes | {"ei", "oi", "ola", "hey"}
    restante = texto.strip()
    while True:
        m = re.match(r"^\s*([\wÀ-ÿ]+)[\s,.!?:;—-]*", restante)
        if not m or (_normalizar(m.group(1)) or [""])[0] not in formas:
            break
        restante = restante[m.end():]
    while True:   # no fim, só o nome ("Bom dia, Vox"), nunca "oi"/"ei"
        m = re.search(r"[\s,.!?:;—-]*([\wÀ-ÿ]+)[\s,.!?:;—-]*$", restante)
        if not m or m.start() == 0 or (_normalizar(m.group(1)) or [""])[0] not in nomes:
            break
        restante = restante[:m.start()]
    return restante.strip()


@dataclass
class Decisao:
    acao: str               # "ignorar" | "esperar_comando" | "comando" | "interromper_e_esperar" | "interromper_e_comando"
    comando: str = ""


def decidir(texto_rapido: str, texto_completo: Callable[[], str], cfg: AtivacaoCfg,
            falando: bool, esperando_comando: bool) -> Decisao:
    """Decide o que fazer com uma fala. `texto_completo` só é chamado se precisar do comando."""
    chamou = tem_palavra(texto_rapido, cfg.palavras)
    if esperando_comando and not falando:
        texto = texto_completo()
        comando = remover_palavra(texto, cfg.palavras) if chamou else texto
        return Decisao("comando", comando) if len(comando) >= 2 else Decisao("esperar_comando")
    if not chamou:
        return Decisao("ignorar")
    texto = texto_completo()
    comando = remover_palavra(texto, cfg.palavras)
    tem_comando = len(_normalizar(comando)) >= 1 and len(comando) >= 3
    if falando:
        if cfg.interromper == "nao":
            return Decisao("ignorar")
        return Decisao("interromper_e_comando", comando) if tem_comando else Decisao("interromper_e_esperar")
    return Decisao("comando", comando) if tem_comando else Decisao("esperar_comando")


class Escuta:
    """Thread que lê o microfone e entrega cada fala a `ao_segmento(audio)`.

    `ao_iniciar_fala()` dispara cedo (~240 ms de fala) para o barge-in por voz.
    """

    def __init__(self, microfone, ao_segmento: Callable[[np.ndarray], None],
                 ao_iniciar_fala: Callable[[], None] | None = None) -> None:
        self.microfone = microfone
        self.ao_segmento = ao_segmento
        self.ao_iniciar_fala = ao_iniciar_fala
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self.erro: str | None = None

    @property
    def ativa(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def iniciar(self) -> None:
        if self.ativa:
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._rodar, name="vox-escuta", daemon=True)
        self._thread.start()

    def parar(self) -> None:
        self._parar.set()

    def _rodar(self) -> None:
        try:
            for audio in self.microfone.segmentos(self._parar, ao_iniciar_fala=self.ao_iniciar_fala):
                if audio.size >= 16000 * 0.25:      # menos de 250 ms é ruído
                    self.ao_segmento(audio)
        except Exception as erro:   # microfone desconectado, driver etc.
            self.erro = str(erro)
            print(f"[vox] A escuta contínua parou: {erro}")
