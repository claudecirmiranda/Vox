"""Notícias: leitura de feeds, agrupamento e mosaico."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

from vox.noticias import Noticia, Noticiario, agrupar, limpar_html, ler_feed, og_image, texto_da_pagina

AGORA = datetime.now(timezone.utc)
RSS = f"""<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>
<item><title>Juros caem pela terceira vez</title><link>https://ex.com/economia/1</link>
<pubDate>{(AGORA - timedelta(hours=1)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>
<description><![CDATA[<img src="https://ex.com/logo.gif" width="1"/><p>O Banco Central <b>reduziu</b> a taxa.</p>]]></description>
<media:content url="https://ex.com/img/juros.jpg" medium="image"/></item>
<item><title>Dólar recua</title><link>https://ex.com/economia/2</link>
<description><![CDATA[<img src="https://ex.com/fotos/dolar.jpg" width="640"/>Moeda americana cai.]]></description></item>
<item><title>Sem link</title></item>
</channel></rss>"""
AGENCIA = """<rss version="2.0"><channel><item><title>Chuvas em São Paulo</title>
<link>https://agencia.ex/geral/3</link><imagem-destaque>https://agencia.ex/foto.jpg</imagem-destaque>
<description>Texto</description></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Nova sonda lançada</title>
<link rel="alternate" href="https://ciencia.ex/sonda"/><updated>2026-12-03T10:00:00Z</updated>
<summary>Missão a Júpiter.</summary></entry></feed>"""


def test_le_rss_atom_e_imagens():
    itens = ler_feed(RSS, "Exemplo", "Economia", "https://ex.com/rss")
    assert [n.titulo for n in itens] == ["Juros caem pela terceira vez", "Dólar recua"]
    assert itens[0].imagem == "https://ex.com/img/juros.jpg" and itens[0].resumo == "O Banco Central reduziu a taxa."
    assert itens[1].imagem == "https://ex.com/fotos/dolar.jpg"      # da descrição, ignorando o logo
    assert ler_feed(AGENCIA, "Agência", "Brasil")[0].imagem == "https://agencia.ex/foto.jpg"
    atom = ler_feed(ATOM, "Ciência", "Ciência e Saúde")[0]
    assert atom.link == "https://ciencia.ex/sonda" and atom.publicada.startswith("2026-12-03T10:00")
    assert ler_feed("não é xml", "x", "y") == []


def test_agrupar_tira_repetidas_e_corta():
    base = dict(fonte="F", resumo="", imagem="")
    itens = [Noticia(str(i), f"Notícia {i}", f"https://x/{i}", categoria="Mundo",
                     publicada=(AGORA - timedelta(minutes=i)).isoformat(), **base) for i in range(12)]
    itens.append(Noticia("dup", "Notícia 0", "https://outro/0", categoria="Mundo", **base))   # mesmo título
    grupo = agrupar(itens, por_categoria=5)
    assert [n.id for n in grupo] == ["0", "1", "2", "3", "4"]


def test_auxiliares_de_pagina():
    pagina = ('<meta property="og:image" content="/capa.jpg"><article><p>Curto.</p>'
              '<p>Este é o primeiro parágrafo da matéria, com informação suficiente.</p></article>')
    assert og_image(pagina, "https://site.ex/materia") == "https://site.ex/capa.jpg"
    assert texto_da_pagina(pagina) == "Este é o primeiro parágrafo da matéria, com informação suficiente."
    assert limpar_html("<p>a &amp; b</p>") == "a & b"


def test_noticiario_cache_e_painel(tmp_path, monkeypatch):
    import aiohttp
    from aiohttp import web

    async def rodar():
        async def rss(_):
            return web.Response(text=RSS, content_type="application/rss+xml")

        async def quebrado(_):
            return web.Response(status=500)

        app = web.Application()
        app.router.add_get("/rss", rss)
        app.router.add_get("/quebrado", quebrado)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        porta = site._server.sockets[0].getsockname()[1]
        try:
            fontes = [{"nome": "Ex", "categoria": "Economia", "url": f"http://127.0.0.1:{porta}/rss"},
                      {"nome": "Fora", "categoria": "Mundo", "url": f"http://127.0.0.1:{porta}/quebrado"}]
            n = Noticiario(fontes, tmp_path / "noticias.json")
            itens = await n.atualizar()
            assert len(itens) == 2 and n.erros and "Fora" in n.erros[0]
            painel = n.para_painel()
            assert painel["categorias"] == ["Economia"] and painel["itens"][0]["titulo"].startswith("Juros")
            n2 = Noticiario(fontes, tmp_path / "noticias.json")      # reaproveita o cache
            assert len(await n2.atualizar()) == 2 and n2.item(itens[0].id)
        finally:
            await runner.cleanup()

    asyncio.run(rodar())
