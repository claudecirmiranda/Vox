"""Cérebro do assistente: uma sessão persistente do Claude Code via Agent SDK.

Pontos de projeto:
- A sessão é aberta UMA vez (connect) e reaproveitada a cada fala. Abrir o CLI
  a cada pergunta custaria segundos de latência e perderia o contexto.
- include_partial_messages=True entrega o texto token a token, para o TTS
  começar a falar antes da resposta terminar.
- Continuidade: o id da sessão é salvo e, na próxima abertura, a conversa é
  retomada (resume). A memória de longo prazo entra nas instruções.
- Permissões: um hook PreToolUse vê TODA chamada de ferramenta antes de ela
  rodar. Ele avisa a interface (atividade visível) e, para o que estiver fora
  de `sem_confirmacao`, pede confirmação. O hook é necessário porque o Claude
  Code aprova sozinho comandos que considera só de leitura (ex.: `date`, `ls`),
  e esses nunca chegariam ao callback de permissão.
- Autenticação: o SDK usa o login do Claude Code (`claude login`). Se a variável
  ANTHROPIC_API_KEY estiver definida, o CLI passa a cobrar pela API — por isso
  ela é removida do ambiente do processo filho.
"""

from __future__ import annotations

import os
import warnings
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ConversationResetMessage,
    HookMatcher,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    TextBlock,
)

from .brain import Cerebro as CerebroDeProjetos
from .brain.ferramentas import criar_ferramentas as ferramentas_do_cerebro
from .brain.ferramentas import criar_ferramentas_quadro
from .brain.quadro import Quadro
from .config import Config
from .entregas import Entregas
from .contas import Contas
from .contas.ferramentas import criar_ferramentas as ferramentas_de_contas
from .memoria import Memoria
from .registro import ROTULO_RISCO, Politica, obter
from .uso import ContadorDeTurno, MonitorDeUso

# As ferramentas de `sem_confirmacao` são aprovadas antes do callback de
# permissão, de propósito. O SDK avisa disso a cada conexão; aqui é intencional.
try:
    from claude_agent_sdk import CanUseToolShadowedWarning

    warnings.filterwarnings("ignore", category=CanUseToolShadowedWarning)
except ImportError:  # versões antigas do SDK
    pass

# (ferramenta, entrada) -> (permitir?, motivo)
PedirPermissao = Callable[[str, dict[str, Any]], Awaitable[tuple[bool, str]]]


