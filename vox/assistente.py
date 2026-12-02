"""Orquestra um turno de conversa e publica eventos para a interface.

A interface gráfica não fala com o Claude, o Whisper ou o Piper diretamente:
ela só recebe eventos (dicts) e envia comandos. Isso mantém a UI trocável
(hoje pywebview, amanhã Tauri) sem mexer no núcleo.

Eventos emitidos:
    {"tipo": "estado",  "valor": "ocioso" | "ouvindo" | "pensando" | "falando"}
    {"tipo": "usuario", "texto": str}
    {"tipo": "delta",   "texto": str}               # pedaço da resposta (streaming)
    {"tipo": "fala",    "envelope": [float], "fps": int}   # frase começando a tocar
    {"tipo": "fim",     "primeira_frase_s": float | None, "custo_usd": float | None}
    {"tipo": "aviso",   "texto": str}
    {"tipo": "permissao", "id": str, "titulo": str, "detalhe": str, "ferramenta": str}
    {"tipo": "permissao_resolvida", "id": str, "permitido": bool}
    {"tipo": "ferramenta", "titulo": str, "detalhe": str, "ferramenta": str}   # atividade visível
    {"tipo": "sessao",  "retomada": bool, "historico": [[papel, texto]], "memoria": int}
    {"tipo": "uso",     ...resumo do MonitorDeUso}
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from typing import Any

from .cerebro import Cerebro
from .config import Config
from .fala import FatiadorDeFrases

Emissor = Callable[[dict[str, Any]], None]

# Rotinas: um botão na interface envia um pedido pronto ao Claude.
ROTINAS = {
    "bom_dia": (
        "Resumo do dia",
        "Faça meu resumo da manhã, falado e curto. Primeiro, a agenda de hoje em todas as contas: "
        "quantos compromissos e os horários principais. Depois, os e-mails não lidos que parecem "
        "importantes (pessoas reais, prazos, pedidos diretos), ignorando propagandas e notificações "
        "automáticas: diga quantos são e destaque no máximo três, com remetente e assunto. "
        "Termine perguntando se quero ler ou responder algum.",
    ),
}


class Assistente:
    def __init__(self, cfg: Config, emitir: Emissor, usar_voz: bool = True, usar_mic: bool = True) -> None:
        self.cfg = cfg
        self._emitir = emitir
        self.usar_voz = usar_voz
        self.usar_mic = usar_mic
        self.cerebro = Cerebro(cfg, pedir_permissao=self._pedir_permissao)
        self.cerebro.ao_atualizar_uso = self.emitir_uso
        self.cerebro.ao_usar_ferramenta = self._ao_usar_ferramenta
        self.cerebro.entregas.ao_entregar = lambda item: self._emitir({"tipo": "entrega", "item": item})
        self._permissoes: dict[str, asyncio.Future] = {}
        self._sempre_permitidas: set[str] = set()
        self.voz = None
        self.mic = None
        self.transcritor = None
        self._turno = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._interrompido = False
        self._espera_permissao = 0.0   # tempo gasto esperando o usuário confirmar

    # ---------- ciclo de vida ----------
    async def iniciar(self) -> None:
        self._loop = asyncio.get_running_loop()
        if self.usar_voz:
            from .voz import Voz

            self.voz = Voz(self.cfg.tts, self.cfg.caminho(self.cfg.tts.voz))
            self.voz.ao_falar = self._ao_falar_thread
        if self.usar_mic:
            from .ouvido import Microfone, Transcritor

            self.transcritor = await asyncio.to_thread(Transcritor, self.cfg.stt)
            self.mic = Microfone(self.cfg.mic)
        await self.cerebro.iniciar()
        self._emitir_sessao()
        self.emitir_uso()
        self._estado("ocioso")

    async def encerrar(self) -> None:
        await self.cerebro.encerrar()

    # ---------- comandos ----------
    async def perguntar(self, texto: str, exibir: str | None = None) -> None:
        """`exibir` é o que aparece na tela no lugar do pedido (usado pelas rotinas)."""
        texto = texto.strip()
        if not texto:
            return
        async with self._turno:
            self._interrompido = False
            self._emitir({"tipo": "usuario", "texto": exibir or texto})
            await self._responder(texto)

    async def rotina(self, nome: str) -> None:
        if nome not in ROTINAS:
            self._emitir({"tipo": "aviso", "texto": f"Rotina desconhecida: {nome}"})
            return
        tem_contas, tem_cerebro = bool(self.cerebro.contas.conectadas()), self.cerebro.projetos is not None
        if nome == "bom_dia" and not (tem_contas or tem_cerebro):
            self._emitir({"tipo": "aviso", "texto": "Conecte uma conta Google ou Microsoft para o resumo do dia. "
                                                     "Veja CONTAS.md."})
            return
        rotulo, pedido = ROTINAS[nome]
        if nome == "bom_dia":
            if not tem_contas:
                pedido = "Faça meu resumo da manhã, falado e curto."
            if tem_cerebro:
                pedido += (" Por fim, use cerebro_listar e lembre de no máximo dois projetos em andamento "
                           "ou aguardando que estão há mais tempo sem atividade, com o próximo passo de cada um.")
        await self.perguntar(pedido, exibir=rotulo)

    async def ouvir(self) -> None:
        if not self.mic:
            self._emitir({"tipo": "aviso", "texto": "O microfone está desligado nesta sessão."})
            return
        async with self._turno:
            self._interrompido = False
            self._estado("ouvindo")
            audio = await asyncio.to_thread(self.mic.ouvir)
            from .ouvido import diagnosticar_audio

            aviso = diagnosticar_audio(audio)
            if aviso:
                self._emitir({"tipo": "aviso", "texto": aviso})
            self._estado("pensando")
            texto = await asyncio.to_thread(self.transcritor.transcrever, audio)
            if not texto:
                self._emitir({"tipo": "aviso", "texto": "Não entendi o que foi dito. Tente de novo."})
                self._estado("ocioso")
                return
            self._emitir({"tipo": "usuario", "texto": texto})
            await self._responder(texto)

    async def parar(self) -> None:
        """Interrompe a resposta em andamento: para de gerar e de falar."""
        self._interrompido = True
        for fut in list(self._permissoes.values()):
            if not fut.done():
                fut.set_result((False, "O usuário interrompeu a resposta."))
        if self.voz:
            self.voz.calar()
        await self.cerebro.interromper()

    async def nova_conversa(self) -> None:
        """Começa uma conversa do zero (a memória de longo prazo continua)."""
        await self.parar()
        async with self._turno:
            self._sempre_permitidas.clear()
            self._estado("pensando")
            await self.cerebro.nova_conversa()
            self._emitir_sessao()
            self.emitir_uso()
            self._estado("ocioso")

    def responder_permissao(self, id_: str, permitir: bool, sempre: bool = False) -> None:
        fut = self._permissoes.get(id_)
        if fut and not fut.done():
            fut.set_result((permitir, "" if permitir else "O usuário negou esta ação.", sempre))

    def emitir_uso(self) -> None:
        self._emitir({"tipo": "uso", **self.cerebro.uso.resumo()})

    # ---------- interno ----------
    async def _pedir_permissao(self, ferramenta: str, entrada: dict[str, Any]) -> tuple[bool, str]:
        """Chamado pelo cérebro antes de uma ação que precisa de confirmação."""
        if ferramenta in self._sempre_permitidas:
            return True, ""
        id_ = uuid.uuid4().hex[:8]
        titulo, detalhe = descrever_acao(ferramenta, entrada)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._permissoes[id_] = fut
        self._emitir({"tipo": "permissao", "id": id_, "titulo": titulo, "detalhe": detalhe,
                      "ferramenta": ferramenta})
        self._estado("aguardando")
        if self.voz:
            self.voz.falar("Preciso da sua confirmação.")
        inicio_espera = time.perf_counter()
        try:
            resultado = await asyncio.wait_for(fut, timeout=180)
        except asyncio.TimeoutError:
            resultado = (False, "Sem resposta do usuário em 3 minutos.", False)
        finally:
            self._permissoes.pop(id_, None)
            self._espera_permissao += time.perf_counter() - inicio_espera
        permitir, motivo = resultado[0], resultado[1]
        if permitir and len(resultado) > 2 and resultado[2]:
            self._sempre_permitidas.add(ferramenta)
        self._emitir({"tipo": "permissao_resolvida", "id": id_, "permitido": permitir})
        self._estado("pensando")
        return permitir, motivo

    def _ao_usar_ferramenta(self, ferramenta: str, entrada: dict[str, Any]) -> None:
        titulo, detalhe = descrever_atividade(ferramenta, entrada)
        self._emitir({"tipo": "ferramenta", "titulo": titulo, "detalhe": detalhe, "ferramenta": ferramenta})

    def _emitir_sessao(self) -> None:
        self._emitir({
            "tipo": "sessao",
            "retomada": self.cerebro.retomada,
            "historico": [list(f) for f in self.cerebro.historico()],
            "memoria": len(self.cerebro.memoria.fatos()),
            "contas": self.cerebro.contas.status(),
            "cerebro": len(self.cerebro.projetos.projetos) if self.cerebro.projetos else 0,
        })

    # ---------- interno (turno) ----------
    async def _responder(self, texto: str) -> None:
        self._estado("pensando")
        fatiador = FatiadorDeFrases()
        t0 = time.perf_counter()
        self._espera_permissao = 0.0
        primeira: float | None = None
        try:
            async for pedaco in self.cerebro.perguntar(texto):
                if self._interrompido:
                    continue  # esvazia o stream até o fim do turno
                self._emitir({"tipo": "delta", "texto": pedaco})
                for frase in fatiador.alimentar(pedaco):
                    if primeira is None:
                        primeira = time.perf_counter() - t0 - self._espera_permissao
                    self._falar(frase)
            if not self._interrompido:
                for frase in fatiador.finalizar():
                    if primeira is None:
                        primeira = time.perf_counter() - t0 - self._espera_permissao
                    self._falar(frase)
        except Exception as erro:  # mantém a UI viva se o Claude falhar
            self._emitir({"tipo": "aviso", "texto": f"Falha ao falar com o Claude: {erro}"})
        self._emitir({
            "tipo": "fim",
            "primeira_frase_s": round(primeira, 2) if primeira is not None else None,
            "custo_usd": self.cerebro.ultimo_custo_usd,
        })
        if self.voz and not self._interrompido:
            await asyncio.to_thread(self.voz.aguardar)
        self._estado("ocioso")

    def _falar(self, frase: str) -> None:
        if self.voz:
            self.voz.falar(frase)

    def _estado(self, valor: str) -> None:
        self._emitir({"tipo": "estado", "valor": valor})

    def _ao_falar_thread(self, env: list[float], fps: int) -> None:
        """Chamado na thread de áudio: repassa o evento para o loop asyncio."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._emitir, {"tipo": "estado", "valor": "falando"})
            self._loop.call_soon_threadsafe(self._emitir, {"tipo": "fala", "envelope": env, "fps": fps})


