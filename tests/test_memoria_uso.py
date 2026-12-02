"""Memória de longo prazo e monitor de uso (arquivos locais)."""

import json
import types
from datetime import datetime, timedelta

from vox.memoria import Memoria
from vox.uso import MonitorDeUso


def test_lembrar_esquecer_e_prompt(tmp_path):
    m = Memoria(tmp_path)
    assert m.para_prompt() == ""
    assert m.lembrar("Meu time de futebol é o Atlético") == "Guardado na memória."
    assert m.lembrar("time de futebol é o Atlético") == "Isso já está na memória."
    m.lembrar("Prefere respostas curtas")
    assert len(m.fatos()) == 2
    assert "Prefere respostas curtas" in m.para_prompt()
    assert m.esquecer("futebol").startswith("Removido")
    assert m.esquecer("futebol") == "Não encontrei isso na memória."
    assert [f.split(" (")[0] for f in m.fatos()] == ["Prefere respostas curtas"]
    # o arquivo é legível e editável à mão
    assert (tmp_path / "memoria.md").read_text(encoding="utf-8").startswith("# Memória do Vox")


def test_sessao_salva_e_lida(tmp_path):
    m = Memoria(tmp_path)
    assert m.ultima_sessao() is None
    m.salvar_sessao("abc")
    assert Memoria(tmp_path).ultima_sessao() == "abc"


def _reg(mon, sessao, custo_total, agora, entrada=100, saida=50):
    return mon.registrar_resposta(sessao, {"chamadas": 1, "entrada": entrada, "saida": saida}, custo_total, 900, agora=agora)


def test_resumo_hoje_semana_e_sessao(tmp_path):
    mon = MonitorDeUso(tmp_path)
    mon.iniciar_conexao(nova=True)
    agora = datetime(2026, 11, 27, 15, 0).timestamp()
    ontem = (datetime(2026, 11, 27, 15, 0) - timedelta(days=1)).timestamp()
    antigo = (datetime(2026, 11, 27, 15, 0) - timedelta(days=10)).timestamp()
    # custos acumulados da conexão: 0,01 → 0,03 → 0,06 → 0,10
    _reg(mon, "s1", 0.01, antigo)
    _reg(mon, "s1", 0.03, ontem)
    _reg(mon, "s2", 0.06, agora)
    _reg(mon, "s2", 0.10, agora)
    mon.sessao_atual = "s2"
    r = mon.resumo(agora=agora)
    assert r["hoje"]["respostas"] == 2 and r["hoje"]["custo_equivalente_usd"] == 0.07
    assert r["semana"]["respostas"] == 3
    assert r["sessao"]["tokens_saida"] == 100
    assert [d["respostas"] for d in r["por_dia"]][-2:] == [1, 2]


def test_registros_antigos_inflados_sao_ignorados(tmp_path):
    (tmp_path / "uso.jsonl").write_text(json.dumps({"ts": 1, "sessao": "x", "custo_usd": 1.86, "entrada": 3_000_000,
                                                    "saida": 1, "cache_leitura": 0, "cache_escrita": 0,
                                                    "buscas_web": 0}) + "\n")
    assert MonitorDeUso(tmp_path).resumo()["semana"]["respostas"] == 0


def test_contador_de_turno():
    from vox.uso import ContadorDeTurno

    c = ContadorDeTurno()
    for ev in [{"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 500}}},
               {"type": "message_delta", "usage": {"output_tokens": 30}},
               {"type": "message_stop"},
               {"type": "message_start", "message": {"usage": {"input_tokens": 5, "cache_creation_input_tokens": 70}}},
               {"type": "message_delta", "usage": {"output_tokens": 12}}]:   # interrompida: sem message_stop
        c.alimentar(ev)
    assert c.resultado() == {"chamadas": 2, "entrada": 15, "saida": 42, "cache_leitura": 500,
                             "cache_escrita": 70, "buscas_web": 0}


def test_limites_mantem_ultimo_valor_e_expiram(tmp_path):
    mon = MonitorDeUso(tmp_path)
    info = lambda **k: types.SimpleNamespace(**{"status": "allowed", "rate_limit_type": "five_hour",
                                                "utilization": None, "resets_at": None, **k})
    mon.registrar_limite(info(utilization=0.4, resets_at=2000), agora=1000)
    mon.registrar_limite(info(status="allowed_warning"), agora=1100)   # evento sem percentual
    lim = mon.resumo(agora=1200)["limites"][0]
    assert lim["utilizacao"] == 0.4 and lim["status"] == "allowed_warning"
    # depois do reinício da janela, o valor antigo não vale mais
    assert mon.resumo(agora=2100)["limites"][0]["utilizacao"] is None


def test_linha_corrompida_nao_quebra(tmp_path):
    mon = MonitorDeUso(tmp_path)
    mon.iniciar_conexao(nova=True)
    _reg(mon, "s", 0.01, None)
    with (tmp_path / "uso.jsonl").open("a") as f:
        f.write("{quebrado\n")
    assert mon.resumo()["hoje"]["respostas"] == 1
    json.loads((tmp_path / "uso.jsonl").read_text().splitlines()[0])
