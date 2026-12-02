"""Testa o cérebro sem chamar o Claude (cliente falso)."""

import asyncio
import types

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny, RateLimitEvent, ResultMessage, StreamEvent
from claude_agent_sdk.types import RateLimitInfo

from vox.cerebro import Cerebro, _texto_da_mensagem
from vox.config import Config


def _cfg(tmp_path):
    return Config(raiz=tmp_path)


def _delta(texto):
    return StreamEvent(
        uuid="u", session_id="s", parent_tool_use_id=None,
        event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": texto}},
    )


def _ev(tipo, **campos):
    return StreamEvent(uuid="u", session_id="s", parent_tool_use_id=None, event={"type": tipo, **campos})


def _chamada(entrada, cache, saida):
    """Os três eventos de uma chamada à API, como o streaming entrega."""
    return [_ev("message_start", message={"usage": {"input_tokens": entrada, "cache_read_input_tokens": cache,
                                                    "cache_creation_input_tokens": 0, "output_tokens": 1}}),
            _ev("message_delta", usage={"output_tokens": saida, "server_tool_use": {"web_search_requests": 1}}),
            _ev("message_stop")]


def _resultado(sessao="sess-1", custo=0.0012):
    return ResultMessage(
        subtype="success", duration_ms=900, duration_api_ms=800, is_error=False, num_turns=1,
        session_id=sessao, total_cost_usd=custo,
        model_usage={"claude-sonnet": {"inputTokens": 120, "outputTokens": 40, "cacheReadInputTokens": 1000,
                                       "cacheCreationInputTokens": 0, "webSearchRequests": 1, "costUSD": custo}},
    )


class ClienteFalso:
    def __init__(self, mensagens):
        self.mensagens = mensagens
        self.enviado = None

    async def query(self, texto):
        self.enviado = texto

    async def receive_response(self):
        for m in self.mensagens:
            yield m


def test_perguntar_entrega_deltas_e_registra_uso_e_sessao(tmp_path):
    limite = RateLimitEvent(uuid="r", session_id="sess-1", rate_limit_info=RateLimitInfo(
        status="allowed", resets_at=9_999_999_999, rate_limit_type="five_hour", utilization=0.23))
    cerebro = Cerebro(_cfg(tmp_path))
    cerebro.uso.iniciar_conexao(nova=True)
    avisos = []
    cerebro.ao_atualizar_uso = lambda: avisos.append(1)
    cerebro._cliente = ClienteFalso([*_chamada(120, 1000, 40), _delta("Olá, "), _delta("tudo bem?"),
                                     limite, _resultado(custo=0.0012)])

    async def coletar():
        return [p async for p in cerebro.perguntar("oi")]

    assert "".join(asyncio.run(coletar())).strip() == "Olá, tudo bem?"
    assert cerebro.memoria.ultima_sessao() == "sess-1"      # salva para retomar depois
    resumo = cerebro.uso.resumo()
    assert resumo["sessao"]["respostas"] == 1
    assert resumo["sessao"]["tokens_entrada"] == 1120 and resumo["sessao"]["tokens_saida"] == 40
    assert resumo["sessao"]["buscas_web"] == 1
    assert resumo["limites"][0]["utilizacao"] == 0.23
    assert len(avisos) == 2


def test_custo_e_a_diferenca_dos_totais_acumulados(tmp_path):
    """O ResultMessage traz o total ACUMULADO da conexão: somar inflaria o uso (bug da v0.4.0)."""
    cerebro = Cerebro(_cfg(tmp_path))
    cerebro.uso.iniciar_conexao(nova=True)

    async def turno(total, entrada):
        cerebro._cliente = ClienteFalso([*_chamada(entrada, 0, 10), _delta("ok."), _resultado(custo=total)])
        return [p async for p in cerebro.perguntar("x")]

    for total in (0.010, 0.025, 0.045):
        asyncio.run(turno(total, 100))
    hoje = cerebro.uso.resumo()["hoje"]
    assert hoje["custo_equivalente_usd"] == 0.045          # e não 0,080
    assert hoje["tokens_entrada"] == 300 and not hoje["custo_parcial"]


