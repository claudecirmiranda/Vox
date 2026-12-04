"""Servidor local da interface: entrega a página e troca eventos por WebSocket.

Comandos aceitos do navegador:
    {"tipo": "pergunta", "texto": str, "anexos"?: [caminho], "projeto"?: str}
    {"tipo": "ouvir"}
    {"tipo": "parar"}
    {"tipo": "permissao_resposta", "id": str, "permitir": bool, "sempre": bool}
    {"tipo": "nova_conversa"}
    {"tipo": "rotina", "nome": "bom_dia"}
    {"tipo": "uso"}
    {"tipo": "abrir_entrega", "caminho": str}   # abre no programa padrão do sistema
    {"tipo": "quadro_adicionar", "titulo", "projeto"?, "prazo"?, "coluna"?}
    {"tipo": "quadro_mover", "id", "coluna"}  /  {"tipo": "quadro_remover", "id"}
    {"tipo": "noticias", "forcar"?}  /  {"tipo": "noticias_resumir", "id"}  /  {"tipo": "noticias_abrir", "id"}

GET /entrega/<caminho>?t=<token> serve um arquivo do workspace para a pré-visualização.

Segurança (o servidor só escuta em 127.0.0.1, mas o navegador é compartilhado):
- Host: só aceita 127.0.0.1:<porta> e localhost:<porta>. Isso bloqueia DNS rebinding,
  em que um site externo passa a resolver para 127.0.0.1 e lê a página (e o token).
- WebSocket: exige o token da execução (?t=) e Origin igual ao do próprio Vox.
  Sem isso, qualquer página aberta no navegador poderia conectar e enviar comandos.
- O token muda a cada execução e só existe dentro da página servida pelo Vox.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import socket
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

from ..assistente import Assistente
from ..config import Config

PAGINA = Path(__file__).with_name("index.html")


class ServidorGui:
    def __init__(self, cfg: Config, usar_voz: bool = True, usar_mic: bool = True) -> None:
        self.cfg = cfg
        self.clientes: set[web.WebSocketResponse] = set()
        self.historico: list[dict[str, Any]] = []   # reenviado se a página recarregar
        self.ultimos: dict[str, dict[str, Any]] = {}  # último "sessao" e "uso"
        self.pendentes: dict[str, dict[str, Any]] = {}  # permissões aguardando resposta
        self.assistente = Assistente(cfg, self.emitir, usar_voz=usar_voz, usar_mic=usar_mic)
        self.app = web.Application(middlewares=[self._so_host_local], client_max_size=26 * 1024 * 1024)
        self.app.router.add_get("/", self._pagina)
        self.app.router.add_get("/ws", self._ws)
        self.app.router.add_get("/entrega/{caminho:.+}", self._entrega)
        self.app.router.add_post("/anexo", self._anexo)
        self.app.router.add_post("/automacao", self._automacao)
        self.token = secrets.token_urlsafe(16)
        self._runner: web.AppRunner | None = None
        self._tarefas: set[asyncio.Task] = set()
        self.porta = 0

    # ---------- eventos para a página ----------
    def emitir(self, evento: dict[str, Any]) -> None:
        tipo = evento["tipo"]
        if tipo in ("usuario", "delta", "fim", "aviso", "ferramenta"):
            self.historico.append(evento)
        elif tipo == "sessao":
            self.historico = []
            self.ultimos["sessao"] = evento
        elif tipo == "uso":
            self.ultimos["uso"] = evento
        elif tipo == "permissao":
            self.pendentes[evento["id"]] = evento
        elif tipo == "permissao_resolvida":
            self.pendentes.pop(evento["id"], None)
        dados = json.dumps(evento, ensure_ascii=False)
        for ws in list(self.clientes):
            if not ws.closed:
                asyncio.ensure_future(ws.send_str(dados))

    # ---------- segurança ----------
    def _hosts_permitidos(self) -> set[str]:
        return {f"127.0.0.1:{self.porta}", f"localhost:{self.porta}"}

    @web.middleware
    async def _so_host_local(self, req: web.Request, handler):
        if req.host not in self._hosts_permitidos():
            raise web.HTTPForbidden(text="Host não permitido.")
        return await handler(req)

    def _ws_autorizado(self, req: web.Request) -> bool:
        if not secrets.compare_digest(req.query.get("t", ""), self.token):
            return False
        origem = req.headers.get("Origin")
        # Navegadores sempre mandam Origin no WebSocket; clientes locais (testes) podem omitir.
        return origem is None or origem in {f"http://{h}" for h in self._hosts_permitidos()}

    # ---------- rotas ----------
    async def _pagina(self, _req: web.Request) -> web.Response:
        html = PAGINA.read_text(encoding="utf-8").replace("{{NOME}}", self.cfg.nome).replace("{{TOKEN}}", self.token)
        return web.Response(text=html, content_type="text/html")

    async def _automacao(self, req: web.Request) -> web.Response:
        """POST /automacao?t=<token> {titulo, texto, falar}: aviso do serviço de automações."""
        if not secrets.compare_digest(req.query.get("t", ""), self.token):
            raise web.HTTPForbidden()
        dados = await req.json()
        await self.assistente.aviso_automacao(str(dados.get("titulo", ""))[:120], str(dados.get("texto", ""))[:2000],
                                              bool(dados.get("falar", True)))
        return web.json_response({"ok": True})

    def _gravar_endereco(self, remover: bool = False) -> None:
        """dados/gui.json: porta e token desta execução, para o serviço de automações avisar a janela."""
        arquivo = self.assistente.cfg.caminho(self.assistente.cfg.memoria.pasta_dados) / "gui.json"
        try:
            if remover:
                arquivo.unlink(missing_ok=True)
            else:
                arquivo.parent.mkdir(parents=True, exist_ok=True)
                arquivo.write_text(json.dumps({"porta": self.porta, "token": self.token}), encoding="utf-8")
        except OSError:
            pass

    async def _anexo(self, req: web.Request) -> web.Response:
        """POST /anexo?t=<token>, multipart com o campo "arquivo": guarda em workspace/recebidos/."""
        if not secrets.compare_digest(req.query.get("t", ""), self.token):
            raise web.HTTPForbidden()
        from ..anexos import LIMITE_BYTES

        leitor = await req.multipart()
        campo = await leitor.next()
        if campo is None or campo.name != "arquivo":
            raise web.HTTPBadRequest(text="Envie o campo 'arquivo'.")
        dados = bytearray()
        while pedaco := await campo.read_chunk(256 * 1024):
            dados.extend(pedaco)
            if len(dados) > LIMITE_BYTES:
                raise web.HTTPRequestEntityTooLarge(max_size=LIMITE_BYTES, actual_size=len(dados))
        try:
            rel = self.assistente.anexos.receber(campo.filename or "arquivo", bytes(dados))
        except ValueError as erro:
            raise web.HTTPBadRequest(text=str(erro))
        return web.json_response({"caminho": rel, "nome": rel.rsplit("/", 1)[-1], "tamanho": len(dados)})

    async def _entrega(self, req: web.Request) -> web.StreamResponse:
        if not secrets.compare_digest(req.query.get("t", ""), self.token):
            raise web.HTTPForbidden()
        try:
            alvo = self.assistente.cerebro.entregas.resolver(req.match_info["caminho"])
        except (ValueError, FileNotFoundError):
            raise web.HTTPNotFound()
        resposta = web.FileResponse(alvo)
        # a página entregue roda isolada (sem acesso à interface do Vox)
        resposta.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-popups allow-forms"
        resposta.headers["Cache-Control"] = "no-store"
        return resposta

    async def _ws(self, req: web.Request) -> web.WebSocketResponse:
        if not self._ws_autorizado(req):
            raise web.HTTPForbidden(text="Conexão recusada.")
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(req)
        self.clientes.add(ws)
        await ws.send_str(json.dumps({
            "tipo": "boas_vindas",
            "nome": self.cfg.nome,
            "mic": self.assistente.mic is not None,
            "voz": self.assistente.voz is not None,
            "historico": self.historico,
            "sessao": self.ultimos.get("sessao"),
            "uso": self.ultimos.get("uso"),
            "pendentes": list(self.pendentes.values()),
            "entregas": self.assistente.cerebro.entregas.listar(),
            "quadro": self.assistente.cerebro.quadro.para_painel(),
            "projetos": [pr.nome for pr in (self.assistente.cerebro.projetos.projetos
                                            if self.assistente.cerebro.projetos else [])],
        }, ensure_ascii=False))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    self._comando(json.loads(msg.data))
        finally:
            self.clientes.discard(ws)
        return ws

    def _comando(self, cmd: dict[str, Any]) -> None:
        tipo = cmd.get("tipo")
        if tipo == "pergunta":
            anexos = [str(a) for a in cmd.get("anexos") or []]
            if anexos:
                coro = self.assistente.perguntar_com_anexos(str(cmd.get("texto", "")), anexos,
                                                            str(cmd.get("projeto", "")))
            else:
                coro = self.assistente.perguntar(str(cmd.get("texto", "")))
        elif tipo == "ouvir":
            coro = self.assistente.ouvir()
        elif tipo == "parar":
            coro = self.assistente.parar()
        elif tipo == "rotina":
            coro = self.assistente.rotina(str(cmd.get("nome", "")))
        elif tipo == "nova_conversa":
            coro = self.assistente.nova_conversa()
        elif tipo == "permissao_resposta":
            self.assistente.responder_permissao(
                str(cmd.get("id", "")), bool(cmd.get("permitir")), bool(cmd.get("sempre")))
            return
        elif tipo == "uso":
            self.assistente.emitir_uso()
            return
        elif tipo == "noticias":
            coro = self.assistente.mostrar_noticias(bool(cmd.get("forcar")))
        elif tipo == "noticias_resumir":
            coro = self.assistente.resumir_noticia(str(cmd.get("id", "")))
        elif tipo == "noticias_abrir":
            self.assistente.abrir_noticia(str(cmd.get("id", "")))
            return
        elif tipo in ("quadro_adicionar", "quadro_mover", "quadro_remover"):
            quadro = self.assistente.cerebro.quadro
            try:
                if tipo == "quadro_adicionar":
                    quadro.adicionar(str(cmd.get("titulo", "")), str(cmd.get("projeto", "")),
                                     str(cmd.get("prazo", "")), str(cmd.get("coluna") or "A fazer"))
                elif tipo == "quadro_mover":
                    quadro.mover(str(cmd.get("id", "")), str(cmd.get("coluna", "")))
                else:
                    quadro.remover(str(cmd.get("id", "")))
            except ValueError as erro:
                self.emitir({"tipo": "aviso", "texto": str(erro)})
            return
        elif tipo == "abrir_entrega":
            try:
                self.assistente.cerebro.entregas.abrir_no_sistema(str(cmd.get("caminho", "")))
            except (ValueError, FileNotFoundError, OSError) as erro:
                self.emitir({"tipo": "aviso", "texto": f"Não foi possível abrir o arquivo: {erro}"})
            return
        else:
            return
        tarefa = asyncio.create_task(coro)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    # ---------- ciclo de vida ----------
    async def iniciar(self, porta: int = 0) -> str:
        await self.assistente.iniciar()
        self.porta = porta or _porta_livre()
        self._runner = web.AppRunner(self.app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", self.porta).start()
        self._gravar_endereco()
        return f"http://127.0.0.1:{self.porta}/"

    async def encerrar(self) -> None:
        self._gravar_endereco(remover=True)
        for ws in list(self.clientes):
            await ws.close()
        if self._runner:
            await self._runner.cleanup()
        await self.assistente.encerrar()


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
