"""Quem atende cada pedido: código (regras), modelo local ou Claude.

Primeiro, regras por palavras-chave, que não custam nada nem erram nos casos
óbvios ("anota no quadro", "notícias de hoje", "leia o anexo"). Só o que as
regras não decidem vai para o classificador do modelo local. Usado pela
bancada agora e pela conversa na próxima versão.
"""

from __future__ import annotations

import re
import unicodedata


def _norm(t: str) -> str:
    return unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()


# a ordem importa: o que exige o Claude é testado antes do que pode ficar no local
REGRAS_CLAUDE = [
    r"\banex", r"\barquivo", r"\bdocumento", r"\bplanilha", r"\bapresenta[cç]", r"\bword\b", r"\bpdf\b",
    r"\bcodigo\b", r"\breposit", r"\bscript\b", r"\bpesquis", r"\bna web\b", r"\binternet\b",
    r"\bretom", r"\bescopo\b", r"\bproposta\b", r"\bracional\b", r"\bcompar", r"\banalis", r"\bstrata\b",
]
REGRAS_LOCAL = [
    r"\bque horas\b", r"\bque dia (e|eh) hoje\b", r"\bdata de hoje\b",
    r"\b(anota|anote|adiciona|adicione|cria|crie|marca|marque|move|mova)\b.*\b(tarefa|quadro|lembrete)\b",
    r"\b(quadro|tarefas?)\b.*\b(vence|vencem|semana|hoje|pendente)", r"\bo que (vence|tenho)\b",
    r"\bnoticia", r"\bmanchete",
    r"^(oi|ola|bom dia|boa tarde|boa noite|obrigad[oa]|valeu)\b[\s,!.?]*(vox)?[\s,!.?]*$",
]


def por_regra(pedido: str) -> str | None:
    """'local', 'claude' ou None (as regras não decidem)."""
    t = _norm(pedido)
    if any(re.search(r, t) for r in REGRAS_CLAUDE):
        return "claude"
    if any(re.search(r, t) for r in REGRAS_LOCAL):
        return "local"
    return None