def descrever_acao(ferramenta: str, entrada: dict[str, Any]) -> tuple[str, str]:
    """Texto do cartão de confirmação: o que o Vox quer fazer, em linguagem simples."""
    caminho = entrada.get("file_path") or entrada.get("path") or ""
    if ferramenta == "Bash":
        return "Executar um comando", str(entrada.get("command", "")).strip()
    if ferramenta == "Write":
        return "Criar ou substituir um arquivo", caminho
    if ferramenta == "Edit":
        return "Alterar um arquivo", caminho
    if ferramenta in ("WebFetch",):
        return "Abrir uma página da web", str(entrada.get("url", ""))
    if ferramenta in ("mcp__vox__email_enviar", "mcp__vox__email_rascunho"):
        acao = "Enviar um e-mail" if ferramenta.endswith("enviar") else "Criar um rascunho de e-mail"
        linhas = []
        if entrada.get("responder_a"):
            linhas.append(f"Resposta ao e-mail {entrada['responder_a']}")
        else:
            linhas.append(f"Conta: {entrada.get('conta', '')}")
        linhas += [f"Para: {entrada.get('para', '')}", f"Assunto: {entrada.get('assunto', '')}", "",
                   str(entrada.get("corpo", ""))]
        return acao, "\n".join(linhas)
    if ferramenta == "mcp__vox__email_organizar":
        ids = entrada.get("ids") or []
        acao = "Arquivar" if entrada.get("acao") == "arquivar" else "Mover para o spam"
        titulo = f"{acao} {len(ids)} e-mail{'s' if len(ids) != 1 else ''}"
        return titulo, str(entrada.get("resumo") or "\n".join(ids))
    if ferramenta == "mcp__vox__agenda_criar":
        linhas = [f"Conta: {entrada.get('conta', '')}", f"Título: {entrada.get('titulo', '')}",
                  f"Início: {entrada.get('inicio', '')}", f"Fim: {entrada.get('fim', '')}"]
        if entrada.get("local"):
            linhas.append(f"Local: {entrada['local']}")
        return "Criar um evento na agenda", "\n".join(linhas)
    if ferramenta.startswith("mcp__"):
        _, servidor, nome = (ferramenta.split("__") + ["", ""])[:3]
        return f"Usar {nome} ({servidor})", _resumir(entrada)
    return f"Usar a ferramenta {ferramenta}", _resumir(entrada)


