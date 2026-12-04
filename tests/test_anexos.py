"""Anexos: upload pela interface, extração de texto e ida para a pasta do projeto."""

import asyncio
import io
import json
import zipfile

import aiohttp
import pytest

from vox.anexos import Anexos, extrair_texto, mensagem_com_anexos, nome_seguro, texto_legenda

DOCX_XML = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            '<w:p><w:r><w:t>Reunião de alinhamento</w:t></w:r></w:p>'
            '<w:p><w:r><w:t xml:space="preserve">Ana: </w:t></w:r><w:r><w:t>o n8n trava às 9h.</w:t></w:r></w:p>'
            '</w:body></w:document>')


def _docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", DOCX_XML)
    return buf.getvalue()


def test_extrai_docx_e_legenda(tmp_path):
    d = tmp_path / "ata.docx"
    d.write_bytes(_docx())
    txt = extrair_texto(d)
    assert txt.name == "ata.docx.txt" and txt.read_text(encoding="utf-8") == "Reunião de alinhamento\nAna: o n8n trava às 9h."
    v = tmp_path / "reuniao.vtt"
    v.write_text("WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\n<v Ana>Bom dia a todos\n\n2\n00:00:03.000 --> 00:00:05.000\n"
                 "<v Ana>Bom dia a todos\n\n00:00:05.000 --> 00:00:07.000\nVamos falar do SAP\n", encoding="utf-8")
    assert texto_legenda(v) == "Bom dia a todos\nVamos falar do SAP"
    assert extrair_texto(tmp_path / "x.pdf") is None
    assert nome_seguro("..\\..\\etc/pass:wd") == "pass_wd"


def test_receber_e_preparar_para_o_projeto(tmp_path):
    a = Anexos(tmp_path)
    rel = a.receber("transcrição.docx", _docx())
    assert rel.startswith("recebidos/") and rel.endswith("transcrição.docx")
    projeto = tmp_path / "cerebro" / "trabalho" / "clientes" / "orion"
    prontos = a.preparar([rel], projeto)
    assert prontos[0]["arquivo"] == "cerebro/trabalho/clientes/orion/arquivos/recebidos/transcrição.docx"
    assert prontos[0]["texto"].endswith("transcrição.docx.txt")
    assert not (tmp_path / rel).exists()
    msg = mensagem_com_anexos("Faça um racional", prontos, "Orion")
    assert "ao projeto Orion" in msg and "texto extraído em" in msg
    with pytest.raises(ValueError):
        a.preparar(["../fora.txt"])
    with pytest.raises(ValueError):
        a.receber("grande.bin", b"0" * (26 * 1024 * 1024))


def test_upload_pela_interface(tmp_path):
    from tests.test_gui import _servidor

    async def rodar():
        servidor, url = await _servidor(tmp_path)
        try:
            async with aiohttp.ClientSession() as s:
                form = aiohttp.FormData()
                form.add_field("arquivo", b"linha 1\nlinha 2", filename="notas.txt")
                async with s.post(url + "anexo?t=errado", data=form) as r:
                    assert r.status == 403
                form = aiohttp.FormData()
                form.add_field("arquivo", b"linha 1\nlinha 2", filename="notas.txt")
                async with s.post(url + f"anexo?t={servidor.token}", data=form) as r:
                    assert r.status == 200
                    info = await r.json()
            assert info["nome"] == "notas.txt"
            assert (servidor.assistente.anexos.workspace / info["caminho"]).read_bytes() == b"linha 1\nlinha 2"
        finally:
            await servidor.encerrar()

    asyncio.run(rodar())
