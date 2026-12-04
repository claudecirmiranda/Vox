"""Cérebro de projetos: importação da exportação do Claude, consulta e entregas."""

import asyncio
import json
import zipfile

import aiohttp
import pytest

from vox.brain import MARCA_NOTAS, Cerebro, slug
from vox.brain.ferramentas import abrir_projeto, listar
from vox.brain.importador import importar
from vox.config import Config
from vox.entregas import Entregas

UUID_A = "11111111-aaaa-4aaa-8aaa-111111111111"
UUID_B = "22222222-bbbb-4bbb-8bbb-222222222222"
UUID_C = "33333333-cccc-4ccc-8ccc-333333333333"

MAPA = {
    "versao": 1,
    "projetos": [
        {"nome": "Atlas — migração para a nuvem", "area": "Trabalho · Cliente", "status": "Em andamento",
         "proximo_passo": "Revisar módulos Terraform", "contexto": "Orientar o time de infra."},
        {"nome": "Motor Stirling", "area": "Pessoal · Família e hobbies", "status": "Parado"},
    ],
    "chats": {UUID_A: "Atlas — migração para a nuvem", UUID_B: "Motor Stirling"},
}

CODIGO = "\n".join(f'resource "x" "r{i}" {{}}' for i in range(7))

EXPORT = [
    {"uuid": UUID_A, "name": "Migração GCP EU com Terraform",
     "created_at": "2026-11-26T13:05:00.000000Z", "updated_at": "2026-11-26T15:40:00Z",
     "chat_messages": [
         {"sender": "human", "created_at": "2026-11-26T13:05:00Z", "text": "Como estruturar os módulos?",
          "attachments": [{"file_name": "arquitetura.txt", "extracted_content": "VMs IIS + SQL Server"}]},
         {"sender": "human", "created_at": "2026-11-30T14:00:00Z", "text": "Continuando hoje."},
         {"sender": "assistant", "created_at": "2026-11-26T13:06:00Z",
          "content": [{"type": "text", "text": f"Sugiro isto:\n```hcl\n{CODIGO}\n```"},
                      {"type": "tool_use", "name": "create_file",
                       "input": {"path": "/mnt/out/plano.md", "file_text": "# Plano\n- fase 1"}}]},
     ]},
    {"uuid": UUID_B, "name": "Stirling", "created_at": "2026-11-08T10:00:00Z", "updated_at": "2026-11-08T10:30:00Z",
     "chat_messages": [{"sender": "human", "created_at": "2026-11-08T10:00:00Z", "text": "Qual pistão usar no deslocador?"},
                       {"sender": "assistant", "created_at": "2026-11-08T10:01:00Z", "text": "Um tubo de ensaio de vidro."}]},
    {"uuid": UUID_C, "name": "Receita de pão", "created_at": "2026-10-01T09:00:00Z",
     "chat_messages": [{"sender": "human", "created_at": "2026-10-01T09:00:00Z", "text": "pão de fermentação natural"}]},
    {"uuid": "vazia", "name": "Nada", "chat_messages": []},
]


@pytest.fixture
def cerebro(tmp_path):
    pasta = tmp_path / "workspace" / "cerebro"
    pasta.mkdir(parents=True)
    (pasta / "projetos.json").write_text(json.dumps(MAPA, ensure_ascii=False), encoding="utf-8")
    zipado = tmp_path / "export.zip"
    with zipfile.ZipFile(zipado, "w") as z:
        z.writestr("data-2026/conversations.json", json.dumps(EXPORT))
        z.writestr("data-2026/users.json", "[]")
    c = Cerebro.abrir(pasta)
    rel = importar(c, zipado)
    return c, rel, zipado


def test_importa_por_projeto(cerebro):
    c, rel, _ = cerebro
    assert rel.conversas == 3 and rel.mapeadas == 2 and rel.sem_projeto == ["Receita de pão"]
    assert rel.anexos == 1 and rel.gerados == 1 and rel.codigos == 1
    projeto = c.pasta / "trabalho/clientes" / slug("Atlas — migração para a nuvem")
    chat = (projeto / "chats" / "2026-11-26-migracao-gcp-eu-com-terraform.md").read_text(encoding="utf-8")
    assert "https://claude.ai/chat/" + UUID_A in chat
    assert "## Você · 26/11/2026 10:05" in chat          # UTC convertido para São Paulo
    assert "## Claude · 26/11/2026 10:06" in chat
    assert "[usou create_file" in chat and "anexos/" in chat
    assert (projeto / "arquivos/gerados/2026-11-26-migracao-gcp-eu-com-terraform/plano.md").exists()
    assert (projeto / "arquivos/codigo/2026-11-26-migracao-gcp-eu-com-terraform/bloco-01.tf").exists()
    assert (c.pasta / "sem-projeto/chats/2026-10-01-receita-de-pao.md").exists()
    atlas = c.projeto("atlas")
    assert atlas.ultima_atividade == "2026-11-30" and atlas.chats == 1   # última mensagem, não a criação
    assert "- Última mensagem: 30/11/2026 11:00" in chat
    indice = (c.pasta / "INDICE.md").read_text(encoding="utf-8")
    assert indice.index("Atlas") < indice.index("Motor Stirling")   # em andamento antes de parado
    assert (c.pasta / "CLAUDE.md").exists()