def _resumir(entrada: dict[str, Any], limite: int = 300) -> str:
    texto = ", ".join(f"{k}: {v}" for k, v in entrada.items())
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def descrever_atividade(ferramenta: str, entrada: dict[str, Any]) -> tuple[str, str]:
    """Linha de atividade mostrada na tela para toda ferramenta usada."""
    caminho = entrada.get("file_path") or entrada.get("path") or ""
    mapa = {
        "Bash": ("Comando", str(entrada.get("command", "")).strip()),
        "Write": ("Criando arquivo", caminho),
        "Edit": ("Alterando arquivo", caminho),
        "Read": ("Lendo arquivo", caminho),
        "Glob": ("Procurando arquivos", str(entrada.get("pattern", ""))),
        "Grep": ("Procurando texto", str(entrada.get("pattern", ""))),
        "WebSearch": ("Buscando na web", str(entrada.get("query", ""))),
        "WebFetch": ("Abrindo página", str(entrada.get("url", ""))),
        "mcp__vox__lembrar": ("Guardando na memória", str(entrada.get("fato", ""))),
        "mcp__vox__entregar": ("Entregando arquivo", str(entrada.get("titulo") or entrada.get("caminho", ""))),
        "mcp__vox__cerebro_listar": ("Consultando o cérebro", str(entrada.get("status") or entrada.get("area") or "")),
        "mcp__vox__cerebro_projeto": ("Abrindo projeto", str(entrada.get("nome", ""))),
        "mcp__vox__cerebro_buscar": ("Buscando no cérebro", str(entrada.get("texto", ""))),
        "mcp__vox__cerebro_atualizar": ("Atualizando projeto", str(entrada.get("nome", ""))),
        "Skill": ("Usando a skill", str(entrada.get("skill") or entrada.get("command") or entrada.get("name") or "")),
        "mcp__vox__esquecer": ("Removendo da memória", str(entrada.get("trecho", ""))),
        "mcp__vox__agenda_listar": ("Consultando a agenda", str(entrada.get("dia", "hoje"))),
        "mcp__vox__agenda_criar": ("Criando evento", str(entrada.get("titulo", ""))),
        "mcp__vox__email_listar": ("Consultando e-mails", str(entrada.get("consulta", "")) or
                                   ("não lidos" if entrada.get("apenas_nao_lidos") else "caixa de entrada")),
        "mcp__vox__email_ler": ("Lendo e-mail", ""),
        "mcp__vox__email_marcar_lido": ("Marcando como " + ("lido" if entrada.get("lido", True) is not False else "não lido"),
                                        f"{len(entrada.get('ids') or [])} e-mail(s)"),
        "mcp__vox__email_organizar": ("Arquivando" if entrada.get("acao") == "arquivar" else "Movendo para o spam",
                                      f"{len(entrada.get('ids') or [])} e-mail(s)"),
        "mcp__vox__email_rascunho": ("Criando rascunho", f"para {entrada.get('para', '')}"),
        "mcp__vox__email_enviar": ("Enviando e-mail", f"para {entrada.get('para', '')}"),
    }
    if ferramenta in mapa:
        return mapa[ferramenta]
    return descrever_acao(ferramenta, entrada)
