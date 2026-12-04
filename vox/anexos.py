"""Anexos: arquivos que o usuário envia pela interface (botão de clipe ou arrastar e soltar).

O arquivo chega em workspace/recebidos/ e, quando a mensagem é enviada, vai para
a pasta do projeto escolhido (cerebro/<projeto>/arquivos/recebidos/). O Vox
recebe na mensagem o caminho de cada anexo.

Word (.docx), legendas (.vtt, .srt) e texto ganham uma cópia em .txt ao lado,
para o Claude ler direto com Read, sem precisar de comando no terminal.
PDF, imagens, .md e .txt o Claude lê como estão.
"""

from __future__ import annotations

import re
import shutil
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

LIMITE_BYTES = 25 * 1024 * 1024


def nome_seguro(nome: str) -> str:
    nome = Path(nome.replace("\\", "/")).name
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(". ") or "arquivo"
    return nome[:120]


def caminho_livre(pasta: Path, nome: str) -> Path:
    alvo = pasta / nome
    base, ext = alvo.stem, alvo.suffix
    n = 2
    while alvo.exists():
        alvo = pasta / f"{base}-{n}{ext}"
        n += 1
    return alvo


def texto_docx(caminho: Path) -> str:
    """Texto de um .docx sem dependências: parágrafos do word/document.xml."""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(caminho) as z:
        raiz = ElementTree.fromstring(z.read("word/document.xml"))
    paragrafos = []
    for p in raiz.iter(f"{ns}p"):
        partes = []
        for no in p.iter():
            if no.tag == f"{ns}t" and no.text:
                partes.append(no.text)
            elif no.tag in (f"{ns}tab",):
                partes.append("\t")
            elif no.tag in (f"{ns}br", f"{ns}cr"):
                partes.append("\n")
        paragrafos.append("".join(partes))
    return "\n".join(paragrafos).strip()


def texto_legenda(caminho: Path) -> str:
    """Texto corrido de .vtt/.srt, sem números, tempos nem cabeçalho; junta falas repetidas."""
    linhas, anterior = [], None
    for linha in caminho.read_text(encoding="utf-8", errors="replace").splitlines():
        l = linha.strip()
        if not l or l == "WEBVTT" or l.isdigit() or "-->" in l or l.startswith(("NOTE", "STYLE", "Kind:", "Language:")):
            continue
        l = re.sub(r"<[^>]+>", "", l)        # tags de voz/estilo do VTT
        if l != anterior:
            linhas.append(l)
        anterior = l
    return "\n".join(linhas)


def extrair_texto(caminho: Path) -> Path | None:
    """Gera <arquivo>.txt ao lado quando o formato precisa de conversão. Devolve o .txt ou None."""
    ext = caminho.suffix.lower()
    try:
        if ext == ".docx":
            texto = texto_docx(caminho)
        elif ext in (".vtt", ".srt"):
            texto = texto_legenda(caminho)
        else:
            return None
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError):
        return None
    if not texto:
        return None
    destino = caminho.with_name(caminho.name + ".txt")
    destino.write_text(texto, encoding="utf-8")
    return destino


class Anexos:
    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).resolve()
        self.entrada = self.workspace / "recebidos"

    def receber(self, nome: str, dados: bytes) -> str:
        """Salva o upload em recebidos/AAAA-MM-DD/ e devolve o caminho relativo ao workspace."""
        if len(dados) > LIMITE_BYTES:
            raise ValueError(f"Arquivo maior que {LIMITE_BYTES // (1024 * 1024)} MB.")
        pasta = self.entrada / date.today().isoformat()
        pasta.mkdir(parents=True, exist_ok=True)
        alvo = caminho_livre(pasta, nome_seguro(nome))
        alvo.write_bytes(dados)
        return self.relativo(alvo)

    def relativo(self, caminho: Path) -> str:
        return str(caminho.resolve().relative_to(self.workspace)).replace("\\", "/")

    def _dentro(self, relativo: str) -> Path:
        alvo = (self.workspace / relativo).resolve()
        if self.workspace not in alvo.parents or not alvo.is_file():
            raise ValueError(f"Anexo inválido: {relativo}")
        return alvo

    def preparar(self, relativos: list[str], pasta_projeto: Path | None = None) -> list[dict[str, str]]:
        """Move para a pasta do projeto (se houver) e extrai texto. Devolve [{arquivo, texto?}]."""
        prontos = []
        for rel in relativos:
            origem = self._dentro(rel)
            destino = origem
            if pasta_projeto is not None:
                pasta = pasta_projeto / "arquivos" / "recebidos"
                pasta.mkdir(parents=True, exist_ok=True)
                destino = caminho_livre(pasta, origem.name)
                shutil.move(str(origem), destino)
            item = {"arquivo": self.relativo(destino)}
            txt = extrair_texto(destino)
            if txt:
                item["texto"] = self.relativo(txt)
            prontos.append(item)
        return prontos


def mensagem_com_anexos(texto: str, anexos: list[dict[str, str]], projeto: str = "") -> str:
    """O pedido do usuário + onde estão os arquivos (caminhos relativos ao workspace)."""
    if not anexos:
        return texto
    linhas = [texto.strip() or "Recebi estes arquivos.", "",
              "Arquivos anexados" + (f" ao projeto {projeto}" if projeto else "") + " (caminhos no workspace):"]
    for a in anexos:
        linhas.append(f"- {a['arquivo']}" + (f" (texto extraído em {a['texto']})" if a.get("texto") else ""))
    linhas.append("Leia os arquivos com Read antes de responder.")
    return "\n".join(linhas)
