"""Entregas: os arquivos que o Vox produz para você (o equivalente aos artefatos do Claude).

O Claude escreve o arquivo no workspace (Write, ou Bash com python-docx,
python-pptx, openpyxl...) e chama a ferramenta `entregar`. O Vox registra a
entrega em dados/entregas.json e a interface mostra o arquivo no painel
"Entregas", com pré-visualização de Markdown, HTML, imagens e texto, e um botão
para abrir no programa padrão do Windows.

Só entram arquivos dentro do workspace: o servidor da interface nunca serve
nada fora dele.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from .registro import Ferramenta, registrar

FERRAMENTAS_ENTREGA = ["mcp__vox__entregar"]
PREVIA = {".md": "markdown", ".markdown": "markdown", ".html": "html", ".htm": "html", ".svg": "imagem",
          ".png": "imagem", ".jpg": "imagem", ".jpeg": "imagem", ".gif": "imagem", ".webp": "imagem",
          ".txt": "texto", ".py": "texto", ".json": "texto", ".csv": "texto", ".toml": "texto",
          ".yaml": "texto", ".yml": "texto", ".js": "texto", ".ts": "texto", ".sql": "texto",
          ".tf": "texto", ".sh": "texto", ".ps1": "texto", ".css": "texto", ".mmd": "texto", ".pdf": "pdf"}


class Entregas:
    def __init__(self, workspace: Path, pasta_dados: Path) -> None:
        self.workspace = Path(workspace).resolve()
        self.arquivo = Path(pasta_dados) / "entregas.json"
        self.ao_entregar: Callable[[dict[str, Any]], None] | None = None

    def listar(self, limite: int = 50) -> list[dict[str, Any]]:
        if not self.arquivo.exists():
            return []
        try:
            itens = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        vivos = [i for i in itens if (self.workspace / i["caminho"]).exists()]
        return list(reversed(vivos))[:limite]

    def resolver(self, relativo: str) -> Path:
        """Caminho absoluto de um arquivo do workspace; recusa qualquer coisa fora dele."""
        alvo = (self.workspace / relativo).resolve()
        if alvo != self.workspace and self.workspace not in alvo.parents:
            raise ValueError("Fora do workspace.")
        if not alvo.is_file():
            raise FileNotFoundError(relativo)
        return alvo

    def registrar(self, caminho: str, titulo: str = "", descricao: str = "", sessao: str | None = None) -> dict[str, Any]:
        bruto = Path(caminho)
        alvo = (bruto if bruto.is_absolute() else self.workspace / bruto).resolve()
        if self.workspace not in alvo.parents:
            raise ValueError(f"O arquivo precisa estar dentro do workspace: {caminho}")
        if not alvo.is_file():
            raise FileNotFoundError(f"Arquivo não encontrado: {caminho}")
        rel = str(alvo.relative_to(self.workspace)).replace("\\", "/")
        item = {"caminho": rel, "titulo": titulo.strip() or alvo.name, "descricao": descricao.strip(),
                "tipo": PREVIA.get(alvo.suffix.lower(), "arquivo"), "tamanho": alvo.stat().st_size,
                "quando": datetime.now().isoformat(timespec="seconds"), "sessao": sessao}
        itens = []
        if self.arquivo.exists():
            try:
                itens = json.loads(self.arquivo.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                itens = []
        itens = [i for i in itens if i["caminho"] != rel] + [item]   # reentrega sobe para o topo
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo.write_text(json.dumps(itens[-500:], ensure_ascii=False, indent=1), encoding="utf-8")
        if self.ao_entregar:
            self.ao_entregar(item)
        return item

    def abrir_no_sistema(self, relativo: str) -> None:
        alvo = self.resolver(relativo)
        if sys.platform == "win32":
            os.startfile(alvo)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(alvo)])
        else:
            subprocess.Popen(["xdg-open", str(alvo)])

    def ferramentas(self, sessao: Callable[[], str | None] = lambda: None) -> list[Any]:
        from claude_agent_sdk import tool

        @tool("entregar",
              "Entrega ao usuário um arquivo que você criou no workspace (documento, página HTML, "
              "planilha, apresentação, código, imagem). Ele aparece no painel Entregas com "
              "pré-visualização. Chame uma vez por arquivo final, depois de gravá-lo.",
              {"type": "object", "properties": {
                  "caminho": {"type": "string", "description": "Caminho do arquivo, relativo ao workspace."},
                  "titulo": {"type": "string", "description": "Nome amigável da entrega."},
                  "descricao": {"type": "string", "description": "Uma linha sobre o que é."}},
               "required": ["caminho"]})
        async def entregar(args: dict[str, Any]) -> dict[str, Any]:
            try:
                item = self.registrar(args["caminho"], args.get("titulo", ""), args.get("descricao", ""), sessao())
            except (ValueError, FileNotFoundError) as e:
                return {"content": [{"type": "text", "text": f"Erro: {e}"}], "is_error": True}
            return {"content": [{"type": "text", "text": f"Entregue: {item['titulo']} ({item['caminho']})."}]}

        return [entregar]


registrar(Ferramenta("mcp__vox__entregar", "escrita",
                     lambda e: ("Entregando arquivo", str(e.get("titulo") or e.get("caminho", ""))), padrao="sempre"))
