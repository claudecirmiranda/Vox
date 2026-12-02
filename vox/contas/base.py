"""Tipos comuns às contas (Google e Microsoft) e a camada HTTP.

Cada provedor converte a resposta da sua API nestes tipos, e o resto do Vox
trabalha só com eles. A camada HTTP é injetável para os testes rodarem com
respostas simuladas, sem rede.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# (método, url, token, params, corpo_json, cabeçalhos) -> resposta JSON (ou {} sem corpo)
Requisitar = Callable[..., Awaitable[dict[str, Any]]]


class ErroConta(Exception):
    """Falha ao falar com uma conta (sem autorização, token expirado, erro da API)."""


@dataclass
class Evento:
    conta: str            # "google" | "microsoft"
    id: str
    titulo: str
    inicio: datetime
    fim: datetime
    dia_inteiro: bool = False
    local: str = ""


@dataclass
class Email:
    conta: str
    id: str
    de: str
    assunto: str
    data: datetime | None
    trecho: str = ""
    nao_lido: bool = False


@dataclass
class EmailCompleto(Email):
    para: list[str] = field(default_factory=list)
    corpo: str = ""
    message_id: str = ""   # cabeçalho Message-ID (para responder no Gmail)
    thread_id: str = ""


async def requisitar_http(metodo: str, url: str, token: str, params: dict | None = None,
                          corpo: dict | None = None, cabecalhos: dict | None = None) -> dict[str, Any]:
    """Implementação real com aiohttp."""
    import aiohttp

    h = {"Authorization": f"Bearer {token}", **(cabecalhos or {})}
    if params:  # aceita listas (ex.: metadataHeaders=[From, Subject]) como parâmetros repetidos
        params = [(k, str(v)) for k, vals in params.items() for v in (vals if isinstance(vals, list) else [vals])]
    async with aiohttp.ClientSession() as s:
        async with s.request(metodo, url, params=params, json=corpo, headers=h,
                             timeout=aiohttp.ClientTimeout(total=30)) as r:
            texto = await r.text()
            if r.status >= 400:
                try:
                    detalhe = json.loads(texto).get("error", {})
                    detalhe = detalhe.get("message", detalhe) if isinstance(detalhe, dict) else detalhe
                except ValueError:
                    detalhe = texto[:200]
                raise ErroConta(f"{r.status}: {detalhe}")
            return json.loads(texto) if texto.strip() else {}


class ArmazemDeToken:
    """Guarda o token de uma conta em dados/contas/<nome>.json."""

    def __init__(self, pasta: Path, nome: str) -> None:
        self.arquivo = pasta / "contas" / f"{nome}.json"

    def ler(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def gravar(self, dados: dict[str, Any]) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")

    def apagar(self) -> None:
        self.arquivo.unlink(missing_ok=True)


def texto_de_html(html: str) -> str:
    """Converte HTML de e-mail em texto legível (sem dependências extras)."""
    import html as html_mod
    import re

    t = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", html)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html_mod.unescape(t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\n\s*\n\s*", "\n\n", t)
    return t.strip()
