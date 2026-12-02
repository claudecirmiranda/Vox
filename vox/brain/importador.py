"""Importa a exportação oficial do Claude (Configurações › Privacidade › Exportar dados).

O zip traz `conversations.json`: uma lista de conversas, cada uma com
`uuid`, `name`, `created_at`, `updated_at` e `chat_messages`. Cada mensagem tem
`sender` ("human" ou "assistant"), `created_at`, o texto (em `text` ou em blocos
de `content`) e, às vezes, `attachments` com o texto extraído de arquivos.

O que se aproveita além do texto:
- anexos com texto extraído -> arquivos/anexos/
- arquivos que o Claude criou com ferramentas (create_file, artifacts) -> arquivos/gerados/
- blocos de código das respostas (5 linhas ou mais) -> arquivos/codigo/

O formato muda com o tempo, então tudo aqui é tolerante a campos ausentes.
Reimportar é seguro: os chats são reescritos, e status, próximo passo e notas
ficam como estão.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from . import SEM_PROJETO, Cerebro, slug

EXTENSOES = {
    "python": "py", "py": "py", "javascript": "js", "js": "js", "typescript": "ts", "ts": "ts",
    "tsx": "tsx", "jsx": "jsx", "html": "html", "css": "css", "json": "json", "bash": "sh",
    "sh": "sh", "shell": "sh", "powershell": "ps1", "ps1": "ps1", "sql": "sql", "yaml": "yaml",
    "yml": "yaml", "toml": "toml", "markdown": "md", "md": "md", "csharp": "cs", "cs": "cs",
    "java": "java", "php": "php", "hcl": "tf", "terraform": "tf", "xml": "xml", "dockerfile": "Dockerfile",
    "mermaid": "mmd", "latex": "tex", "tex": "tex", "go": "go", "rust": "rs", "c": "c", "cpp": "cpp",
}
BLOCO = re.compile(r"```([\w+#.-]*)[^\n]*\n(.*?)```", re.S)


@dataclass
class Relatorio:
    conversas: int = 0
    mapeadas: int = 0
    sem_projeto: list[str] = field(default_factory=list)
    anexos: int = 0
    gerados: int = 0
    codigos: int = 0
    artefatos: int = 0
    artefatos_ligados: int = 0
    projetos_claude: int = 0

    def resumo(self) -> str:
        texto = (f"{self.conversas} conversas importadas ({self.mapeadas} ligadas a projetos, "
                 f"{len(self.sem_projeto)} em sem-projeto/); {self.anexos} anexos, "
                 f"{self.gerados} arquivos gerados e {self.codigos} trechos de código extraídos.")
        if self.artefatos:
            texto += (f" {self.artefatos} artefatos ({self.artefatos_ligados} ligados a projetos, "
                      "o resto em sem-projeto/arquivos/artefatos/).")
        if self.projetos_claude:
            texto += f" {self.projetos_claude} Projetos do claude.ai com instruções e documentos."
        return texto


def ler_exportacao(caminho: Path) -> list[dict[str, Any]]:
    """Lê as conversas de qualquer formato de exportação conhecido.

    Aceita:
    - o zip antigo, com conversations.json dentro;
    - o formato novo (manifesto + vários zips): o conversations-000.zip, ou a pasta
      onde você baixou todos os zips (são lidos os que tiverem conversas);
    - uma pasta extraída, ou o .json / .jsonl direto.
    Dentro de cada zip, vale qualquer arquivo de conversas em .json (lista ou objeto)
    ou .jsonl (uma conversa por linha), inclusive um arquivo por conversa.
    """
    caminho = Path(caminho)
    conversas: dict[str, dict[str, Any]] = {}

    def acrescentar(dados: Any) -> None:
        if isinstance(dados, dict):
            if "chat_messages" in dados or "messages" in dados:
                dados = [dados]
            else:
                dados = dados.get("conversations") or dados.get("chats") or dados.get("data") or []
        for c in dados if isinstance(dados, list) else []:
            if isinstance(c, dict):
                if "chat_messages" not in c and isinstance(c.get("messages"), list):
                    c = {**c, "chat_messages": c["messages"]}
                conversas[c.get("uuid") or f"sem-id-{len(conversas)}"] = c

    def ler_texto(nome: str, texto: str) -> None:
        if nome.endswith((".jsonl", ".ndjson")):
            for linha in texto.splitlines():
                if linha.strip():
                    acrescentar(json.loads(linha))
        else:
            acrescentar(json.loads(texto))

    def eh_de_conversas(nome: str, no_zip_de_conversas: bool) -> bool:
        base = PurePosixPath(nome).name.lower()
        if not base.endswith((".json", ".jsonl", ".ndjson")) or base.startswith("."):
            return False
        return no_zip_de_conversas or base.startswith("conversation")

    def ler_zip(arquivo: Path) -> None:
        de_conversas = arquivo.name.lower().startswith("conversation")
        with zipfile.ZipFile(arquivo) as z:
            for nome in z.namelist():
                if not nome.endswith("/") and eh_de_conversas(nome, de_conversas):
                    ler_texto(nome.lower(), z.read(nome).decode("utf-8"))

    if caminho.is_dir():
        for arquivo in sorted(caminho.rglob("*")):
            nome = arquivo.name.lower()
            if arquivo.suffix.lower() == ".zip" and (nome.startswith("conversation") or nome.startswith("data")):
                ler_zip(arquivo)
            elif arquivo.is_file() and eh_de_conversas(nome, "conversation" in str(arquivo.parent).lower()):
                ler_texto(nome, arquivo.read_text(encoding="utf-8"))
    elif caminho.suffix.lower() == ".zip":
        ler_zip(caminho)
    else:
        ler_texto(caminho.name.lower(), caminho.read_text(encoding="utf-8"))
    if not conversas:
        raise FileNotFoundError(
            "Não encontrei conversas. Use o conversations-000.zip (formato novo, com manifesto) "
            "ou o zip com conversations.json (formato antigo).")
    return list(conversas.values())


def importar(cerebro: Cerebro, exportacao: Path, fuso: str = "America/Sao_Paulo",
             autor: str = "Você") -> Relatorio:
    tz = ZoneInfo(fuso)
    rel = Relatorio()
    por_projeto: dict[str, list[str]] = {}
    conversas = ler_exportacao(exportacao)
    pasta_da_conversa: dict[str, Path] = {}
    for conv in conversas:
        mensagens = conv.get("chat_messages") or []
        if not mensagens:
            continue   # conversas vazias não entram
        uuid = conv.get("uuid", "")
        titulo = (conv.get("name") or "").strip() or "Sem título"
        projeto = cerebro.projeto(cerebro.chats[uuid]) if uuid in cerebro.chats else None
        if projeto:
            pasta = cerebro.pasta / projeto.pasta_relativa
            rel.mapeadas += 1
        else:
            pasta = cerebro.pasta / SEM_PROJETO
            rel.sem_projeto.append(titulo)
        if uuid:
            pasta_da_conversa[uuid] = pasta
        quando = _data(conv.get("created_at"), tz) or _data(conv.get("updated_at"), tz)
        # última atividade = mensagem mais recente (uma conversa aberta em 11/11 pode ter sido usada hoje)
        datas_msgs = [d for d in (_data(m.get("created_at") or m.get("updated_at"), tz) for m in mensagens) if d]
        ultima = max([*datas_msgs, *[d for d in (_data(conv.get("updated_at"), tz), quando) if d]], default=None)
        base = f"{quando:%Y-%m-%d}-{slug(titulo, 50)}" if quando else slug(titulo, 50)
        arquivos = pasta / "arquivos"
        texto = [f"# {titulo}", "",
                 f"- Chat original: https://claude.ai/chat/{uuid}" if uuid else "",
                 f"- Início: {_fmt(_data(conv.get('created_at'), tz))}",
                 f"- Última mensagem: {_fmt(ultima)}",
                 f"- Projeto: {projeto.nome if projeto else '(sem projeto)'}", ""]
        n_codigo = 0
        for msg in mensagens:
            quem = autor if msg.get("sender") == "human" else "Claude"
            texto.append(f"## {quem} · {_fmt(_data(msg.get('created_at'), tz))}")
            texto.append("")
            corpo = _texto_da_mensagem(msg)
            texto.append(corpo or "_(sem texto)_")
            for anexo in msg.get("attachments") or []:
                nome = anexo.get("file_name") or "anexo"
                conteudo = anexo.get("extracted_content")
                if conteudo:
                    destino = _gravar(arquivos / "anexos" / base, nome, conteudo, sufixo=".txt")
                    rel.anexos += 1
                    texto.append(f"\n> Anexo: [{nome}]({_rel(destino, pasta / 'chats')})")
                else:
                    texto.append(f"\n> Anexo: {nome} (conteúdo não incluído na exportação)")
            for f in msg.get("files") or []:
                if f.get("file_name"):
                    texto.append(f"\n> Arquivo enviado: {f['file_name']} (conteúdo não incluído na exportação)")
            for nome, conteudo in _gerados(msg):
                destino = _gravar(arquivos / "gerados" / base, nome, conteudo)
                rel.gerados += 1
                texto.append(f"\n> Arquivo gerado: [{destino.name}]({_rel(destino, pasta / 'chats')})")
            if msg.get("sender") != "human":
                for linguagem, codigo in BLOCO.findall(corpo):
                    if codigo.count("\n") < 5:
                        continue
                    n_codigo += 1
                    ext = EXTENSOES.get(linguagem.lower(), "txt")
                    nome = f"bloco-{n_codigo:02d}.{ext}" if ext != "Dockerfile" else f"Dockerfile-{n_codigo:02d}"
                    _gravar(arquivos / "codigo" / base, nome, codigo)
                    rel.codigos += 1
            texto.append("")
        destino_chat = pasta / "chats" / f"{base}.md"
        destino_chat.parent.mkdir(parents=True, exist_ok=True)
        destino_chat.write_text("\n".join(l for l in texto if l is not None), encoding="utf-8")
        rel.conversas += 1
        if projeto and ultima:
            por_projeto.setdefault(projeto.nome, []).append(f"{ultima:%Y-%m-%d}")
    # atualiza última atividade e contagem a partir do que foi importado
    for p in cerebro.projetos:
        datas = por_projeto.get(p.nome)
        if datas:
            p.ultima_atividade = max(datas)   # recalculada a cada importação
            p.chats = len(list((cerebro.pasta / p.pasta_relativa / "chats").glob("*.md")))
    # formato novo: artefatos (frames-*.zip) e Projetos do claude.ai (projects-*.zip) no mesmo download
    from .artefatos import importar_artefatos, importar_projetos_claude, zips_irmaos

    exportacao = Path(exportacao)
    if exportacao.suffix.lower() == ".zip" or exportacao.is_dir():
        r = importar_artefatos(cerebro, zips_irmaos(exportacao, "frames"), conversas, pasta_da_conversa)
        rel.artefatos, rel.artefatos_ligados = r["artefatos"], r["ligados"]
        rel.projetos_claude = importar_projetos_claude(cerebro, zips_irmaos(exportacao, "projects"),
                                                       conversas, pasta_da_conversa)
    _indice_sem_projeto(cerebro, rel)
    cerebro.salvar()
    return rel


# ---------- auxiliares ----------
def _texto_da_mensagem(msg: dict[str, Any]) -> str:
    """Prefere os blocos de `content` (mais completos); cai para `text`."""
    partes = []
    for bloco in msg.get("content") or []:
        if not isinstance(bloco, dict):
            continue
        tipo = bloco.get("type")
        if tipo == "text" and bloco.get("text"):
            partes.append(bloco["text"].strip())
        elif tipo == "tool_use":
            nome = bloco.get("name", "ferramenta")
            entrada = bloco.get("input") or {}
            resumo = entrada.get("description") or entrada.get("title") or entrada.get("command") or entrada.get("query") or ""
            partes.append(f"_[usou {nome}{': ' + str(resumo)[:160] if resumo else ''}]_")
    if partes:
        return "\n\n".join(partes)
    return (msg.get("text") or "").strip()


def _gerados(msg: dict[str, Any]):
    """Arquivos criados por ferramentas que vêm com o conteúdo na exportação."""
    for bloco in msg.get("content") or []:
        if not isinstance(bloco, dict) or bloco.get("type") != "tool_use":
            continue
        entrada = bloco.get("input") or {}
        if bloco.get("name") == "create_file" and entrada.get("file_text"):
            yield PurePosixPath(entrada.get("path") or "arquivo.txt").name, entrada["file_text"]
        elif bloco.get("name") == "artifacts" and entrada.get("content") and entrada.get("command") in (None, "create", "rewrite"):
            tipo = entrada.get("type", "")
            ext = {"text/html": "html", "text/markdown": "md", "image/svg+xml": "svg",
                   "application/vnd.ant.react": "jsx", "application/vnd.ant.mermaid": "mmd",
                   "application/vnd.ant.code": EXTENSOES.get((entrada.get("language") or "").lower(), "txt")}.get(tipo, "txt")
            yield f"{slug(entrada.get('title') or entrada.get('id') or 'artefato', 50)}.{ext}", entrada["content"]


def _gravar(pasta: Path, nome: str, conteudo: str, sufixo: str = "") -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip() or "arquivo"
    if sufixo and not nome.lower().endswith(sufixo):
        nome += sufixo
    destino = pasta / nome
    destino.write_text(conteudo, encoding="utf-8")
    return destino


def _rel(destino: Path, de: Path) -> str:
    import os

    return os.path.relpath(destino, de).replace("\\", "/")


def _data(valor: str | None, tz: ZoneInfo) -> datetime | None:
    if not valor:
        return None
    try:
        return datetime.fromisoformat(valor.replace("Z", "+00:00")).astimezone(tz)
    except ValueError:
        return None


def _fmt(dt: datetime | None) -> str:
    return f"{dt:%d/%m/%Y %H:%M}" if dt else "—"


def _indice_sem_projeto(cerebro: Cerebro, rel: Relatorio) -> None:
    pasta = cerebro.pasta / SEM_PROJETO
    if not (pasta / "chats").exists():
        return
    chats = sorted((pasta / "chats").glob("*.md"), reverse=True)
    linhas = ["# Chats sem projeto", "",
              "Conversas que ainda não foram ligadas a um projeto. Peça ao Vox para classificar, "
              "ou adicione o uuid em `chats` no projetos.json.", ""]
    linhas += [f"- [{c.stem}](chats/{c.name})" for c in chats]
    (pasta / "README.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")