class Cerebro:
    def __init__(self, cfg: Config, pedir_permissao: PedirPermissao | None = None) -> None:
        self.cfg = cfg
        self.pedir_permissao = pedir_permissao
        pasta = cfg.caminho(cfg.memoria.pasta_dados)
        self.memoria = Memoria(pasta)
        self.uso = MonitorDeUso(pasta)
        self.contas = Contas(cfg)
        self.entregas = Entregas(cfg.caminho(cfg.claude.workspace), pasta)
        pasta_cerebro = cfg.caminho(cfg.cerebro.pasta)
        # sempre aberto: sem importação, começa vazio e o usuário cria projetos pelo Vox
        self.projetos = CerebroDeProjetos.abrir(pasta_cerebro)
        self.quadro = Quadro.abrir(pasta_cerebro, self._nome_do_projeto)
        from .noticias import Noticiario

        n = cfg.noticias
        self.noticias = Noticiario(n.fontes, pasta / "noticias.json", n.por_categoria, n.validade_min * 60)
        self.ao_mostrar_noticias = None   # a interface abre o mosaico
        self._cliente: ClaudeSDKClient | None = None
        self.ultimo_custo_usd: float | None = None
        self.sessao_id: str | None = None
        self.retomada = False
        self.ao_atualizar_uso: Callable[[], None] | None = None
        # chamado para toda ferramenta que o Claude vai usar: (nome, entrada)
        self.ao_usar_ferramenta: Callable[[str, dict[str, Any]], None] | None = None
        self._aprovadas: set[str] = set()   # tool_use_ids já confirmados pelo hook
        self._politica: Politica | None = None
        self._servidor_vox_ferramentas: list[Any] | None = None

    def _opcoes(self, retomar: str | None) -> ClaudeAgentOptions:
        if os.environ.pop("ANTHROPIC_API_KEY", None):
            print("[vox] ANTHROPIC_API_KEY ignorada: usando o login do seu plano Claude.")
        ferramentas = list(self.cfg.claude.ferramentas)
        servidor = self._servidor_vox()             # antes da política: define as ferramentas "vox" ativas
        opcoes = dict(
            model=self.cfg.claude.modelo,
            cwd=str(self.cfg.caminho(self.cfg.claude.workspace)),
            setting_sources=["project"],              # carrega workspace/CLAUDE.md (persona)
            tools=ferramentas,                        # ferramentas nativas disponíveis
            allowed_tools=self._livres(),             # aprovadas sem perguntar
            disallowed_tools=self.politica.bloqueadas(self.ferramentas_disponiveis()),  # "nunca"
            mcp_servers={"vox": servidor},
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[self._hook_pre_ferramenta], timeout=240)]},
            can_use_tool=self._can_use_tool,          # rede de segurança, se o CLI ainda perguntar
            include_partial_messages=True,
        )
        contexto = [self.memoria.para_prompt(), self._contexto_contas(), self._contexto_cerebro()]
        contexto = "\n\n".join(c for c in contexto if c)
        if contexto:
            opcoes["system_prompt"] = contexto
        if retomar:
            opcoes["resume"] = retomar
        return ClaudeAgentOptions(**opcoes)

    def _servidor_vox(self) -> Any:
        """Ferramentas próprias do Vox: memória sempre; agenda e e-mail se houver conta conectada."""
        from claude_agent_sdk import create_sdk_mcp_server

        ferramentas = self.memoria.ferramentas() + self.entregas.ferramentas(lambda: self.sessao_id)
        if self.projetos:
            ferramentas += ferramentas_do_cerebro(self.projetos)
        ferramentas += criar_ferramentas_quadro(self.quadro)
        from .noticias import criar_ferramentas as ferramentas_de_noticias

        ferramentas += ferramentas_de_noticias(
            self.noticias, lambda categoria: self.ao_mostrar_noticias and self.ao_mostrar_noticias(categoria))
        if self.contas.conectadas():
            ferramentas += ferramentas_de_contas(self.contas)
        self._servidor_vox_ferramentas = ferramentas
        return create_sdk_mcp_server("vox", tools=ferramentas)

    def _contexto_contas(self) -> str:
        conectadas = self.contas.conectadas()
        if not conectadas:
            return ""
        lista = ", ".join(
            (f"{c.rotulo} ({c.endereco})" if c.endereco else c.rotulo)
            + (" [somente leitura]" if getattr(c, "somente_leitura", False) else "")
            for c in conectadas)
        return (f"Contas de agenda e e-mail conectadas: {lista}. Fuso do usuário: {self.contas.fuso_nome}. "
                "Use as ferramentas agenda_* e email_* para consultar e agir.")

    def _nome_do_projeto(self, nome: str) -> str:
        """Usa o nome oficial do projeto do cérebro quando houver um correspondente."""
        p = self.projetos.projeto(nome) if self.projetos and nome else None
        return p.nome if p else nome.strip()

    def _contexto_cerebro(self) -> str:
        from datetime import date

        dias = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
        hoje = date.today()
        quadro = (f"Hoje é {dias[hoje.weekday()]}, {hoje:%d/%m/%Y}. O usuário tem um quadro de tarefas "
                  f"({len(self.quadro.listar())} abertas); use as ferramentas quadro_* para criar, mover, editar "
                  "e consultar tarefas e prazos.")
        if not self.projetos.projetos:
            return ("O cérebro de projetos está vazio; crie projetos com cerebro_criar quando o usuário pedir. "
                    + quadro)
        contagem: dict[str, int] = {}
        for p in self.projetos.projetos:
            contagem[p.status] = contagem.get(p.status, 0) + 1
        resumo = ", ".join(f"{s}: {n}" for s, n in contagem.items())
        pasta = os.path.relpath(self.projetos.pasta, self.cfg.caminho(self.cfg.claude.workspace)).replace("\\", "/")
        return (f"O usuário tem um cérebro com {len(self.projetos.projetos)} projetos ({resumo}) em {pasta}. "
                "Use as ferramentas cerebro_* para listar, abrir, buscar e atualizar projetos. " + quadro)

    @property
    def politica(self) -> Politica:
        if self._politica is None:
            self._politica = Politica.do_config(self.cfg.permissoes, self.cfg.claude.sem_confirmacao)
            for aviso in self._politica.avisos:
                print(f"[vox] Atenção: {aviso}")
        return self._politica

    def ferramentas_disponiveis(self) -> list[str]:
        """Nativas configuradas + as do servidor "vox" que estão ativas nesta sessão."""
        nomes = list(self.cfg.claude.ferramentas)
        for f in self._servidor_vox_ferramentas or []:
            nomes.append(f"mcp__vox__{f.name}")
        return nomes

    def _livres(self) -> list[str]:
        return self.politica.livres(self.ferramentas_disponiveis())

    async def _hook_pre_ferramenta(self, entrada_hook: dict[str, Any], tool_use_id: str | None, _ctx: Any):
        """Roda antes de cada ferramenta: mostra a atividade e decide se precisa de confirmação."""
        ferramenta = entrada_hook.get("tool_name", "")
        entrada = entrada_hook.get("tool_input") or {}
        if self.ao_usar_ferramenta:
            self.ao_usar_ferramenta(ferramenta, entrada)
        decisao = self.politica.decidir(ferramenta)
        if decisao == "sempre":
            return {}  # segue o fluxo normal, sem perguntar
        if decisao == "nunca":
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": "Ferramenta bloqueada nas permissões do Vox ([permissoes] no config). "
                                            "Diga ao usuário que não pode fazer isso por aqui."}}
        if self.pedir_permissao is None:
            permitir, motivo = False, "Esta ação precisa de confirmação e só pode ser aprovada na interface gráfica."
        else:
            permitir, motivo = await self.pedir_permissao(ferramenta, entrada)
        if permitir and tool_use_id:
            self._aprovadas.add(tool_use_id)
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if permitir else "deny",
            "permissionDecisionReason": "Aprovado pelo usuário." if permitir else (motivo or "O usuário negou esta ação."),
        }}

    async def _can_use_tool(self, ferramenta: str, entrada: dict[str, Any], ctx: Any):
        if getattr(ctx, "tool_use_id", None) in self._aprovadas:
            return PermissionResultAllow()   # o usuário já confirmou no hook
        if self.politica.decidir(ferramenta) == "nunca":
            return PermissionResultDeny(message="Ferramenta bloqueada nas permissões do Vox.")
        if self.pedir_permissao is None:
            return PermissionResultDeny(
                message="Esta ação precisa de confirmação e só pode ser aprovada na interface gráfica.")
        permitir, motivo = await self.pedir_permissao(ferramenta, entrada)
        if permitir:
            return PermissionResultAllow()
        return PermissionResultDeny(message=motivo or "O usuário negou esta ação.")

    async def iniciar(self, nova: bool = False) -> None:
        anterior = None if nova or not self.cfg.memoria.retomar_sessao else self.memoria.ultima_sessao()
        try:
            self._cliente = ClaudeSDKClient(options=self._opcoes(anterior))
            await self._cliente.connect()
            self.retomada = anterior is not None
            self.uso.iniciar_conexao(nova=anterior is None)
        except Exception:
            if not anterior:
                raise
            # a sessão salva pode ter sido apagada: começa uma nova
            print("[vox] Não foi possível retomar a última conversa; começando uma nova.")
            self._cliente = ClaudeSDKClient(options=self._opcoes(None))
            await self._cliente.connect()
            self.retomada = False
            self.uso.iniciar_conexao(nova=True)
        self.sessao_id = anterior
        self.uso.sessao_atual = anterior

    async def nova_conversa(self) -> None:
        await self.encerrar()
        self.memoria.salvar_sessao(None)
        await self.iniciar(nova=True)

    async def encerrar(self) -> None:
        if self._cliente:
            await self._cliente.disconnect()
            self._cliente = None

    async def interromper(self) -> None:
        if self._cliente:
            await self._cliente.interrupt()

    async def perguntar(self, texto: str) -> AsyncIterator[str]:
        """Envia uma fala e devolve o texto da resposta em pedaços (streaming)."""
        assert self._cliente, "chame iniciar() antes"
        await self._cliente.query(texto)
        recebeu_parcial = False
        contador = ContadorDeTurno()
        async for msg in self._cliente.receive_response():
            if isinstance(msg, StreamEvent):
                ev = msg.event or {}
                contador.alimentar(ev)
                if msg.parent_tool_use_id:
                    continue  # texto de subagente não é falado
                if ev.get("type") == "content_block_delta":
                    delta = ev.get("delta", {})
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        recebeu_parcial = True
                        yield delta["text"]
                elif ev.get("type") == "message_stop":
                    # Separa o texto de turnos diferentes (ex.: antes/depois de uma busca).
                    yield " "
            elif isinstance(msg, AssistantMessage) and not recebeu_parcial:
                # Fallback se o streaming parcial não estiver disponível.
                for bloco in msg.content:
                    if isinstance(bloco, TextBlock):
                        yield bloco.text
            elif isinstance(msg, ConversationResetMessage):
                self.uso.reiniciar_conversa()
            elif isinstance(msg, RateLimitEvent):
                self.uso.registrar_limite(msg.rate_limit_info)
                self._avisar_uso()
            elif isinstance(msg, ResultMessage):
                self.ultimo_custo_usd = getattr(msg, "total_cost_usd", None)
                if msg.session_id and msg.session_id != self.sessao_id:
                    self.sessao_id = msg.session_id
                    self.uso.sessao_atual = msg.session_id
                    self.memoria.salvar_sessao(msg.session_id)
                self.uso.registrar_resposta(self.sessao_id, contador.resultado(),
                                            msg.total_cost_usd, msg.duration_ms)
                self._avisar_uso()

    def historico(self, limite: int = 40) -> list[tuple[str, str]]:
        """Falas da sessão retomada, como (papel, texto), para preencher a interface."""
        if not self.sessao_id:
            return []
        try:
            from claude_agent_sdk import get_session_messages

            mensagens = get_session_messages(
                self.sessao_id, directory=str(self.cfg.caminho(self.cfg.claude.workspace)))
        except Exception:
            return []
        falas: list[tuple[str, str]] = []
        for m in mensagens:
            if m.parent_tool_use_id:
                continue  # mensagens internas de subagentes/ferramentas
            texto = _texto_da_mensagem(m.message)
            if texto:
                falas.append((m.type, texto))
        return falas[-limite:]

    def _avisar_uso(self) -> None:
        if self.ao_atualizar_uso:
            self.ao_atualizar_uso()


def _texto_da_mensagem(mensagem: Any) -> str:
    """Extrai só o texto visível de uma mensagem da API (ignora tool_use/tool_result)."""
    if not isinstance(mensagem, dict):
        return ""
    conteudo = mensagem.get("content")
    if isinstance(conteudo, str):
        return conteudo.strip()
    if isinstance(conteudo, list):
        partes = [b.get("text", "") for b in conteudo if isinstance(b, dict) and b.get("type") == "text"]
        return " ".join(p.strip() for p in partes if p.strip())
    return ""
