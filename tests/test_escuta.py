"""Wake word e barge-in: decisões sem microfone."""

import asyncio

import numpy as np

from vox.config import AtivacaoCfg, Config
from vox.escuta import decidir, remover_palavra, tem_palavra

CFG = AtivacaoCfg()


def _completo(texto):
    return lambda: texto


def test_reconhece_o_nome_no_comeco():
    assert tem_palavra("Vox, que horas são?", CFG.palavras)
    assert tem_palavra("Ei Vox", CFG.palavras)
    assert tem_palavra("Vóx.", CFG.palavras)
    assert not tem_palavra("A caixa de som está boa e o vox no fim", CFG.palavras)   # longe do começo
    assert not tem_palavra("Que horas são?", CFG.palavras)


def test_remove_nome_e_vocativo():
    assert remover_palavra("Ei, Vox, que horas são?", CFG.palavras) == "que horas são?"
    assert remover_palavra("Vox.", CFG.palavras) == ""
    assert remover_palavra("Vox, o que vence esta semana?", CFG.palavras) == "o que vence esta semana?"
    assert remover_palavra("Bom dia, Vox.", CFG.palavras) == "Bom dia"
    assert remover_palavra("Vox, vox, vox.", CFG.palavras) == ""


def test_decisoes_ocioso():
    assert decidir("Que horas são?", _completo("x"), CFG, False, False).acao == "ignorar"
    assert decidir("Vox.", _completo("Vox."), CFG, False, False).acao == "esperar_comando"
    d = decidir("Vox, que horas", _completo("Vox, que horas são?"), CFG, False, False)
    assert (d.acao, d.comando) == ("comando", "que horas são?")
    d = decidir("", _completo("Que horas são?"), CFG, False, True)        # já esperando: tudo é comando
    assert (d.acao, d.comando) == ("comando", "Que horas são?")


def test_decisoes_enquanto_fala():
    assert decidir("Então o projeto", _completo("x"), CFG, True, False).acao == "ignorar"   # eco da própria voz
    assert decidir("Vox", _completo("Vox!"), CFG, True, False).acao == "interromper_e_esperar"
    d = decidir("Vox, para", _completo("Vox, para com isso"), CFG, True, False)
    assert (d.acao, d.comando) == ("interromper_e_comando", "para com isso")
    nao = AtivacaoCfg(interromper="nao")
    assert decidir("Vox", _completo("Vox"), nao, True, False).acao == "ignorar"


def test_completo_so_quando_precisa():
    chamadas = []
    decidir("Bom dia", lambda: chamadas.append(1) or "", CFG, False, False)
    assert chamadas == []


def test_assistente_executa_comando_e_espera(tmp_path, monkeypatch):
    from vox.assistente import Assistente
    from vox.escuta import Decisao

    eventos, perguntas = [], []
    a = Assistente(Config(raiz=tmp_path), eventos.append, usar_voz=False, usar_mic=False)

    async def perguntar(texto, exibir=None):
        perguntas.append(texto)
    monkeypatch.setattr(a, "perguntar", perguntar)

    async def rodar():
        a._loop = asyncio.get_running_loop()
        a.cfg.ativacao.espera_comando_s = 0.05
        await a._executar(Decisao("esperar_comando"))
        assert a._esperando_comando and eventos[-1] == {"tipo": "estado", "valor": "ouvindo"}
        await asyncio.sleep(0.1)
        assert not a._esperando_comando and eventos[-1]["valor"] == "ocioso"   # desistiu sem comando
        await a._executar(Decisao("comando", "que horas são?"))
        assert perguntas == ["que horas são?"]

    asyncio.run(rodar())
