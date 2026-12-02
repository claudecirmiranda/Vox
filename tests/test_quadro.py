"""Quadro de tarefas do cérebro."""

import asyncio
import json
from datetime import date, timedelta

import pytest

from vox.brain.quadro import Quadro, coluna_valida, descrever


def _q(tmp_path):
    return Quadro.abrir(tmp_path, lambda n: "Atlas · Migração" if "atlas" in n.lower() else n)


def test_criar_mover_editar_remover(tmp_path):
    q = _q(tmp_path)
    mudou = []
    q.ao_mudar = lambda: mudou.append(1)
    t = q.adicionar("Revisar escopo", projeto="atlas", prazo="2026-12-04")
    assert t.id == "T1" and t.projeto == "Atlas · Migração" and t.coluna == "A fazer"
    q.adicionar("Montar cronograma")
    assert q.mover("escopo", "fazendo").coluna == "Fazendo"           # por trecho e apelido
    assert q.mover("t2", "concluído").coluna == "Feito"
    assert q.editar("T1", prazo="").prazo == ""
    assert [x.id for x in q.listar()] == ["T1"]                         # feitas ficam de fora
    assert len(q.listar(incluir_feitas=True)) == 2
    q.remover("T2")
    assert len(mudou) == 6   # 2 criações, 2 movimentos, 1 edição, 1 remoção
    # persiste e gera o markdown
    q2 = _q(tmp_path)
    assert [x.titulo for x in q2.tarefas] == ["Revisar escopo"] and q2.proximo == 3
    assert "**T1** Revisar escopo" in (tmp_path / "QUADRO.md").read_text(encoding="utf-8")


def test_prazos_e_erros(tmp_path):
    q = _q(tmp_path)
    hoje = date.today()
    q.adicionar("Atrasada", prazo=(hoje - timedelta(days=1)).isoformat())
    q.adicionar("Hoje", prazo=hoje.isoformat())
    q.adicionar("Mês que vem", prazo=(hoje + timedelta(days=30)).isoformat())
    q.adicionar("Sem prazo")
    assert [t.titulo for t in q.vencendo(7)] == ["Atrasada", "Hoje"]
    painel = q.para_painel()
    situacoes = {t["titulo"]: t["situacao"] for t in painel["tarefas"]}
    assert situacoes["Atrasada"] == "vencida" and situacoes["Hoje"] == "hoje" and situacoes["Sem prazo"] == "sem"
    assert "(vencida)" in descrever(q.tarefa("Atrasada"))
    with pytest.raises(ValueError):
        q.adicionar("x", prazo="sexta")
    with pytest.raises(ValueError):
        coluna_valida("talvez")
    q.adicionar("Revisar proposta A")
    q.adicionar("Revisar proposta B")
    with pytest.raises(ValueError, match="Mais de uma"):
        q.tarefa("revisar proposta")


def test_painel_recebe_quadro_e_comandos(tmp_path):
    import aiohttp

    from tests.test_gui import _servidor

    async def rodar():
        servidor, url = await _servidor(tmp_path)
        servidor.assistente.cerebro.quadro.ao_mudar = servidor.assistente.emitir_quadro
        try:
            async with aiohttp.ClientSession() as s:
                async with s.ws_connect(url + "ws?t=" + servidor.token) as ws:
                    boas = json.loads((await ws.receive()).data)
                    assert boas["quadro"]["tarefas"] == []
                    await ws.send_json({"tipo": "quadro_adicionar", "titulo": "Preparar demo", "prazo": "2026-12-10"})
                    ev = json.loads((await asyncio.wait_for(ws.receive(), 5)).data)
                    assert ev["tipo"] == "quadro" and ev["tarefas"][0]["titulo"] == "Preparar demo"
                    await ws.send_json({"tipo": "quadro_mover", "id": "T1", "coluna": "Feito"})
                    ev = json.loads((await asyncio.wait_for(ws.receive(), 5)).data)
                    assert ev["tarefas"][0]["coluna"] == "Feito"
        finally:
            await servidor.encerrar()

    asyncio.run(rodar())
