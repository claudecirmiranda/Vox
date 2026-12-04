"""Transforma o streaming de texto do Claude em frases prontas para falar.

O TTS soa muito melhor com frases completas, e começar a falar a primeira
frase enquanto o resto ainda está sendo gerado é o que derruba a latência
percebida. Este módulo é puro (sem áudio), por isso é fácil de testar.
"""

from __future__ import annotations

import re

# Fim de frase: . ! ? … seguidos de espaço/quebra, ou quebra de linha dupla.
_FIM_FRASE = re.compile(r"(?<=[.!?…])\s+|\n{2,}")
# Abreviações comuns em pt-BR que não encerram frase.
_ABREVIACOES = {"sr.", "sra.", "dr.", "dra.", "prof.", "etc.", "ex.", "p.", "pág.", "nº.", "av.", "obs."}


def limpar_para_fala(texto: str) -> str:
    """Remove marcações que o sintetizador leria literalmente."""
    t = texto
    t = re.sub(r"```.*?(```|$)", " ", t, flags=re.S)      # blocos de código: ficam só na tela
    # código inline: palavras curtas ("config.toml") são faladas; comandos ficam só na tela
    t = re.sub(r"`([^`]*)`", lambda m: m.group(1) if len(m.group(1)) <= 30 and " " not in m.group(1) else " ", t)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)        # links/imagens markdown
    t = re.sub(r"https?://\S+", "", t)                      # URLs soltas
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)     # títulos
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)          # marcadores de lista
    t = re.sub(r"(\*\*|__|\*|_)(.+?)\1", r"\2", t)          # negrito/itálico
    t = re.sub(r"[|#*_~>]", " ", t)                         # restos de markdown
    t = re.sub(r"\s+", " ", t)
    return t.strip()


class FatiadorDeFrases:
    """Recebe pedaços de texto e devolve frases completas conforme ficam prontas."""

    def __init__(self, minimo_caracteres: int = 12) -> None:
        self._buffer = ""
        self._minimo = minimo_caracteres

    def alimentar(self, pedaco: str) -> list[str]:
        self._buffer += pedaco
        frases: list[str] = []
        inicio = 0
        for m in _FIM_FRASE.finditer(self._buffer):
            if self._buffer[:m.start()].count("```") % 2:
                continue  # dentro de um bloco de código: espera ele fechar
            candidata = self._buffer[inicio:m.start()].strip()
            ultima_palavra = candidata.rsplit(" ", 1)[-1].lower() if candidata else ""
            if len(candidata) < self._minimo or ultima_palavra in _ABREVIACOES:
                continue  # junta com a próxima
            frases.append(candidata)
            inicio = m.end()
        self._buffer = self._buffer[inicio:]
        return [f for f in (limpar_para_fala(x) for x in frases) if f]

    def finalizar(self) -> list[str]:
        resto = limpar_para_fala(self._buffer)
        self._buffer = ""
        return [resto] if resto else []
