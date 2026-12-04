"""Notícias: feeds RSS/Atom organizados por categoria, para o mosaico da interface.

Tudo roda no computador do usuário: o Vox baixa os feeds configurados em
[noticias], junta, tira repetidas, ordena por data e guarda em
dados/noticias.json (reaproveitado por alguns minutos). Abrir o mosaico e
navegar não gasta o plano do Claude; só o resumo de uma notícia passa por ele.

Imagem de cada notícia, na ordem: media:content, media:thumbnail, enclosure,
<imagem-destaque> (Agência Brasil), primeira <img> útil da descrição e, por
último, a og:image da página (só para as que ficaram sem imagem).
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Vox/0.10 (assistente pessoal; leitor de RSS)"
CATEGORIAS_ORDEM = ["Destaques", "Brasil", "Política", "Economia", "Mundo", "Tecnologia",
                    "Ciência e Saúde", "Esportes", "Cultura"]
LIXO_IMAGEM = re.compile(r"logo|pixel|tracking|spacer|blank|1x1|feedburner|doubleclick|\.gif(\?|$)", re.I)


@dataclass
class Noticia:
    id: str
    titulo: str
    link: str
    fonte: str
    categoria: str
    resumo: str = ""
    imagem: str = ""
    publicada: str = ""        # ISO 8601 em UTC, ou vazio

    @property
    def momento(self) -> float:
        try:
            return datetime.fromisoformat(self.publicada).timestamp()
        except ValueError:
            return 0.0


# ---------- leitura de feeds ----------
def _texto(no: ElementTree.Element | None) -> str:
    return (no.text or "").strip() if no is not None else ""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _filho(item: ElementTree.Element, *nomes: str) -> ElementTree.Element | None:
    for f in item:
        if _local(f.tag) in nomes:
            return f
    return None


def _filhos(item: ElementTree.Element, nome: str) -> list[ElementTree.Element]:
    return [f for f in item if _local(f.tag) == nome]


def limpar_html(texto: str, limite: int = 320) -> str:
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", texto or "", flags=re.S | re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= limite else t[: limite - 1].rsplit(" ", 1)[0] + "…"


def _data(texto: str) -> str:
    if not texto:
        return ""
    try:
        dt = parsedate_to_datetime(texto)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _imagem(item: ElementTree.Element, descricao_html: str, base: str) -> str:
    for f in item.iter():
        nome = _local(f.tag)
        url = f.get("url") or ""
        if nome in ("content", "thumbnail") and url and (f.get("medium") in (None, "image")
                                                         or re.search(r"\.(jpe?g|png|webp)", url, re.I)):
            return urljoin(base, url)
        if nome == "enclosure" and url and (f.get("type", "").startswith("image") or re.search(r"\.(jpe?g|png|webp)", url, re.I)):
            return urljoin(base, url)
        if nome in ("imagem-destaque", "image") and (f.text or "").strip().startswith("http"):
            return f.text.strip()
    for m in re.finditer(r"<img[^>]+src=[\"']([^\"']+)[\"'][^>]*>", descricao_html or "", re.I):
        tag, src = m.group(0), m.group(1)
        dims = re.findall(r"(?:width|height)=[\"']?(\d+)", tag)
        if LIXO_IMAGEM.search(src) or any(int(d) < 80 for d in dims):
            continue
        return urljoin(base, html.unescape(src))
    return ""


def ler_feed(xml: str | bytes, fonte: str, categoria: str, url_feed: str = "") -> list[Noticia]:
    """RSS 2.0, RSS 0.9x e Atom. Itens sem título ou link são ignorados."""
    try:
        raiz = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return []
    itens = [n for n in raiz.iter() if _local(n.tag) in ("item", "entry")]
    noticias = []
    for item in itens:
        titulo = limpar_html(_texto(_filho(item, "title")), 220)
        link_no = _filho(item, "link")
        link = _texto(link_no) or (link_no.get("href", "") if link_no is not None else "")
        if not link:
            alternativos = [l for l in _filhos(item, "link") if l.get("rel") in (None, "alternate")]
            link = alternativos[0].get("href", "") if alternativos else ""
        if not titulo or not link.startswith("http"):
            continue
        descricao = _texto(_filho(item, "description", "summary", "content", "encoded"))
        cat_item = _texto(_filho(item, "category"))
        publicada = _data(_texto(_filho(item, "pubdate", "published", "updated", "date")))
        noticias.append(Noticia(
            id=hashlib.sha1(link.encode()).hexdigest()[:12], titulo=titulo, link=link, fonte=fonte,
            categoria=categoria or cat_item or "Destaques", resumo=limpar_html(descricao),
            imagem=_imagem(item, descricao, url_feed or link), publicada=publicada))
    return noticias


def og_image(pagina: str, base: str) -> str:
    for padrao in (r"<meta[^>]+property=[\"']og:image[\"'][^>]+content=[\"']([^\"']+)",
                   r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+property=[\"']og:image",
                   r"<meta[^>]+name=[\"']twitter:image[\"'][^>]+content=[\"']([^\"']+)"):
        m = re.search(padrao, pagina, re.I)
        if m:
            return urljoin(base, html.unescape(m.group(1)))
    return ""


def texto_da_pagina(pagina: str, limite: int = 8000) -> str:
    """Texto principal de uma matéria: parágrafos do <article> (ou da página toda)."""
    corpo = re.search(r"<article[^>]*>(.*?)</article>", pagina, re.S | re.I)
    trecho = corpo.group(1) if corpo else pagina
    paragrafos = [limpar_html(p, 2000) for p in re.findall(r"<p[^>]*>(.*?)</p>", trecho, re.S | re.I)]
    texto = "\n\n".join(p for p in paragrafos if len(p) > 40)
    return texto[:limite]


# ---------- agregação ----------
def _chave_titulo(t: str) -> str:
    return re.sub(r"\W+", " ", t.lower()).strip()[:80]


def agrupar(noticias: list[Noticia], por_categoria: int = 8) -> list[Noticia]:
    """Tira repetidas (mesmo link ou título), ordena por data e corta por categoria."""
    vistos_link, vistos_titulo, unicas = set(), set(), []
    for n in sorted(noticias, key=lambda n: n.momento, reverse=True):
        chave = _chave_titulo(n.titulo)
        if n.link in vistos_link or chave in vistos_titulo:
            continue
        vistos_link.add(n.link)
        vistos_titulo.add(chave)
        unicas.append(n)
    contagem: dict[str, int] = {}
    selecionadas = []
    for n in unicas:
        if contagem.get(n.categoria, 0) < por_categoria:
            contagem[n.categoria] = contagem.get(n.categoria, 0) + 1
            selecionadas.append(n)
    return selecionadas


def ordenar_categorias(nomes: set[str]) -> list[str]:
    return sorted(nomes, key=lambda c: (CATEGORIAS_ORDEM.index(c) if c in CATEGORIAS_ORDEM else 99, c))


@dataclass
class Noticiario:
    fontes: list[dict[str, str]]
    arquivo: Path
    por_categoria: int = 8
    validade_s: int = 20 * 60
    itens: list[Noticia] = field(default_factory=list)
    atualizado: float = 0.0
    erros: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.arquivo.exists():
            try:
                dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
                self.itens = [Noticia(**n) for n in dados.get("itens", [])]
                self.atualizado = float(dados.get("atualizado", 0))
            except (json.JSONDecodeError, TypeError):
                pass

    def item(self, id_: str) -> Noticia | None:
        return next((n for n in self.itens if n.id == id_), None)

    async def atualizar(self, forcar: bool = False) -> list[Noticia]:
        if not forcar and self.itens and time.time() - self.atualizado < self.validade_s:
            return self.itens
        import aiohttp

        self.erros = []
        tempo = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=tempo, headers={"User-Agent": USER_AGENT}) as s:
            async def baixar(fonte: dict[str, str]) -> list[Noticia]:
                try:
                    async with s.get(fonte["url"]) as r:
                        r.raise_for_status()
                        return ler_feed(await r.read(), fonte.get("nome", urlparse(fonte["url"]).netloc),
                                        fonte.get("categoria", ""), fonte["url"])
                except Exception as erro:  # um feed fora do ar não derruba os outros
                    self.erros.append(f"{fonte.get('nome', fonte.get('url'))}: {erro.__class__.__name__}")
                    return []

            listas = await asyncio.gather(*(baixar(f) for f in self.fontes if f.get("url")))
            itens = agrupar([n for l in listas for n in l], self.por_categoria)
            sem_imagem = [n for n in itens if not n.imagem][:24]

            async def completar(n: Noticia) -> None:
                try:
                    async with s.get(n.link, timeout=aiohttp.ClientTimeout(total=5)) as r:
                        n.imagem = og_image((await r.content.read(300_000)).decode("utf-8", "ignore"), n.link)
                except Exception:
                    pass

            await asyncio.gather(*(completar(n) for n in sem_imagem))
        if itens or not self.itens:
            self.itens, self.atualizado = itens, time.time()
            self.arquivo.parent.mkdir(parents=True, exist_ok=True)
            self.arquivo.write_text(json.dumps({"atualizado": self.atualizado, "itens": [asdict(n) for n in itens]},
                                               ensure_ascii=False), encoding="utf-8")
        return self.itens

    async def ler(self, id_: str) -> str:
        """Texto da matéria (para o Claude resumir). Só links que vieram dos feeds."""
        n = self.item(id_)
        if not n:
            raise ValueError("Notícia não encontrada; atualize o mosaico.")
        import aiohttp

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),
                                         headers={"User-Agent": USER_AGENT}) as s:
            async with s.get(n.link) as r:
                r.raise_for_status()
                pagina = (await r.content.read(2_000_000)).decode("utf-8", "ignore")
        return texto_da_pagina(pagina) or n.resumo

    def para_painel(self) -> dict[str, Any]:
        return {"atualizado": self.atualizado, "erros": self.erros,
                "categorias": ordenar_categorias({n.categoria for n in self.itens}),
                "itens": [asdict(n) for n in self.itens]}


FONTES_PADRAO = [
    {"nome": "g1", "categoria": "Destaques", "url": "https://g1.globo.com/rss/g1/"},
    {"nome": "g1", "categoria": "Política", "url": "https://g1.globo.com/rss/g1/politica/"},
    {"nome": "g1", "categoria": "Economia", "url": "https://g1.globo.com/rss/g1/economia/"},
    {"nome": "g1", "categoria": "Mundo", "url": "https://g1.globo.com/rss/g1/mundo/"},
    {"nome": "g1", "categoria": "Tecnologia", "url": "https://g1.globo.com/rss/g1/tecnologia/"},
    {"nome": "g1", "categoria": "Ciência e Saúde", "url": "https://g1.globo.com/rss/g1/ciencia-e-saude/"},
    {"nome": "ge", "categoria": "Esportes", "url": "https://ge.globo.com/rss/ge/"},
    {"nome": "Agência Brasil", "categoria": "Brasil", "url": "https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml"},
    {"nome": "BBC News Brasil", "categoria": "Mundo", "url": "https://feeds.bbci.co.uk/portuguese/rss.xml"},
]


# ---------- ferramentas do Claude ----------
def criar_ferramentas(noticiario: "Noticiario", ao_mostrar) -> list[Any]:
    from claude_agent_sdk import tool

    def texto(t: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": t}]}

    @tool("noticias_buscar",
          "Busca as notícias do dia nos feeds configurados e abre o mosaico de notícias na tela. "
          "Use quando o usuário pedir notícias ou um resumo do dia. Devolve as manchetes por categoria, com id.",
          {"type": "object", "properties": {
              "categoria": {"type": "string", "description": "Opcional: só uma categoria (ex.: Economia)."},
              "atualizar": {"type": "boolean", "description": "Forçar nova busca, ignorando o que já foi baixado."}},
           "required": []})
    async def noticias_buscar(args: dict[str, Any]) -> dict[str, Any]:
        itens = await noticiario.atualizar(bool(args.get("atualizar")))
        cat = (args.get("categoria") or "").strip().lower()
        ao_mostrar(args.get("categoria") or "")
        if not itens:
            return texto("Não consegui baixar notícias agora." + (f" Falhas: {'; '.join(noticiario.erros)}" if noticiario.erros else ""))
        linhas = ["O mosaico de notícias está aberto na tela."]
        for c in ordenar_categorias({n.categoria for n in itens}):
            if cat and cat not in c.lower():
                continue
            linhas.append(f"\n{c}:")
            linhas += [f"- [{n.id}] {n.titulo} ({n.fonte})" for n in itens if n.categoria == c][:5]
        return texto("\n".join(linhas))

    @tool("noticias_ler",
          "Lê o texto de uma notícia do mosaico pelo id, para você resumir. Resuma em 3 a 5 frases com suas "
          "palavras, sem copiar trechos longos, e cite a fonte.",
          {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]})
    async def noticias_ler(args: dict[str, Any]) -> dict[str, Any]:
        n = noticiario.item(str(args["id"]))
        if not n:
            return {"content": [{"type": "text", "text": "Notícia não encontrada; busque as notícias de novo."}], "is_error": True}
        try:
            corpo = await noticiario.ler(n.id)
        except Exception as erro:
            corpo = f"(Não consegui abrir a página: {erro.__class__.__name__}. Use o resumo do feed.)\n{n.resumo}"
        return texto(f"{n.titulo}\nFonte: {n.fonte} · {n.link}\n\n{corpo}")

    return [noticias_buscar, noticias_ler]


def _registrar() -> None:
    from .registro import Ferramenta, registrar

    registrar(
        Ferramenta("mcp__vox__noticias_buscar", "leitura",
                   lambda e: ("Buscando notícias", str(e.get("categoria") or ""))),
        Ferramenta("mcp__vox__noticias_ler", "leitura", lambda e: ("Lendo notícia", str(e.get("id", "")))),
    )


_registrar()
