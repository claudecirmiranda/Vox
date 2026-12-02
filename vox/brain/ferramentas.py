"""Ferramentas do cérebro expostas ao Claude (servidor MCP "vox").

Todas rodam sem confirmação: as de leitura não mudam nada, e cerebro_atualizar
só mexe em status, próximo passo e notas do próprio projeto (reversível, e a
atividade aparece na interface).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import STATUS, Cerebro, ordenar_chats

FERRAMENTAS_CEREBRO = ["mcp__vox__cerebro_listar", "mcp__vox__cerebro_projeto",
                       "mcp__vox__cerebro_buscar", "mcp__vox__cerebro_atualizar"]


def _texto(t: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": t}]}


def _erro(e: Exception | str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": f"Erro: {e}"}], "is_error": True}


def listar(cerebro: Cerebro, status: str = "", area: str = "") -> str:
    projetos = cerebro.filtrar(status, area)
    if not projetos:
        return "Nenhum projeto com esses filtros."
    linhas = [f"{len(projetos)} projeto(s):"]
    for p in projetos:
        quando = p.ultima_atividade[8:10] + "/" + p.ultima_atividade[5:7] if p.ultima_atividade else "sem data"
        linhas.append(f"- {p.nome} [{p.status} · {p.area} · última atividade {quando}]"
                      + (f" Próximo passo: {p.proximo_passo}" if p.proximo_passo else ""))
    return "\n".join(linhas)


def abrir_projeto(cerebro: Cerebro, nome: str) -> str:
    p = cerebro.projeto(nome)
    if not p:
        opcoes = cerebro.candidatos(nome)
        raise ValueError(f"Projeto não encontrado: {nome!r}." +
                         (f" Opções: {', '.join(opcoes)}." if opcoes else " Use cerebro_listar."))
    pasta = cerebro.pasta / p.pasta_relativa
    readme = (pasta / "README.md").read_text(encoding="utf-8") if (pasta / "README.md").exists() else ""
    chats = [c for c, _ in ordenar_chats(pasta / "chats")]
    arquivos = sorted(f for f in (pasta / "arquivos").rglob("*") if f.is_file()) if (pasta / "arquivos").exists() else []
    rel = lambda f: str(Path(f).relative_to(cerebro.pasta.parent)).replace("\\", "/")
    partes = [f"Pasta do projeto (relativa ao workspace): {rel(pasta)}", "", readme[:6000]]
    if chats:
        partes += ["", f"Chat mais recente: {rel(chats[0])} — leia com Read para retomar o contexto."]
    if arquivos:
        partes += ["", f"{len(arquivos)} arquivo(s) em arquivos/, por exemplo: "
                   + ", ".join(rel(f) for f in arquivos[-8:])]
    partes += ["", "Novas entregas deste projeto vão para a pasta arquivos/ dele."]
    return "\n".join(partes)


def criar_ferramentas(cerebro: Cerebro) -> list[Any]:
    from claude_agent_sdk import tool

    @tool("cerebro_listar",
          "Lista os projetos do cérebro do usuário (trabalho e pessoais) com status, área, última "
          "atividade e próximo passo. Filtros opcionais por status e área.",
          {"type": "object", "properties": {
              "status": {"type": "string", "enum": STATUS[:4], "description": "Filtrar por status."},
              "area": {"type": "string", "description": "Trecho da área, ex.: trabalho, pessoal, fé, soaone."}},
           "required": []})
    async def cerebro_listar(args: dict[str, Any]) -> dict[str, Any]:
        return _texto(listar(cerebro, args.get("status", ""), args.get("area", "")))

    @tool("cerebro_projeto",
          "Abre um projeto do cérebro: situação atual, notas, caminho do chat mais recente e arquivos. "
          "Use antes de retomar um projeto.",
          {"type": "object", "properties": {"nome": {"type": "string", "description": "Nome ou trecho do nome."}},
           "required": ["nome"]})
    async def cerebro_projeto(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _texto(abrir_projeto(cerebro, args["nome"]))
        except ValueError as e:
            return _erro(e)

    @tool("cerebro_buscar",
          "Busca um assunto em todos os projetos e conversas do cérebro. Devolve arquivo, linha e trecho.",
          {"type": "object", "properties": {"texto": {"type": "string"}}, "required": ["texto"]})
    async def cerebro_buscar(args: dict[str, Any]) -> dict[str, Any]:
        achados = cerebro.buscar(args["texto"])
        if not achados:
            return _texto("Nada encontrado.")
        return _texto("\n".join(f"- cerebro/{a['arquivo']} (linha {a['linha']}): {a['trecho']}" for a in achados))

    @tool("cerebro_atualizar",
          "Atualiza um projeto do cérebro: status (Em andamento, Aguardando, Parado, Concluído), "
          "próximo passo e/ou uma nota datada. Use quando o usuário decidir algo ou ao fim de uma entrega.",
          {"type": "object", "properties": {
              "nome": {"type": "string"},
              "status": {"type": "string", "enum": STATUS[:4]},
              "proximo_passo": {"type": "string"},
              "nota": {"type": "string", "description": "Registro curto do que foi feito ou decidido."}},
           "required": ["nome"]})
    async def cerebro_atualizar(args: dict[str, Any]) -> dict[str, Any]:
        try:
            p = cerebro.atualizar(args["nome"], args.get("status", ""), args.get("proximo_passo", ""),
                                  args.get("nota", ""))
        except ValueError as e:
            return _erro(e)
        return _texto(f"Atualizado: {p.nome} — {p.status}. Próximo passo: {p.proximo_passo or '—'}.")

    return [cerebro_listar, cerebro_projeto, cerebro_buscar, cerebro_atualizar]
