"""Sobe o servidor da interface com um Claude falso e conversa por WebSocket."""

import asyncio
import json

import aiohttp

from vox.cerebro import Cerebro
from vox.config import Config
from vox.gui.servidor import ServidorGui


class CerebroFalso(Cerebro):
    """Cérebro real (memória, uso, permissões), mas sem chamar o Claude."""

    async def iniciar(self, nova=False):
        self.retomada = False

    async def nova_conversa(self):
        self.memoria.salvar_sessao(None)

    async def encerrar(self):
        pass

    async def interromper(self):
        pass

    async def perguntar(self, texto):
        if texto.startswith("execute"):
            # mesmo caminho do Claude Code real: o hook PreToolUse decide
            r = await self._hook_pre_ferramenta({"tool_name": "Bash", "tool_input": {"command": "dir"}}, "t", None)
            permitido = r["hookSpecificOutput"]["permissionDecision"] == "allow"
            yield "Feito." if permitido else "Tudo bem, não executei."
            return
        for pedaco in ["Olá! ", "Você disse: ", texto, "."]:
            await asyncio.sleep(0.01)
            yield pedaco


async def _servidor(tmp_path):
    servidor = ServidorGui(Config(nome="Teste", raiz=tmp_path), usar_voz=False, usar_mic=False)
    a = servidor.assistente
    a.cerebro = CerebroFalso(a.cfg, pedir_permissao=a._pedir_permissao)
    a.cerebro.ao_atualizar_uso = a.emitir_uso
    a.cerebro.ao_usar_ferramenta = a._ao_usar_ferramenta
    a.cerebro.entregas.ao_entregar = lambda item: a._emitir({"tipo": "entrega", "item": item})
    return servidor, await servidor.iniciar()


async def _ate(ws, condicao, eventos):
    while True:
        ev = json.loads((await asyncio.wait_for(ws.receive(), 5)).data)
        eventos.append(ev)
        if condicao(ev):
            return ev


def test_conversa_pelo_websocket(tmp_path):
    async def rodar():
        servidor, url = await _servidor(tmp_path)
        eventos = []
        try:
            async with aiohttp.ClientSession() as s:
                assert "<title>Teste</title>" in await (await s.get(url)).text()
                async with s.ws_connect(url + "ws?t=" + servidor.token) as ws:
                    eventos.append(json.loads((await ws.receive()).data))
                    await ws.send_str(json.dumps({"tipo": "pergunta", "texto": "bom dia"}))
                    await _ate(ws, lambda e: e == {"tipo": "estado", "valor": "ocioso"}, eventos)
        finally:
            await servidor.encerrar()
        return eventos, servidor

    eventos, servidor = asyncio.run(rodar())
    boas_vindas = eventos[0]
    assert boas_vindas["tipo"] == "boas_vindas" and boas_vindas["mic"] is False
    assert boas_vindas["sessao"]["retomada"] is False and "uso" in boas_vindas
    assert eventos[1] == {"tipo": "usuario", "texto": "bom dia"}
    assert "".join(e["texto"] for e in eventos if e["tipo"] == "delta") == "Olá! Você disse: bom dia."
    fim = next(e for e in eventos if e["tipo"] == "fim")
    assert fim["primeira_frase_s"] is not None
    assert [e["tipo"] for e in servidor.historico][:2] == ["usuario", "delta"]


def test_cartao_de_permissao(tmp_path):
    async def rodar(permitir, sempre=False, vezes=1):
        servidor, url = await _servidor(tmp_path)
        respostas, pedidos = [], 0
        try:
            async with aiohttp.ClientSession() as s, s.ws_connect(url + "ws?t=" + servidor.token) as ws:
                await ws.receive()
                for _ in range(vezes):
                    eventos = []
                    await ws.send_str(json.dumps({"tipo": "pergunta", "texto": "execute dir"}))
                    while True:
                        ev = await _ate(ws, lambda e: e["tipo"] in ("permissao", "fim"), eventos)
                        if ev["tipo"] == "fim":
                            break
                        pedidos += 1
                        assert any(e["tipo"] == "ferramenta" and e["detalhe"] == "dir" for e in eventos)
                        assert ev["titulo"] == "Executar um comando" and ev["detalhe"] == "dir"
                        assert ev["id"] in servidor.pendentes
                        await ws.send_str(json.dumps({"tipo": "permissao_resposta", "id": ev["id"],
                                                      "permitir": permitir, "sempre": sempre}))
                    respostas.append("".join(e["texto"] for e in eventos if e["tipo"] == "delta"))
                    await _ate(ws, lambda e: e == {"tipo": "estado", "valor": "ocioso"}, [])
        finally:
            await servidor.encerrar()
        return respostas, pedidos, servidor

    respostas, pedidos, servidor = asyncio.run(rodar(True))
    assert respostas == ["Feito."] and pedidos == 1 and not servidor.pendentes
    respostas, _, _ = asyncio.run(rodar(False))
    assert respostas == ["Tudo bem, não executei."]
    # "permitir sempre nesta conversa" não pergunta de novo
    respostas, pedidos, _ = asyncio.run(rodar(True, sempre=True, vezes=2))
    assert respostas == ["Feito.", "Feito."] and pedidos == 1


def test_envelope_da_voz():
    import numpy as np

    from vox.voz import envelope

    taxa = 22050
    t = np.arange(taxa) / taxa
    audio = (np.sin(2 * np.pi * 200 * t) * np.linspace(0, 20000, taxa)).astype(np.int16)
    env = envelope(audio, taxa)
    assert len(env) == 30 and max(env) == 1.0 and env[0] < env[-1]


def test_rotina_bom_dia_sem_conta_avisa(tmp_path):
    async def rodar():
        servidor, url = await _servidor(tmp_path)
        try:
            async with aiohttp.ClientSession() as s, s.ws_connect(url + "ws?t=" + servidor.token) as ws:
                boas = json.loads((await ws.receive()).data)
                await ws.send_str(json.dumps({"tipo": "rotina", "nome": "bom_dia"}))
                ev = await _ate(ws, lambda e: e["tipo"] == "aviso", [])
                return boas, ev
        finally:
            await servidor.encerrar()

    boas, aviso = asyncio.run(rodar())
    assert all(not c["conectada"] for c in boas["sessao"]["contas"])
    assert "CONTAS.md" in aviso["texto"]


def test_websocket_exige_token_origem_e_host(tmp_path):
    async def rodar():
        servidor, url = await _servidor(tmp_path)
        try:
            async with aiohttp.ClientSession() as s:
                for destino, cabecalhos in [
                    (url + "ws", {}),                                                    # sem token
                    (url + "ws?t=" + servidor.token, {"Origin": "https://site-malicioso.com"}),
                ]:
                    try:
                        async with s.ws_connect(destino, headers=cabecalhos):
                            assert False, "deveria recusar"
                    except aiohttp.WSServerHandshakeError as erro:
                        assert erro.status == 403
                ok = url + "ws?t=" + servidor.token
                async with s.ws_connect(ok, headers={"Origin": url.rstrip("/")}) as ws:
                    assert json.loads((await ws.receive()).data)["tipo"] == "boas_vindas"
                async with s.get(url, headers={"Host": "vox.atacante.com"}) as r:     # DNS rebinding
                    assert r.status == 403
                async with s.get(url) as r:
                    assert r.status == 200 and servidor.token in await r.text()
        finally:
            await servidor.encerrar()

    asyncio.run(rodar())