def test_reimportar_preserva_notas_e_status(cerebro):
    c, _, zipado = cerebro
    c.atualizar("stirling", status="Em andamento", proximo_passo="Comprar o tubo", nota="Decidi retomar")
    readme = c.pasta / c.projeto("stirling").pasta_relativa / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8") + "\nMinha anotação manual.\n", encoding="utf-8")
    c2 = Cerebro.abrir(c.pasta)
    importar(c2, zipado)
    p = c2.projeto("Motor Stirling")
    assert p.status == "Em andamento" and p.proximo_passo == "Comprar o tubo"
    texto = readme.read_text(encoding="utf-8")
    assert "Minha anotação manual." in texto and "Decidi retomar" in texto
    assert texto.count(MARCA_NOTAS) == 1


def test_consultas(cerebro):
    c, _, _ = cerebro
    assert "Motor Stirling [Parado" in listar(c, status="Parado")
    assert "Atlas" not in listar(c, area="pessoal")
    achados = c.buscar("pistão deslocador")
    assert achados and achados[0]["arquivo"].endswith("2026-11-08-stirling.md")
    texto = abrir_projeto(c, "atlas")
    assert "cerebro/trabalho/clientes/" in texto and "Chat mais recente" in texto
    with pytest.raises(ValueError):
        c.atualizar("inexistente", status="Parado")
    with pytest.raises(ValueError):
        c.atualizar("atlas", status="Talvez")


def test_entregas_so_dentro_do_workspace(tmp_path):
    ws = tmp_path / "workspace"
    (ws / "entregas").mkdir(parents=True)
    (ws / "entregas" / "relatorio.md").write_text("# Oi", encoding="utf-8")
    (tmp_path / "segredo.txt").write_text("x")
    e = Entregas(ws, tmp_path / "dados")
    recebidos = []
    e.ao_entregar = recebidos.append
    item = e.registrar("entregas/relatorio.md", "Relatório")
    assert item["tipo"] == "markdown" and recebidos and e.listar()[0]["titulo"] == "Relatório"
    with pytest.raises(ValueError):
        e.registrar(str(tmp_path / "segredo.txt"))
    with pytest.raises(ValueError):
        e.resolver("../segredo.txt")


def test_painel_serve_entrega_com_token(tmp_path):
    from tests.test_gui import _servidor

    async def rodar():
        ws_dir = tmp_path / "workspace" / "entregas"
        ws_dir.mkdir(parents=True)
        (ws_dir / "pagina.html").write_text("<h1>Oi</h1>", encoding="utf-8")
        servidor, url = await _servidor(tmp_path)
        try:
            async with aiohttp.ClientSession() as s:
                async with s.ws_connect(url + "ws?t=" + servidor.token) as ws:
                    await ws.receive()   # boas-vindas
                    servidor.assistente.cerebro.entregas.registrar("entregas/pagina.html", "Página")
                    ev = json.loads((await asyncio.wait_for(ws.receive(), 5)).data)
                    assert ev["tipo"] == "entrega" and ev["item"]["tipo"] == "html"
                async with s.get(url + "entrega/entregas/pagina.html?t=errado") as r:
                    assert r.status == 403
                async with s.get(url + f"entrega/entregas/pagina.html?t={servidor.token}") as r:
                    assert r.status == 200 and "sandbox" in r.headers["Content-Security-Policy"]
                async with s.get(url + f"entrega/..%2F..%2Fsegredo?t={servidor.token}") as r:
                    assert r.status == 404
        finally:
            await servidor.encerrar()

    asyncio.run(rodar())


def test_formato_novo_com_manifesto(tmp_path):
    from vox.brain.importador import ler_exportacao

    pasta = tmp_path / "downloads"
    pasta.mkdir()
    with zipfile.ZipFile(pasta / "conversations-000.zip", "w") as z:
        z.writestr("conversations/a.json", json.dumps(EXPORT[0]))           # um arquivo por conversa
        z.writestr("conversations/resto.jsonl", "\n".join(json.dumps(c) for c in EXPORT[1:]))
    with zipfile.ZipFile(pasta / "memories-000.zip", "w") as z:
        z.writestr("memories.json", json.dumps([{"uuid": "m1", "chat_messages": [{"text": "não é conversa"}]}]))
    (pasta / "manifest.json").write_text("{}")
    uuids = {c["uuid"] for c in ler_exportacao(pasta)}
    assert uuids == {UUID_A, UUID_B, UUID_C, "vazia"}
    assert len(ler_exportacao(pasta / "conversations-000.zip")) == 4


