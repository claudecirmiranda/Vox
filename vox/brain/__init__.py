"""Cérebro: os projetos e as conversas do Claude organizados em pastas locais.

Estrutura (dentro de workspace/cerebro, onde o Claude Code do Vox enxerga):

    cerebro/
    ├── CLAUDE.md                 # como navegar e retomar um projeto
    ├── INDICE.md                 # todos os projetos com status (gerado)
    ├── projetos.json             # fonte de verdade: área, status, próximo passo, contexto
    ├── trabalho/clientes/atlas-migracao-para-a-nuvem/
    │   ├── README.md             # cabeçalho gerado + "Notas" livres (preservadas)
    │   ├── chats/2026-11-26-plano-de-migracao.md
    │   └── arquivos/             # anexos, arquivos gerados e trechos de código
    └── sem-projeto/              # chats que ainda não foram ligados a um projeto

`projetos.json` é a fonte de verdade dos metadados. Os README e o INDICE são
gerados a partir dele; a seção "Notas" de cada README é sua e nunca é apagada.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

STATUS = ["Em andamento", "Aguardando", "Parado", "Concluído", "Verificar"]
# A área decide a pasta. Vale o começo do nome: "Trabalho · Cliente Acme" -> trabalho/clientes.
PASTAS_AREA = {
    "Trabalho · Cliente": "trabalho/clientes",
    "Trabalho · Interno": "trabalho/interno",
    "soaone": "soaone",
    "Pessoal · Fé": "pessoal/fe",
    "Pessoal · Família e hobbies": "pessoal/familia-e-hobbies",
    "Pessoal · Tecnologia": "pessoal/tecnologia",
    "Pessoal · Administrativo": "pessoal/administrativo",
    "Carreira": "pessoal/carreira",
}
def pasta_da_area(area: str) -> str:
    for prefixo, pasta in PASTAS_AREA.items():
        if area == prefixo or area.startswith(prefixo + " "):
            return pasta
    return "outros"


MARCA_NOTAS = "<!-- Daqui para baixo é seu: o Vox e o importador não alteram. -->"
SEM_PROJETO = "sem-projeto"


def slug(texto: str, limite: int = 60) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()
    return t[:limite].rstrip("-") or "sem-titulo"


@dataclass
class Projeto:
    nome: str
    area: str
    status: str = "Em andamento"
    proximo_passo: str = ""
    contexto: str = ""
    atualizado_em: str = ""          # última mudança de status/próximo passo (AAAA-MM-DD)
    ultima_atividade: str = ""       # data do chat mais recente (preenchida pelo importador)
    chats: int = 0

    @property
    def pasta_relativa(self) -> str:
        return f"{pasta_da_area(self.area)}/{slug(self.nome)}"


@dataclass
class Cerebro:
    pasta: Path
    projetos: list[Projeto] = field(default_factory=list)
    chats: dict[str, str] = field(default_factory=dict)   # uuid do chat -> nome do projeto
    ao_mudar: Any = None                                  # chamado depois de salvar (a interface atualiza)

    # ---------- carregar e salvar ----------
    @classmethod
    def abrir(cls, pasta: Path, usar_mapa: bool = False) -> "Cerebro":
        """Abre o cérebro. `usar_mapa` (só na importação): sem projetos.json, parte do mapa pessoal."""
        arquivo = pasta / "projetos.json"
        if arquivo.exists():
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
        elif not usar_mapa:
            dados = {}
        else:
            # mapa pessoal de projetos (fora do Git); sem ele, o cérebro começa vazio
            mapa = Path(__file__).with_name("mapa_inicial.json")
            dados = json.loads(mapa.read_text(encoding="utf-8")) if mapa.exists() else {}
        campos = set(Projeto.__dataclass_fields__)
        projetos = [Projeto(**{k: v for k, v in p.items() if k in campos}) for p in dados.get("projetos", [])]
        return cls(pasta, projetos, dict(dados.get("chats", {})))

    @property
    def existe(self) -> bool:
        return (self.pasta / "projetos.json").exists()

    def salvar(self) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        dados = {"versao": 1, "projetos": [asdict(p) for p in self.projetos], "chats": self.chats}
        (self.pasta / "projetos.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
        for p in self.projetos:
            self._escrever_readme(p)
        self._escrever_indice()
        guia = self.pasta / "CLAUDE.md"
        if not guia.exists():
            guia.write_text(GUIA, encoding="utf-8")
        if self.ao_mudar:
            self.ao_mudar()

    # ---------- consulta ----------
    def projeto(self, nome: str) -> Projeto | None:
        """Acha por nome exato, pelo slug ou por trecho único do nome (sem acento/caixa)."""
        alvo = slug(nome)
        exatos = [p for p in self.projetos if slug(p.nome) == alvo]
        if exatos:
            return exatos[0]
        parciais = [p for p in self.projetos if alvo and alvo in slug(p.nome)]
        return parciais[0] if len(parciais) == 1 else None

    def candidatos(self, nome: str) -> list[str]:
        alvo = slug(nome)
        return [p.nome for p in self.projetos if alvo and alvo in slug(p.nome)]

    def filtrar(self, status: str = "", area: str = "") -> list[Projeto]:
        sel = self.projetos
        if status:
            sel = [p for p in sel if slug(p.status) == slug(status)]
        if area:
            sel = [p for p in sel if slug(area) in slug(p.area)]
        return sorted(sel, key=lambda p: (STATUS.index(p.status) if p.status in STATUS else 9,
                                          "" if not p.ultima_atividade else _inverter(p.ultima_atividade)))

    def buscar(self, texto: str, limite: int = 12) -> list[dict[str, Any]]:
        """Busca simples em todos os .md (README, notas e chats)."""
        termos = [t for t in slug(texto, 200).split("-") if len(t) > 2]
        if not termos:
            return []
        achados = []
        for arquivo in sorted(self.pasta.rglob("*.md")):
            if arquivo.name in ("CLAUDE.md", "INDICE.md"):
                continue
            linhas = arquivo.read_text(encoding="utf-8", errors="replace").splitlines()
            for i, linha in enumerate(linhas):
                normal = slug(linha, 10_000)
                if all(t in normal for t in termos):
                    achados.append({"arquivo": str(arquivo.relative_to(self.pasta)).replace("\\", "/"),
                                    "linha": i + 1, "trecho": linha.strip()[:240]})
                    break   # um achado por arquivo
            if len(achados) >= limite:
                break
        return achados

    # ---------- alteração ----------
    def areas(self) -> list[str]:
        """Áreas em uso nos projetos + as padrão, sem repetir."""
        vistas = list(dict.fromkeys(p.area for p in self.projetos))
        return vistas + [a for a in PASTAS_AREA if a not in vistas and not any(v.startswith(a) for v in vistas)]

    def resolver_area(self, area: str) -> str:
        alvo = slug(area)
        opcoes = self.areas()
        exatas = [a for a in opcoes if slug(a) == alvo]
        parciais = exatas or [a for a in opcoes if alvo and all(t in slug(a) for t in alvo.split("-"))]
        if len(parciais) >= 1 and len({pasta_da_area(a) for a in parciais}) == 1:
            return parciais[0]
        raise ValueError(f"Área {area!r} não reconhecida. Use uma destas: {', '.join(opcoes)}.")

    def criar(self, nome: str, area: str, status: str = "Em andamento", proximo_passo: str = "",
              contexto: str = "") -> Projeto:
        nome = nome.strip()
        if not nome:
            raise ValueError("O projeto precisa de um nome.")
        if any(slug(p.nome) == slug(nome) for p in self.projetos):
            raise ValueError(f"Já existe um projeto chamado {nome!r}.")
        certo = next((s for s in STATUS if slug(s) == slug(status)), None)
        if not certo:
            raise ValueError(f"Status inválido: {status!r}. Use: {', '.join(STATUS[:4])}.")
        p = Projeto(nome, self.resolver_area(area), certo, proximo_passo.strip(), contexto.strip(),
                    atualizado_em=date.today().isoformat())
        self.projetos.append(p)
        self.salvar()
        return p

    def mover_chat(self, chat: str, projeto: str) -> tuple[Path, Projeto]:
        """Liga um chat de sem-projeto/ (ou de outro projeto) a um projeto e move o arquivo."""
        p = self.projeto(projeto)
        if not p:
            raise ValueError(f"Projeto não encontrado: {projeto!r}.")
        alvo = slug(chat)
        candidatos = [c for c in self.pasta.rglob("chats/*.md") if alvo and alvo in slug(c.stem)]
        if len(candidatos) != 1:
            if not candidatos:
                raise ValueError(f"Nenhum chat combina com {chat!r}.")
            raise ValueError("Mais de um chat combina: " + "; ".join(c.stem for c in candidatos[:6]))
        origem = candidatos[0]
        destino = self.pasta / p.pasta_relativa / "chats" / origem.name
        destino.parent.mkdir(parents=True, exist_ok=True)
        texto = origem.read_text(encoding="utf-8")
        m = re.search(r"claude\.ai/chat/([0-9a-f-]{36})", texto)
        if m:
            self.chats[m.group(1)] = p.nome      # a próxima importação já põe o chat no lugar certo
        texto = re.sub(r"^- Projeto: .*$", f"- Projeto: {p.nome}", texto, count=1, flags=re.M)
        destino.write_text(texto, encoding="utf-8")
        if origem != destino:
            origem.unlink()
        u = ultima_mensagem(destino)
        if len(u) >= 10:
            iso = f"{u[6:10]}-{u[3:5]}-{u[0:2]}"
            p.ultima_atividade = max(p.ultima_atividade or "", iso)
        p.chats = len(list((self.pasta / p.pasta_relativa / "chats").glob("*.md")))
        self.salvar()
        return destino, p

    def atualizar(self, nome: str, status: str = "", proximo_passo: str = "", nota: str = "") -> Projeto:
        p = self.projeto(nome)
        if not p:
            opcoes = self.candidatos(nome)
            raise ValueError(f"Projeto não encontrado: {nome!r}." +
                             (f" Você quis dizer: {', '.join(opcoes)}?" if opcoes else ""))
        if status:
            certo = next((s for s in STATUS if slug(s) == slug(status)), None)
            if not certo:
                raise ValueError(f"Status inválido: {status!r}. Use: {', '.join(STATUS[:4])}.")
            p.status = certo
        if proximo_passo:
            p.proximo_passo = proximo_passo.strip()
        p.atualizado_em = date.today().isoformat()
        if nota:
            self._anotar(p, nota)
        self.salvar()
        return p

    # ---------- arquivos gerados ----------
    def _anotar(self, p: Projeto, nota: str) -> None:
        readme = self.pasta / p.pasta_relativa / "README.md"
        self._escrever_readme(p)
        texto = readme.read_text(encoding="utf-8")
        texto = texto.rstrip() + f"\n\n- {date.today():%d/%m/%Y}: {nota.strip()}\n"
        readme.write_text(texto, encoding="utf-8")

    def _escrever_readme(self, p: Projeto) -> None:
        pasta = self.pasta / p.pasta_relativa
        pasta.mkdir(parents=True, exist_ok=True)
        readme = pasta / "README.md"
        notas = "\n## Notas\n"
        if readme.exists():
            atual = readme.read_text(encoding="utf-8")
            if MARCA_NOTAS in atual:
                notas = atual.split(MARCA_NOTAS, 1)[1]
        chats = ordenar_chats(pasta / "chats")
        lista = "\n".join(f"- [{c.stem}](chats/{c.name})" + (f" · última mensagem {u}" if u else "")
                          for c, u in chats) or "- (nenhum chat importado ainda)"
        cabecalho = (
            f"# {p.nome}\n\n"
            f"| Campo | Valor |\n| --- | --- |\n"
            f"| Status | {p.status} |\n| Área | {p.area} |\n"
            f"| Próximo passo | {p.proximo_passo or '—'} |\n"
            f"| Última atividade | {_br(p.ultima_atividade) or '—'} |\n"
            f"| Atualizado em | {_br(p.atualizado_em) or '—'} |\n\n"
            f"{p.contexto}\n\n## Chats (mais recente primeiro)\n\n{lista}\n\n{MARCA_NOTAS}"
        )
        readme.write_text(cabecalho + notas, encoding="utf-8")

    def _escrever_indice(self) -> None:
        linhas = ["# Índice do cérebro", "",
                  "Gerado a partir de `projetos.json`. Para mudar status ou próximo passo, peça ao Vox "
                  "ou edite o JSON.", "",
                  "| Projeto | Status | Área | Última atividade | Próximo passo |", "| --- | --- | --- | --- | --- |"]
        for p in self.filtrar():
            linhas.append(f"| [{p.nome}]({p.pasta_relativa}/README.md) | {p.status} | {p.area} | "
                          f"{_br(p.ultima_atividade) or '—'} | {p.proximo_passo or '—'} |")
        (self.pasta / "INDICE.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")


def ultima_mensagem(chat: Path) -> str:
    """Lê "- Última mensagem: dd/mm/aaaa hh:mm" do cabeçalho do chat importado."""
    try:
        with chat.open(encoding="utf-8") as f:
            for _ in range(8):
                linha = f.readline()
                if linha.startswith("- Última mensagem:"):
                    valor = linha.split(":", 1)[1].strip()
                    return "" if valor == "—" else valor
    except OSError:
        pass
    return ""


def ordenar_chats(pasta: Path) -> list[tuple[Path, str]]:
    """Chats do mais recente para o mais antigo, pela última mensagem (não pela criação)."""
    if not pasta.exists():
        return []
    def chave(par):
        u = par[1]
        return (u[6:10] + u[3:5] + u[0:2] + u[11:16]) if len(u) >= 16 else par[0].stem[:10].replace("-", "")
    return sorted(((c, ultima_mensagem(c)) for c in pasta.glob("*.md")), key=chave, reverse=True)


def _br(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso and len(iso) >= 10 else ""


def _inverter(iso: str) -> str:
    return "".join(chr(255 - ord(c)) for c in iso)


GUIA = """# Cérebro

Projetos e conversas do Claude, organizados por área. Leia isto antes de mexer aqui.

## Como navegar
- `INDICE.md`: todos os projetos, com status, área, última atividade e próximo passo.
- Cada projeto tem uma pasta com `README.md` (situação atual e notas), `chats/` (conversas em
  Markdown, com data e hora) e `arquivos/` (anexos, arquivos gerados e trechos de código).
- `sem-projeto/`: conversas que ainda não foram ligadas a um projeto.

## Para retomar um projeto
1. Leia o `README.md` da pasta: status, próximo passo e notas.
2. Leia o chat mais recente em `chats/` (o primeiro da lista no README) e, se precisar, os anteriores.
3. Resuma em poucas linhas onde o trabalho parou e proponha o próximo passo antes de agir.

## Regras
- Status e próximo passo ficam em `projetos.json`; os README e o INDICE são gerados a partir dele.
  Prefira as ferramentas `cerebro_*` do Vox para mudar esses campos.
- A seção "Notas" de cada README é do usuário: acrescente, não apague.
- `trabalho/` tem dados de clientes. Não copie esse conteúdo para e-mails, arquivos ou projetos pessoais.
"""
