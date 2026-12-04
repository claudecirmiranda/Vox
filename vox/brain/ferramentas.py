"""Ferramentas do cérebro expostas ao Claude (servidor MCP "vox").

Todas rodam sem confirmação: as de leitura não mudam nada, e cerebro_atualizar
só mexe em status, próximo passo e notas do próprio projeto (reversível, e a
atividade aparece na interface).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import STATUS, Cerebro, ordenar_chats
from .quadro import COLUNAS, Quadro, descrever
from ..registro import Ferramenta, registrar

def criar_ferramentas_quadro(quadro: Quadro) -> list[Any]:
    from datetime import date

    from claude_agent_sdk import tool

    def ok(t: str) -> dict[str, Any]:
        return _texto(t)

    @tool("quadro_listar",
          "Lista as tarefas do quadro (kanban) do usuário: projeto, coluna, prazo e nota. Sem filtros, mostra "
          "as abertas. Use 'ate' (AAAA-MM-DD) para o que vence até uma data.",
          {"type": "object", "properties": {
              "projeto": {"type": "string"}, "coluna": {"type": "string", "enum": COLUNAS},
              "ate": {"type": "string", "description": "AAAA-MM-DD"},
              "incluir_feitas": {"type": "boolean"}}, "required": []})
    async def quadro_listar(args: dict[str, Any]) -> dict[str, Any]:
        try:
            tarefas = quadro.listar(args.get("projeto", ""), args.get("coluna", ""), args.get("ate", ""),
                                    bool(args.get("incluir_feitas")))
        except ValueError as e:
            return _erro(e)
        if not tarefas:
            return ok("Nenhuma tarefa com esses filtros.")
        hoje = date.today()
        return ok(f"Hoje é {hoje:%d/%m/%Y}. {len(tarefas)} tarefa(s):\n" + "\n".join(f"- {descrever(t, hoje)}" for t in tarefas))

    @tool("quadro_adicionar",
          "Cria uma tarefa no quadro. Converta datas faladas (\"sexta\", \"dia 10\") para AAAA-MM-DD. "
          "Registre só planejamento; não copie conteúdo confidencial de clientes.",
          {"type": "object", "properties": {
              "titulo": {"type": "string"}, "projeto": {"type": "string", "description": "Nome do projeto do cérebro."},
              "prazo": {"type": "string", "description": "AAAA-MM-DD"},
              "coluna": {"type": "string", "enum": COLUNAS}, "nota": {"type": "string"}},
           "required": ["titulo"]})
    async def quadro_adicionar(args: dict[str, Any]) -> dict[str, Any]:
        try:
            t = quadro.adicionar(args["titulo"], args.get("projeto", ""), args.get("prazo", ""),
                                 args.get("coluna") or "A fazer", args.get("nota", ""))
        except ValueError as e:
            return _erro(e)
        return ok(f"Criada: {descrever(t)}")

    @tool("quadro_mover", "Move uma tarefa para outra coluna (A fazer, Fazendo, Aguardando, Feito).",
          {"type": "object", "properties": {
              "tarefa": {"type": "string", "description": "Id (T12) ou trecho do título."},
              "coluna": {"type": "string", "enum": COLUNAS}}, "required": ["tarefa", "coluna"]})
    async def quadro_mover(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return ok(f"Movida: {descrever(quadro.mover(args['tarefa'], args['coluna']))}")
        except ValueError as e:
            return _erro(e)

    @tool("quadro_editar", "Muda título, projeto, prazo (AAAA-MM-DD, ou vazio para tirar) ou nota de uma tarefa.",
          {"type": "object", "properties": {
              "tarefa": {"type": "string"}, "titulo": {"type": "string"}, "projeto": {"type": "string"},
              "prazo": {"type": "string"}, "nota": {"type": "string"}}, "required": ["tarefa"]})
    async def quadro_editar(args: dict[str, Any]) -> dict[str, Any]:
        try:
            t = quadro.editar(args["tarefa"], args.get("titulo"), args.get("projeto"), args.get("prazo"),
                              args.get("nota"))
        except ValueError as e:
            return _erro(e)
        return ok(f"Atualizada: {descrever(t)}")

    @tool("quadro_remover", "Apaga uma tarefa do quadro (para concluir, prefira mover para Feito).",
          {"type": "object", "properties": {"tarefa": {"type": "string"}}, "required": ["tarefa"]})
    async def quadro_remover(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return ok(f"Removida: {descrever(quadro.remover(args['tarefa']))}")
        except ValueError as e:
            return _erro(e)

    return [quadro_listar, quadro_adicionar, quadro_mover, quadro_editar, quadro_remover]


FERRAMENTAS_CEREBRO = ["mcp__vox__cerebro_listar", "mcp__vox__cerebro_projeto",
                       "mcp__vox__cerebro_buscar", "mcp__vox__cerebro_atualizar"]


def _texto(t: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": t}]}


def _erro(e: Exception | str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": f"Erro: {e}"}], "is_error": True}


def listar(cerebro: Cerebro, status: str = "", area: str = "") -> str:
    projetos = cerebro.filtrar(status, area)
    if not projetos:
        return "Nenhum projeto com esses filtros. Áreas disponíveis: " + ", ".join(cerebro.areas()) + "."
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
    principais = [f for f in arquivos if {"artefatos", "projeto-claude"} & set(f.parts)]
    if principais:
        partes += ["", "Artefatos e documentos do projeto (versões finais vindas do claude.ai):"]
        partes += [f"- {rel(f)}" for f in principais[:30]]
    outros = [f for f in arquivos if f not in principais]
    if outros:
        partes += ["", f"Mais {len(outros)} arquivo(s) em arquivos/ (anexos, gerados, código), por exemplo: "
                   + ", ".join(rel(f) for f in outros[-6:])]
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

    @tool("cerebro_criar",
          "Cria um projeto novo no cérebro. Escolha a área entre as existentes (cerebro_listar mostra as áreas "
          "em uso); se o usuário não disser, pergunte. Nunca edite projetos.json por comando.",
          {"type": "object", "properties": {
              "nome": {"type": "string"},
              "area": {"type": "string", "description": "Ex.: Trabalho · Cliente, Trabalho · Interno, soaone, Pessoal · Tecnologia."},
              "status": {"type": "string", "enum": STATUS[:4]},
              "proximo_passo": {"type": "string"},
              "contexto": {"type": "string", "description": "Objetivo e contexto em 1 a 3 frases."}},
           "required": ["nome", "area"]})
    async def cerebro_criar(args: dict[str, Any]) -> dict[str, Any]:
        try:
            p = cerebro.criar(args["nome"], args["area"], args.get("status") or "Em andamento",
                              args.get("proximo_passo", ""), args.get("contexto", ""))
        except ValueError as e:
            return _erro(e)
        return _texto(f"Projeto criado: {p.nome} ({p.area}, {p.status}). Pasta: cerebro/{p.pasta_relativa}")

    @tool("cerebro_mover_chat",
          "Liga uma conversa importada a um projeto (por exemplo, tirando de sem-projeto/). "
          "Informe um trecho do nome do arquivo do chat, como aparece em sem-projeto/README.md.",
          {"type": "object", "properties": {"chat": {"type": "string"}, "projeto": {"type": "string"}},
           "required": ["chat", "projeto"]})
    async def cerebro_mover_chat(args: dict[str, Any]) -> dict[str, Any]:
        try:
            destino, p = cerebro.mover_chat(args["chat"], args["projeto"])
        except ValueError as e:
            return _erro(e)
        return _texto(f"Chat {destino.stem} ligado ao projeto {p.nome}.")

    return [cerebro_listar, cerebro_projeto, cerebro_buscar, cerebro_atualizar, cerebro_criar, cerebro_mover_chat]


registrar(
    Ferramenta("mcp__vox__cerebro_listar", "leitura",
               lambda e: ("Consultando o cérebro", str(e.get("status") or e.get("area") or ""))),
    Ferramenta("mcp__vox__cerebro_projeto", "leitura", lambda e: ("Abrindo projeto", str(e.get("nome", "")))),
    Ferramenta("mcp__vox__cerebro_buscar", "leitura", lambda e: ("Buscando no cérebro", str(e.get("texto", "")))),
    Ferramenta("mcp__vox__cerebro_atualizar", "escrita", lambda e: ("Atualizando projeto", str(e.get("nome", ""))),
               padrao="sempre"),
    Ferramenta("mcp__vox__cerebro_criar", "escrita",
               lambda e: ("Criando projeto", f"{e.get('nome', '')} · {e.get('area', '')}"), padrao="sempre"),
    Ferramenta("mcp__vox__cerebro_mover_chat", "escrita",
               lambda e: ("Ligando chat ao projeto", f"{e.get('chat', '')} → {e.get('projeto', '')}"), padrao="sempre"),
)
registrar(
    Ferramenta("mcp__vox__quadro_listar", "leitura", lambda e: ("Consultando o quadro", str(
        e.get("projeto") or e.get("coluna") or (f"até {e['ate']}" if e.get("ate") else "")))),
    Ferramenta("mcp__vox__quadro_adicionar", "escrita", lambda e: ("Nova tarefa", str(e.get("titulo", ""))),
               padrao="sempre"),
    Ferramenta("mcp__vox__quadro_mover", "escrita",
               lambda e: ("Movendo tarefa", f"{e.get('tarefa', '')} → {e.get('coluna', '')}"), padrao="sempre"),
    Ferramenta("mcp__vox__quadro_editar", "escrita", lambda e: ("Editando tarefa", str(e.get("tarefa", ""))),
               padrao="sempre"),
    Ferramenta("mcp__vox__quadro_remover", "escrita", lambda e: ("Apagando tarefa", str(e.get("tarefa", ""))),
               cartao=lambda e: ("Apagar uma tarefa do quadro", str(e.get("tarefa", "")))),
)