def test_artefatos_e_projetos_do_formato_novo(tmp_path):
    pasta = tmp_path / "workspace" / "cerebro"
    pasta.mkdir(parents=True)
    (pasta / "projetos.json").write_text(json.dumps(MAPA, ensure_ascii=False), encoding="utf-8")
    baixados = tmp_path / "downloads"
    baixados.mkdir()
    art_html = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"
    art_doc = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb"
    art_solto = "cccccccc-3333-4333-8333-cccccccccccc"
    conversa = dict(EXPORT[0])
    conversa["chat_messages"] = EXPORT[0]["chat_messages"] + [
        {"sender": "assistant", "created_at": "2026-11-26T14:00:00Z",
         "content": [{"type": "tool_result", "content": [{"type": "text", "text": json.dumps({"slug": art_html})}]},
                     {"type": "text", "text": f"Publicado: https://claude.ai/artifact/{art_doc}"}]}]
    conversa["project_uuid"] = "dddddddd-4444-4444-8444-dddddddddddd"
    with zipfile.ZipFile(baixados / "conversations-000.zip", "w") as z:
        z.writestr("conversations.json", json.dumps([conversa, EXPORT[1]]))
    with zipfile.ZipFile(baixados / "frames-000.zip", "w") as z:
        z.writestr(f"artifacts/{art_html}/artifact.json", json.dumps({"id": art_html, "kind": "html", "active_version": "200-bbbb"}))
        z.writestr(f"artifacts/{art_html}/versions/100-aaaa.html", "<title>Guia antigo</title>v1")
        z.writestr(f"artifacts/{art_html}/versions/200-bbbb.html", "<html><title>Guia de migração</title>v2</html>")
        z.writestr(f"artifacts/{art_doc}/artifact.json", json.dumps({"id": art_doc, "kind": "doc"}))
        z.writestr(f"artifacts/{art_doc}/page.md", "# Roadmap da migração\n\nFase 1")
        z.writestr(f"artifacts/{art_doc}/comments.json", "[]")
        z.writestr(f"artifacts/{art_solto}/artifact.json", json.dumps({"id": art_solto}))
        z.writestr(f"artifacts/{art_solto}/versions/1-x.html", "<title>Página solta</title>")
    with zipfile.ZipFile(baixados / "projects-000.zip", "w") as z:
        z.writestr("projects/dddddddd.json", json.dumps({
            "uuid": "dddddddd-4444-4444-8444-dddddddddddd", "name": "Projeto no claude.ai",
            "prompt_template": "Responda como arquiteto.", "docs": [{"filename": "contexto.md", "content": "Contexto"}]}))
    c = Cerebro.abrir(pasta)
    rel = importar(c, baixados / "conversations-000.zip")
    assert rel.artefatos == 3 and rel.artefatos_ligados == 2 and rel.projetos_claude == 1
    projeto = c.pasta / c.projeto("atlas").pasta_relativa / "arquivos"
    assert (projeto / "artefatos" / "guia-de-migracao.html").read_text() .endswith("v2</html>")   # versão ativa
    assert (projeto / "artefatos" / "roadmap-da-migracao.md").exists()
    assert (c.pasta / "sem-projeto" / "arquivos" / "artefatos" / "pagina-solta.html").exists()
    assert "Responda como arquiteto." in (projeto / "projeto-claude" / "PROJETO.md").read_text(encoding="utf-8")
    assert (projeto / "projeto-claude" / "contexto.md").read_text(encoding="utf-8") == "Contexto"
    assert "artefatos/guia-de-migracao.html" in abrir_projeto(c, "atlas")


def test_criar_projeto_e_mover_chat(cerebro):
    c, _, _ = cerebro
    p = c.criar("Orion · Desempenho do n8n", "trabalho cliente", proximo_passo="Levantar a infraestrutura",
                contexto="Alinhar próximos passos de desempenho e escalabilidade.")
    assert p.area == "Trabalho · Cliente" and (c.pasta / p.pasta_relativa / "README.md").exists()
    assert "Orion" in (c.pasta / "INDICE.md").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="Já existe"):
        c.criar("orion · desempenho do n8n", "trabalho cliente")
    with pytest.raises(ValueError, match="não reconhecida"):
        c.criar("Outro", "astronomia")
    destino, _ = c.mover_chat("receita-de-pao", "orion")
    assert destino.parent == c.pasta / p.pasta_relativa / "chats"
    assert not (c.pasta / "sem-projeto/chats/2026-10-01-receita-de-pao.md").exists()
    assert c.chats[UUID_C] == p.nome and "- Projeto: Orion" in destino.read_text(encoding="utf-8")
    assert Cerebro.abrir(c.pasta).projeto("orion").chats == 1


def test_cerebro_vazio_aceita_criar(tmp_path):
    vazio = Cerebro.abrir(tmp_path / "novo")
    assert vazio.projetos == []          # fora da importação, o mapa pessoal não entra
    vazio.criar("Horta", "Pessoal · Família e hobbies")
    assert Cerebro.abrir(tmp_path / "novo").projeto("horta").pasta_relativa == "pessoal/familia-e-hobbies/horta"