def test_sessao_retomada_nao_inventa_custo(tmp_path):
    cerebro = Cerebro(_cfg(tmp_path))
    cerebro.uso.iniciar_conexao(nova=False)                # total inicial desconhecido
    cerebro._cliente = ClienteFalso([*_chamada(50, 0, 5), _resultado(custo=0.9)])

    async def coletar():
        return [p async for p in cerebro.perguntar("x")]

    asyncio.run(coletar())
    hoje = cerebro.uso.resumo()["hoje"]
    assert hoje["custo_equivalente_usd"] == 0 and hoje["custo_parcial"] is True


def test_hook_mostra_atividade_e_pede_confirmacao_ate_para_leitura(tmp_path):
    pedidos, atividades = [], []

    async def decidir(ferramenta, entrada):
        pedidos.append((ferramenta, entrada))
        return True, ""

    cerebro = Cerebro(_cfg(tmp_path), pedir_permissao=decidir)
    cerebro.ao_usar_ferramenta = lambda f, e: atividades.append(f)

    livre = asyncio.run(cerebro._hook_pre_ferramenta(
        {"tool_name": "WebSearch", "tool_input": {"query": "clima"}}, "t1", None))
    assert livre == {} and not pedidos                     # livre: não pergunta
    # `date` é só leitura: o Claude Code aprovaria sozinho, o hook pergunta mesmo assim
    r = asyncio.run(cerebro._hook_pre_ferramenta(
        {"tool_name": "Bash", "tool_input": {"command": "date"}}, "t2", None))
    assert r["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert pedidos == [("Bash", {"command": "date"})]
    assert atividades == ["WebSearch", "Bash"]
    # se o CLI ainda consultar o callback, não aparece um segundo cartão
    ctx = types.SimpleNamespace(tool_use_id="t2")
    assert isinstance(asyncio.run(cerebro._can_use_tool("Bash", {}, ctx)), PermissionResultAllow)
    assert len(pedidos) == 1


def test_hook_sem_interface_nega(tmp_path):
    cerebro = Cerebro(_cfg(tmp_path))
    r = asyncio.run(cerebro._hook_pre_ferramenta({"tool_name": "Write", "tool_input": {}}, "t", None))
    assert r["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_opcoes_retomam_sessao_e_separam_permissoes(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.claude.ferramentas = ["WebSearch", "Read", "Bash"]
    cfg.claude.sem_confirmacao = ["WebSearch", "Read"]
    cerebro = Cerebro(cfg)
    cerebro.memoria.lembrar("Prefere respostas curtas")
    opcoes = cerebro._opcoes("sess-anterior")
    assert opcoes.resume == "sess-anterior"
    assert "Bash" in opcoes.tools and "Bash" not in opcoes.allowed_tools
    assert "mcp__vox__lembrar" in opcoes.allowed_tools
    assert "Prefere respostas curtas" in opcoes.system_prompt
    assert "vox" in opcoes.mcp_servers
    assert "PreToolUse" in opcoes.hooks


def test_sem_interface_acoes_sao_negadas(tmp_path):
    cerebro = Cerebro(_cfg(tmp_path))
    r = asyncio.run(cerebro._can_use_tool("Bash", {"command": "dir"}, None))
    assert isinstance(r, PermissionResultDeny)


def test_permissao_repassa_a_decisao(tmp_path):
    async def sim(_f, _e):
        return True, ""

    cerebro = Cerebro(_cfg(tmp_path), pedir_permissao=sim)
    assert isinstance(asyncio.run(cerebro._can_use_tool("Bash", {}, None)), PermissionResultAllow)


def test_texto_da_mensagem_ignora_ferramentas():
    msg = {"role": "assistant", "content": [
        {"type": "text", "text": "Vou verificar."},
        {"type": "tool_use", "name": "WebSearch", "input": {}},
        {"type": "text", "text": "Pronto."}]}
    assert _texto_da_mensagem(msg) == "Vou verificar. Pronto."
    assert _texto_da_mensagem({"role": "user", "content": [{"type": "tool_result", "content": "x"}]}) == ""
