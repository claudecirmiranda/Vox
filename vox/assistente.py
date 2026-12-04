"""Orquestra um turno de conversa e publica eventos para a interface.

A interface gráfica não fala com o Claude, o Whisper ou o Piper diretamente:
ela só recebe eventos (dicts) e envia comandos. Isso mantém a UI trocável
(hoje pywebview, amanhã Tauri) sem mexer no núcleo.

Eventos emitidos:
    {"tipo": "estado",  "valor": "ocioso" | "ouvindo" | "pensando" | "falando"}
    {"tipo": "usuario", "texto": str}
    {"tipo": "delta",   "texto": str}               # pedaço da resposta (streaming)
    {"tipo": "fala",    "envelope": [float], "fps": int, "texto": str, "duracao": float}   # frase começando a tocar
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

from . import registro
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
        self.cerebro.quadro.ao_mudar = self.emitir_quadro
        self.cerebro.projetos.ao_mudar = lambda: self._emitir(
            {"tipo": "projetos", "nomes": [p.nome for p in self.cerebro.projetos.projetos]})
        self.cerebro.ao_mostrar_noticias = lambda categoria="": self.emitir_noticias(abrir=True, categoria=categoria)
        from .anexos import Anexos

        self.anexos = Anexos(cfg.caminho(cfg.claude.workspace))
        self._permissoes: dict[str, asyncio.Future] = {}
        self._sempre_permitidas: set[str] = set()
        self.voz = None
        self.mic = None
        self.transcritor = None
        self._turno = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._interrompido = False
        self._espera_permissao = 0.0   # tempo gasto esperando o usuário confirmar
        self.escuta = None             # escuta contínua (wake word), se [ativacao] modo = "palavra"
        self._transcritor_rapido = None
        self._esperando_comando = False
        self._prazo_comando: asyncio.TimerHandle | None = None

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
        if self.mic and self.cfg.ativacao.modo == "palavra":
            await self._iniciar_escuta()
        self._emitir_sessao()
        self.emitir_uso()
        self._estado("ocioso")

    async def encerrar(self) -> None:
        if self.escuta:
            self.escuta.parar()
        await self.cerebro.encerrar()

    # ---------- escuta contínua (wake word e barge-in) ----------
    async def _iniciar_escuta(self) -> None:
        from .config import SttCfg
        from .escuta import Escuta
        from .ouvido import Transcritor

        a = self.cfg.ativacao
        self._transcritor_rapido = await asyncio.to_thread(
            Transcritor, SttCfg(modelo=a.modelo, idioma=self.cfg.stt.idioma, dispositivo=self.cfg.stt.dispositivo))
        self.escuta = Escuta(self.mic, self._segmento_da_escuta,
                             self._inicio_de_fala if a.interromper == "voz" else None)
        self.escuta.iniciar()
        print(f"[vox] Escuta contínua ligada: diga \"{self.cfg.nome}\" para chamar.")

    @property
    def ocupado(self) -> bool:
        """Gerando ou falando uma resposta."""
        return self._turno.locked()

    def _segmento_da_escuta(self, audio) -> None:
        """Roda na thread da escuta: reconhece o nome e decide o que fazer."""
        from .escuta import decidir

        dica = f"{self.cfg.nome}."
        rapido = self._transcritor_rapido.transcrever(audio, dica=dica, so_fala=True) if not self._esperando_comando else ""
        completo = lambda: self.transcritor.transcrever(audio, dica=dica)   # noqa: E731
        decisao = decidir(rapido, completo, self.cfg.ativacao, falando=self.ocupado,
                          esperando_comando=self._esperando_comando)
        if decisao.acao != "ignorar" and self._loop:
            asyncio.run_coroutine_threadsafe(self._executar(decisao), self._loop)

    def _inicio_de_fala(self) -> None:
        """Barge-in por voz (com fone): começou a falar enquanto o Vox respondia."""
        if self.ocupado and self._loop:
            async def interromper():
                await self.parar()
                self._aguardar_comando()
            asyncio.run_coroutine_threadsafe(interromper(), self._loop)

    def _aguardar_comando(self) -> None:
        self._esperando_comando = True
        self._estado("ouvindo")
        if self._prazo_comando:
            self._prazo_comando.cancel()
        self._prazo_comando = asyncio.get_running_loop().call_later(
            self.cfg.ativacao.espera_comando_s, self._desistir_do_comando)

    def _desistir_do_comando(self) -> None:
        if self._esperando_comando and not self.ocupado:
            self._esperando_comando = False
            self._estado("ocioso")

    async def _executar(self, decisao) -> None:
        if decisao.acao.startswith("interromper"):
            await self.parar()
            async with self._turno:      # espera a resposta interrompida terminar de sair
                pass
        if decisao.acao in ("esperar_comando", "interromper_e_esperar"):
            self._aguardar_comando()
            return
        if decisao.acao in ("comando", "interromper_e_comando"):
            self._esperando_comando = False
            if self._prazo_comando:
                self._prazo_comando.cancel()
            await self.perguntar(decisao.comando)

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

    async def perguntar_com_anexos(self, texto: str, anexos: list[str], projeto: str = "") -> None:
        from .anexos import mensagem_com_anexos

        pasta, nome_projeto = None, ""
        if projeto:
            p = self.cerebro.projetos.projeto(projeto)
            if not p:
                self._emitir({"tipo": "aviso", "texto": f"Projeto não encontrado: {projeto}"})
                return
            pasta, nome_projeto = self.cerebro.projetos.pasta / p.pasta_relativa, p.nome
        try:
            prontos = await asyncio.to_thread(self.anexos.preparar, anexos, pasta)
        except (ValueError, OSError) as erro:
            self._emitir({"tipo": "aviso", "texto": f"Não foi possível usar o anexo: {erro}"})
            return
        nomes = ", ".join(a["arquivo"].rsplit("/", 1)[-1] for a in prontos)
        exibir = (texto.strip() + "\n" if texto.strip() else "") + f"📎 {nomes}" + (f" · {nome_projeto}" if nome_projeto else "")
        await self.perguntar(mensagem_com_anexos(texto, prontos, nome_projeto), exibir=exibir)

    async def rotina(self, nome: str) -> None:
        if nome not in ROTINAS:
            self._emitir({"tipo": "aviso", "texto": f"Rotina desconhecida: {nome}"})
            return
        tem_contas = bool(self.cerebro.contas.conectadas())
        tem_cerebro = bool(self.cerebro.projetos.projetos) or bool(self.cerebro.quadro.listar())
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
        if nome == "bom_dia" and self.cerebro.quadro.listar():
            pedido += (" Use quadro_listar com 'ate' daqui a sete dias e diga as tarefas vencidas e as que "
                       "vencem esta semana, começando pelas mais urgentes.")
        await self.perguntar(pedido, exibir=rotulo)

    async def ouvir(self) -> None:
        if not self.mic:
            self._emitir({"tipo": "aviso", "texto": "O microfone está desligado nesta sessão."})
            return
        if self.escuta and self.escuta.ativa:
            # o microfone já está aberto: a próxima fala vira comando, sem precisar dizer o nome
            if self.ocupado:
                await self.parar()
            self._aguardar_comando()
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

    async def aviso_automacao(self, titulo: str, texto: str, falar: bool = True) -> None:
        """Aviso do serviço de automações: aparece na tela e, se der, é falado."""
        self._emitir({"tipo": "automacao", "titulo": titulo, "texto": texto})
        if not (falar and self.voz) or self.ocupado:
            return     # sem voz, ou o Vox está no meio de outra resposta: fica só o aviso
        async with self._turno:
            self._interrompido = False
            fatiador = FatiadorDeFrases()
            for frase in fatiador.alimentar(texto + " ") + fatiador.finalizar():
                self._falar(frase)
            await asyncio.to_thread(self.voz.aguardar)
            self._estado("ocioso")

    def emitir_noticias(self, abrir: bool = False, categoria: str = "") -> None:
        self._emitir({"tipo": "noticias", "abrir": abrir, "categoria": categoria,
                      **self.cerebro.noticias.para_painel()})

    async def mostrar_noticias(self, forcar: bool = False) -> None:
        """Abre o mosaico sem passar pelo Claude (não gasta o plano)."""
        self._emitir({"tipo": "noticias_carregando"})
        await self.cerebro.noticias.atualizar(forcar)
        self.emitir_noticias(abrir=True)

    async def resumir_noticia(self, id_: str) -> None:
        n = self.cerebro.noticias.item(id_)
        if not n:
            self._emitir({"tipo": "aviso", "texto": "Notícia não encontrada; atualize o mosaico."})
            return
        await self.perguntar(
            f"Use noticias_ler com o id {n.id} e me dê um resumo falado da notícia \"{n.titulo}\" ({n.fonte}): "
            "3 a 5 frases, com suas palavras, e por que importa. Não leia o texto original.",
            exibir=f"Resumir: {n.titulo}")

    def abrir_noticia(self, id_: str) -> None:
        import webbrowser

        n = self.cerebro.noticias.item(id_)
        if n and n.link.startswith(("http://", "https://")):   # só links que vieram dos feeds
            webbrowser.open(n.link)

    def emitir_quadro(self) -> None:
        self._emitir({"tipo": "quadro", **self.cerebro.quadro.para_painel()})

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
        info = registro.obter(ferramenta)
        self._emitir({"tipo": "permissao", "id": id_, "titulo": titulo, "detalhe": detalhe,
                      "ferramenta": ferramenta, "risco": info.risco,
                      "risco_rotulo": registro.ROTULO_RISCO[info.risco],
                      "sempre_na_conversa": info.sempre_na_conversa})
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
        if permitir and len(resultado) > 2 and resultado[2] and registro.obter(ferramenta).sempre_na_conversa:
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
            "ativacao": self.cfg.ativacao.modo if self.escuta else "botao",
            "nome": self.cfg.nome,
            "cerebro": (len(self.cerebro.projetos.projetos) if self.cerebro.projetos else 0) or len(self.cerebro.quadro.listar()),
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

    def _ao_falar_thread(self, env: list[float], fps: int, frase: str = "", duracao: float = 0.0) -> None:
        """Chamado na thread de áudio quando uma frase começa a tocar: legenda e orbe sincronizados."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._emitir, {"tipo": "estado", "valor": "falando"})
            self._loop.call_soon_threadsafe(self._emitir, {"tipo": "fala", "envelope": env, "fps": fps,
                                                           "texto": frase, "duracao": round(duracao, 3)})


def descrever_acao(ferramenta: str, entrada: dict[str, Any]) -> tuple[str, str]:
    """Texto do cartão de confirmação (vem do registro de ferramentas)."""
    return registro.descrever_acao(ferramenta, entrada)


def descrever_atividade(ferramenta: str, entrada: dict[str, Any]) -> tuple[str, str]:
    """Linha de atividade mostrada na tela para toda ferramenta usada (vem do registro)."""
    return registro.descrever_atividade(ferramenta, entrada)

