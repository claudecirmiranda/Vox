"""Artefatos e Projetos do claude.ai, a partir dos zips do formato novo de exportação.

frames-000.zip
    artifacts/<id>/artifact.json        id, kind, versions, active_version, updated_at...
    artifacts/<id>/versions/<ts>-<h>.html   páginas (uma por versão)
    artifacts/<id>/page.md              documentos (Docs)
    artifacts/<id>/comments.json        comentários (ignorados)

projects-000.zip
    projects/<uuid>.json                name, description, prompt_template, docs[]

O artifact.json não diz de qual conversa o artefato veio. A ligação é feita
procurando o id do artefato dentro das conversas exportadas (ele aparece nos
resultados das ferramentas que publicam). Sem ligação, o artefato vai para
sem-projeto/arquivos/artefatos/. Só a versão ativa (ou a mais recente) é salva.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

from . import SEM_PROJETO, Cerebro, slug

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
IGNORAR = {"artifact.json", "comments.json", "artifact_comments.json"}


def zips_irmaos(caminho: Path, prefixo: str) -> list[Path]:
    """Zips do mesmo download: a pasta passada, ou a pasta do conversations-000.zip."""
    pasta = caminho if caminho.is_dir() else caminho.parent
    return sorted(p for p in pasta.glob(f"{prefixo}*.zip"))


def _titulo(meta: dict[str, Any], arquivos: dict[str, bytes], aid: str) -> str:
    for chave in ("title", "name"):
        if isinstance(meta.get(chave), str) and meta[chave].strip():
            return meta[chave].strip()
    for v in meta.get("versions") or []:
        if isinstance(v, dict):
            for chave in ("title", "name", "label"):
                if isinstance(v.get(chave), str) and v[chave].strip():
                    return v[chave].strip()
    for nome, dados in arquivos.items():
        texto = dados[:4000].decode("utf-8", "ignore")
        if nome.endswith(".md"):
            m = re.search(r"^#\s+(.+)$", texto, re.M)
            if m:
                return m.group(1).strip()
        if nome.endswith((".html", ".htm")):
            m = re.search(r"<title[^>]*>(.*?)</title>", texto, re.S | re.I)
            if m and m.group(1).strip():
                return re.sub(r"\s+", " ", m.group(1)).strip()
    return f"artefato-{aid[:8]}"


def _versao_ativa(meta: dict[str, Any], versoes: list[str]) -> str:
    ativa = meta.get("active_version")
    if isinstance(ativa, dict):
        ativa = ativa.get("id") or ativa.get("version")
    if ativa:
        for v in versoes:
            if PurePosixPath(v).stem == str(ativa) or str(ativa) in v:
                return v
    def momento(v: str) -> int:
        m = re.match(r"(\d+)", PurePosixPath(v).stem)
        return int(m.group(1)) if m else 0
    return max(versoes, key=momento)


def importar_artefatos(cerebro: Cerebro, zips: list[Path], conversas: list[dict[str, Any]],
                       pasta_da_conversa: dict[str, Path]) -> dict[str, int]:
    # uuids citados em cada conversa -> de onde cada artefato veio
    citado_em: dict[str, list[str]] = defaultdict(list)
    for conv in conversas:
        cid = conv.get("uuid")
        if cid in pasta_da_conversa:
            for u in set(UUID.findall(json.dumps(conv, ensure_ascii=False))):
                if u != cid:
                    citado_em[u].append(cid)
    total = {"artefatos": 0, "ligados": 0}
    usados: set[Path] = set()   # dois artefatos com o mesmo título não se sobrescrevem
    for caminho in zips:
        with zipfile.ZipFile(caminho) as z:
            por_artefato: dict[str, dict[str, bytes]] = defaultdict(dict)
            for nome in z.namelist():
                partes = PurePosixPath(nome).parts
                if len(partes) >= 3 and partes[0] == "artifacts" and not nome.endswith("/"):
                    por_artefato[partes[1]]["/".join(partes[2:])] = z.read(nome)
        for aid, arquivos in por_artefato.items():
            try:
                meta = json.loads(arquivos.get("artifact.json", b"{}").decode("utf-8"))
            except json.JSONDecodeError:
                meta = {}
            conteudo = {n: d for n, d in arquivos.items() if PurePosixPath(n).name not in IGNORAR}
            if not conteudo:
                continue
            # ligação: conversa citada no próprio artifact.json ou conversas que citam o artefato
            candidatas = [u for u in UUID.findall(json.dumps(meta)) if u in pasta_da_conversa]
            candidatas += citado_em.get(aid, [])
            pastas = Counter(pasta_da_conversa[c] for c in candidatas)
            pasta = pastas.most_common(1)[0][0] if pastas else cerebro.pasta / SEM_PROJETO
            if pastas and SEM_PROJETO not in pasta.parts:
                total["ligados"] += 1
            versoes = [n for n in conteudo if n.startswith("versions/")]
            escolhida = _versao_ativa(meta, versoes) if versoes else None
            titulo = _titulo(meta, {escolhida: conteudo[escolhida]} if escolhida else conteudo, aid)
            destino = pasta / "arquivos" / "artefatos"
            destino.mkdir(parents=True, exist_ok=True)
            base = slug(titulo, 60)
            n = 2
            while (destino / base) in usados:
                base = f"{slug(titulo, 56)}-{n}"
                n += 1
            usados.add(destino / base)
            if escolhida:
                ext = PurePosixPath(escolhida).suffix or ".html"
                (destino / f"{base}{ext}").write_bytes(conteudo[escolhida])
            elif "page.md" in conteudo and len(conteudo) == 1:
                (destino / f"{base}.md").write_bytes(conteudo["page.md"])
            else:   # outros tipos (planilhas, quadros...): guarda a pasta como veio
                for nome, dados in conteudo.items():
                    alvo = destino / base / nome
                    alvo.parent.mkdir(parents=True, exist_ok=True)
                    alvo.write_bytes(dados)
            total["artefatos"] += 1
    return total


def importar_projetos_claude(cerebro: Cerebro, zips: list[Path], conversas: list[dict[str, Any]],
                             pasta_da_conversa: dict[str, Path]) -> int:
    """Instruções e documentos de cada Projeto do claude.ai, na pasta do projeto do cérebro."""
    votos: dict[str, Counter] = defaultdict(Counter)
    for conv in conversas:
        projeto = conv.get("project")
        puid = conv.get("project_uuid") or (projeto.get("uuid") if isinstance(projeto, dict) else None)
        if puid and conv.get("uuid") in pasta_da_conversa:
            votos[puid][pasta_da_conversa[conv["uuid"]]] += 1
    n = 0
    for caminho in zips:
        with zipfile.ZipFile(caminho) as z:
            for nome in z.namelist():
                if not nome.endswith(".json") or "projects/" not in nome:
                    continue
                try:
                    proj = json.loads(z.read(nome).decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                nome_proj = (proj.get("name") or "").strip() or "Projeto sem nome"
                pasta = None
                if votos.get(proj.get("uuid")):
                    pasta = votos[proj["uuid"]].most_common(1)[0][0]
                elif cerebro.projeto(nome_proj):
                    pasta = cerebro.pasta / cerebro.projeto(nome_proj).pasta_relativa
                if pasta is None or SEM_PROJETO in pasta.parts:
                    pasta = cerebro.pasta / SEM_PROJETO / "projetos-claude" / slug(nome_proj)
                destino = pasta / "arquivos" / "projeto-claude"
                destino.mkdir(parents=True, exist_ok=True)
                cabecalho = [f"# Projeto do claude.ai: {nome_proj}", ""]
                if proj.get("description"):
                    cabecalho += [proj["description"].strip(), ""]
                if proj.get("prompt_template"):
                    cabecalho += ["## Instruções do projeto", "", proj["prompt_template"].strip(), ""]
                docs = [d for d in proj.get("docs") or [] if isinstance(d, dict)]
                if docs:
                    cabecalho += ["## Documentos", ""] + [f"- {d.get('filename') or d.get('name') or 'documento'}" for d in docs]
                (destino / "PROJETO.md").write_text("\n".join(cabecalho) + "\n", encoding="utf-8")
                for d in docs:
                    texto = d.get("content") or d.get("text") or ""
                    if not texto:
                        continue
                    arquivo = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", d.get("filename") or d.get("name") or "documento.txt")
                    if "." not in arquivo:
                        arquivo += ".md"
                    (destino / arquivo).write_text(texto, encoding="utf-8")
                n += 1
    return n
