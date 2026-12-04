"""Registro central de ferramentas e política de permissões."""

import asyncio

import pytest

import vox.brain.ferramentas  # noqa: F401  (registram suas ferramentas)
import vox.contas.ferramentas  # noqa: F401
import vox.entregas  # noqa: F401
import vox.memoria  # noqa: F401
from vox.cerebro import Cerebro
from vox.config import carregar
from vox.registro import REGISTRO, Politica, descrever_acao, obter


def test_toda_ferramenta_do_vox_esta_no_registro():
    for nome in ["Bash", "Write", "Edit", "Read", "WebSearch", "Skill", "mcp__vox__lembrar",
                 "mcp__vox__entregar", "mcp__vox__cerebro_atualizar", "mcp__vox__email_enviar",
                 "mcp__vox__agenda_criar", "mcp__vox__email_marcar_lido"]:
        assert nome in REGISTRO, nome


def test_politica_padrao_vem_do_risco():
    p = Politica()
    assert p.decidir("Read") == "sempre"                       # leitura
    assert p.decidir("Write") == "perguntar"                   # escrita
    assert p.decidir("mcp__vox__email_enviar") == "perguntar"  # envio
    assert p.decidir("Bash") == "perguntar"                    # execução
    assert p.decidir("mcp__vox__lembrar") == "sempre"          # escrita com padrão explícito
    assert p.decidir("mcp__outro__apagar_tudo") == "perguntar"  # fora do registro = execução
    assert obter("mcp__outro__apagar_tudo").risco == "execucao"


def test_config_sobrescreve_por_nome_curto_ou_completo():
    p = Politica.do_config({"Bash": "nunca", "email_marcar_lido": "perguntar", "WebFetch": "Perguntar"})
    assert p.decidir("Bash") == "nunca"
    assert p.decidir("mcp__vox__email_marcar_lido") == "perguntar"
    assert p.decidir("WebFetch") == "perguntar"
    assert p.bloqueadas(["Bash", "Read"]) == ["Bash"]
    assert p.livres(["Bash", "Read", "WebFetch"]) == ["Read"]
    with pytest.raises(ValueError):
        Politica.do_config({"Bash": "talvez"})


def test_liberar_envio_ou_execucao_gera_aviso_e_legado_ainda_vale():
    p = Politica.do_config({"email_enviar": "sempre"}, legado_sem_confirmacao=["WebFetch"])
    assert p.decidir("mcp__vox__email_enviar") == "sempre" and p.avisos
    assert p.decidir("WebFetch") == "sempre"


def test_cartao_vem_do_registro():
    titulo, detalhe = descrever_acao("mcp__vox__email_enviar", {"conta": "google", "para": "a@b.c",
                                                               "assunto": "Oi", "corpo": "Texto"})
    assert titulo == "Enviar um e-mail" and "Para: a@b.c" in detalhe
    assert obter("mcp__vox__email_enviar").sempre_na_conversa is False


def test_config_local_por_cima_do_padrao(tmp_path):
    (tmp_path / "config.toml").write_text('[claude]\nmodelo = "sonnet"\n[permissoes]\nWebFetch = "perguntar"\n',
                                          encoding="utf-8")
    (tmp_path / "config.local.toml").write_text('[permissoes]\nBash = "nunca"\n[stt]\ndispositivo = "cpu"\n',
                                                encoding="utf-8")
    cfg = carregar(tmp_path / "config.toml")
    assert cfg.claude.modelo == "sonnet" and cfg.stt.dispositivo == "cpu"
    assert cfg.permissoes == {"WebFetch": "perguntar", "Bash": "nunca"}


def test_hook_respeita_nunca_e_sempre(tmp_path):
    (tmp_path / "config.toml").write_text('[claude]\nferramentas = ["Read", "Write", "Edit", "Bash"]\n'
                                          '[permissoes]\nBash = "nunca"\nWrite = "sempre"\n', encoding="utf-8")
    cfg = carregar(tmp_path / "config.toml")
    perguntas = []

    async def decidir(ferramenta, entrada):
        perguntas.append(ferramenta)
        return True, ""

    c = Cerebro(cfg, pedir_permissao=decidir)
    negado = asyncio.run(c._hook_pre_ferramenta({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}, "t1", None))
    assert negado["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert asyncio.run(c._hook_pre_ferramenta({"tool_name": "Write", "tool_input": {}}, "t2", None)) == {}
    asyncio.run(c._hook_pre_ferramenta({"tool_name": "Edit", "tool_input": {}}, "t3", None))
    assert perguntas == ["Edit"]
    opcoes = c._opcoes(None)
    assert "Bash" in opcoes.disallowed_tools and "Write" in opcoes.allowed_tools
    assert "mcp__vox__lembrar" in opcoes.allowed_tools and "Edit" not in opcoes.allowed_tools


def test_config_com_erro_avisa_em_vez_de_quebrar(tmp_path, capsys):
    (tmp_path / "config.toml").write_text('[automacoes]\nrotina_manha = "07:30"\nnome = "Banco"\n'
                                          'remetentes = ["@inter.co"]\n[stt]\ninexistente = 1\n', encoding="utf-8")
    cfg = carregar(tmp_path / "config.toml")
    assert cfg.automacoes.rotina_manha == "07:30" and cfg.automacoes.email == []
    saida = capsys.readouterr().out
    assert "[[automacoes.email]]" in saida and "[stt] inexistente ignorado" in saida
