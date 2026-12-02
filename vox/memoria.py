"""Memória de longo prazo e continuidade entre sessões.

- `memoria.md`: fatos duráveis sobre o usuário, um por linha, em texto simples.
  O arquivo é lido a cada sessão e entra nas instruções do Claude. Você pode
  abrir e editar à mão quando quiser.
- `estado.json`: o id da última sessão do Claude Code, para retomar a conversa
  de onde parou.

O Claude grava na memória por duas ferramentas próprias (lembrar/esquecer),
que rodam dentro do processo do Vox. Assim ele não precisa de permissão de
escrita em arquivos para guardar uma preferência.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any
from .registro import Ferramenta, registrar

CABECALHO = "# Memória do Vox\n\nFatos que o usuário pediu para lembrar. Edite à vontade.\n\n"
LIMITE_CARACTERES = 8000  # mantém a memória enxuta no prompt


class Memoria:
    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.arquivo = pasta / "memoria.md"
        self.arquivo_estado = pasta / "estado.json"

    # ---------- fatos ----------
    def fatos(self) -> list[str]:
        if not self.arquivo.exists():
            return []
        return [linha[2:].strip() for linha in self.arquivo.read_text(encoding="utf-8").splitlines()
                if linha.startswith("- ")]

    def lembrar(self, fato: str) -> str:
        fato = " ".join(fato.split())
        if not fato:
            return "Nada para lembrar."
        existentes = self.fatos()
        if any(fato.lower() in f.lower() for f in existentes):
            return "Isso já está na memória."
        linhas = [f"- {f}" for f in existentes] + [f"- {fato} ({date.today():%d/%m/%Y})"]
        self._gravar(linhas)
        return "Guardado na memória."

    def esquecer(self, trecho: str) -> str:
        trecho = trecho.strip().lower()
        if not trecho:
            return "Diga o que devo esquecer."
        existentes = self.fatos()
        restantes = [f for f in existentes if trecho not in f.lower()]
        removidos = len(existentes) - len(restantes)
        if not removidos:
            return "Não encontrei isso na memória."
        self._gravar([f"- {f}" for f in restantes])
        return f"Removido da memória ({removidos} item{'s' if removidos > 1 else ''})."

    def para_prompt(self) -> str:
        fatos = self.fatos()
        if not fatos:
            return ""
        texto = "\n".join(f"- {f}" for f in fatos)[-LIMITE_CARACTERES:]
        return ("Memória de longo prazo (fatos que o usuário pediu para você lembrar; "
                "use quando forem relevantes, sem citar que estão na memória):\n" + texto)

    def _gravar(self, linhas: list[str]) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.arquivo.write_text(CABECALHO + "\n".join(linhas) + ("\n" if linhas else ""), encoding="utf-8")

    # ---------- sessão ----------
    def ultima_sessao(self) -> str | None:
        try:
            return json.loads(self.arquivo_estado.read_text(encoding="utf-8")).get("ultima_sessao")
        except (OSError, ValueError):
            return None

    def salvar_sessao(self, session_id: str | None) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.arquivo_estado.write_text(json.dumps({"ultima_sessao": session_id}), encoding="utf-8")

    # ---------- ferramentas para o Claude ----------
    def ferramentas(self) -> list[Any]:
        from claude_agent_sdk import tool

        @tool("lembrar", "Guarda um fato durável sobre o usuário na memória de longo prazo "
              "(preferências, pessoas, projetos). Use quando o usuário pedir para lembrar algo.",
              {"fato": str})
        async def lembrar(args: dict[str, Any]) -> dict[str, Any]:
            return {"content": [{"type": "text", "text": self.lembrar(args.get("fato", ""))}]}

        @tool("esquecer", "Remove da memória os fatos que contêm o trecho informado. "
              "Use quando o usuário pedir para esquecer algo.", {"trecho": str})
        async def esquecer(args: dict[str, Any]) -> dict[str, Any]:
            return {"content": [{"type": "text", "text": self.esquecer(args.get("trecho", ""))}]}

        return [lembrar, esquecer]


FERRAMENTAS_MEMORIA = ["mcp__vox__lembrar", "mcp__vox__esquecer"]


registrar(
    Ferramenta("mcp__vox__lembrar", "escrita", lambda e: ("Guardando na memória", str(e.get("fato", ""))),
               padrao="sempre"),
    Ferramenta("mcp__vox__esquecer", "escrita", lambda e: ("Removendo da memória", str(e.get("trecho", ""))),
               padrao="sempre"),
)
