"""Quadro de tarefas (kanban) do cérebro: o planejamento do trabalho, feito no próprio Vox.

Só entra aqui o que o usuário fala ou digita: título, projeto, coluna, prazo e
uma nota curta. Nada é importado de e-mail ou sistemas da empresa.

Fica em cerebro/quadro.json (fonte de verdade) e cerebro/QUADRO.md (gerado, para
ler ou abrir no editor).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from . import slug

COLUNAS = ["A fazer", "Fazendo", "Aguardando", "Feito"]


def coluna_valida(nome: str) -> str:
    alvo = slug(nome)
    for c in COLUNAS:
        if slug(c) == alvo:
            return c
    apelidos = {"todo": "A fazer", "pendente": "A fazer", "fazer": "A fazer", "andamento": "Fazendo",
                "em-andamento": "Fazendo", "bloqueado": "Aguardando", "esperando": "Aguardando",
                "concluido": "Feito", "concluida": "Feito", "pronto": "Feito", "feita": "Feito"}
    if alvo in apelidos:
        return apelidos[alvo]
    raise ValueError(f"Coluna inválida: {nome!r}. Use: {', '.join(COLUNAS)}.")


def data_valida(texto: str | None) -> str:
    if not texto:
        return ""
    try:
        return date.fromisoformat(str(texto)[:10]).isoformat()
    except ValueError:
        raise ValueError(f"Prazo inválido: {texto!r}. Use AAAA-MM-DD.") from None


@dataclass
class Tarefa:
    id: str
    titulo: str
    projeto: str = ""
    coluna: str = "A fazer"
    prazo: str = ""             # AAAA-MM-DD ou vazio
    nota: str = ""
    criada: str = ""
    atualizada: str = ""

    def situacao_prazo(self, hoje: date) -> str:
        """vencida | hoje | proxima (até 2 dias) | ok | sem"""
        if not self.prazo or self.coluna == "Feito":
            return "sem"
        dias = (date.fromisoformat(self.prazo) - hoje).days
        return "vencida" if dias < 0 else "hoje" if dias == 0 else "proxima" if dias <= 2 else "ok"


@dataclass
class Quadro:
    pasta: Path
    tarefas: list[Tarefa] = field(default_factory=list)
    proximo: int = 1
    normalizar_projeto: Callable[[str], str] = staticmethod(lambda nome: nome.strip())
    ao_mudar: Callable[[], None] | None = None

    @classmethod
    def abrir(cls, pasta: Path, normalizar_projeto: Callable[[str], str] | None = None) -> "Quadro":
        q = cls(Path(pasta))
        if normalizar_projeto:
            q.normalizar_projeto = normalizar_projeto
        arquivo = q.pasta / "quadro.json"
        if arquivo.exists():
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
            campos = set(Tarefa.__dataclass_fields__)
            q.tarefas = [Tarefa(**{k: v for k, v in t.items() if k in campos}) for t in dados.get("tarefas", [])]
            q.proximo = int(dados.get("proximo", len(q.tarefas) + 1))
        return q

    # ---------- consulta ----------
    def tarefa(self, ref: str) -> Tarefa:
        """Acha por id (T12, t12, 12) ou por trecho único do título."""
        ref = str(ref).strip()
        alvo_id = ref.upper() if ref.upper().startswith("T") else f"T{ref}"
        for t in self.tarefas:
            if t.id == alvo_id:
                return t
        trecho = slug(ref)
        achadas = [t for t in self.tarefas if trecho and trecho in slug(t.titulo)]
        abertas = [t for t in achadas if t.coluna != "Feito"]
        candidatas = abertas if len(abertas) == 1 else achadas
        if len(candidatas) == 1:
            return candidatas[0]
        if not candidatas:
            raise ValueError(f"Tarefa não encontrada: {ref!r}.")
        raise ValueError("Mais de uma tarefa combina: " + "; ".join(f"{t.id} {t.titulo}" for t in candidatas[:6]))

    def listar(self, projeto: str = "", coluna: str = "", ate: str = "", incluir_feitas: bool = False) -> list[Tarefa]:
        sel = self.tarefas
        if projeto:
            alvo = slug(projeto)
            sel = [t for t in sel if alvo in slug(t.projeto)]
        if coluna:
            c = coluna_valida(coluna)
            sel = [t for t in sel if t.coluna == c]
        elif not incluir_feitas:
            sel = [t for t in sel if t.coluna != "Feito"]
        if ate:
            limite = data_valida(ate)
            sel = [t for t in sel if t.prazo and t.prazo <= limite]
        return sorted(sel, key=lambda t: (COLUNAS.index(t.coluna), t.prazo or "9999", t.id_num))

    def vencendo(self, dias: int = 7, hoje: date | None = None) -> list[Tarefa]:
        hoje = hoje or date.today()
        return self.listar(ate=(hoje + timedelta(days=dias)).isoformat())

    # ---------- alteração ----------
    def adicionar(self, titulo: str, projeto: str = "", prazo: str = "", coluna: str = "A fazer",
                  nota: str = "") -> Tarefa:
        if not titulo.strip():
            raise ValueError("A tarefa precisa de um título.")
        agora = _agora()
        t = Tarefa(f"T{self.proximo}", titulo.strip(), self.normalizar_projeto(projeto) if projeto else "",
                   coluna_valida(coluna), data_valida(prazo), nota.strip(), agora, agora)
        self.proximo += 1
        self.tarefas.append(t)
        self.salvar()
        return t

    def mover(self, ref: str, coluna: str) -> Tarefa:
        t = self.tarefa(ref)
        t.coluna = coluna_valida(coluna)
        t.atualizada = _agora()
        self.salvar()
        return t

    def editar(self, ref: str, titulo: str | None = None, projeto: str | None = None,
               prazo: str | None = None, nota: str | None = None) -> Tarefa:
        t = self.tarefa(ref)
        if titulo:
            t.titulo = titulo.strip()
        if projeto is not None:
            t.projeto = self.normalizar_projeto(projeto) if projeto else ""
        if prazo is not None:
            t.prazo = data_valida(prazo)      # "" limpa o prazo
        if nota is not None:
            t.nota = nota.strip()
        t.atualizada = _agora()
        self.salvar()
        return t

    def remover(self, ref: str) -> Tarefa:
        t = self.tarefa(ref)
        self.tarefas.remove(t)
        self.salvar()
        return t

    # ---------- arquivos ----------
    def salvar(self) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        dados = {"versao": 1, "proximo": self.proximo, "tarefas": [asdict(t) for t in self.tarefas]}
        (self.pasta / "quadro.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
        (self.pasta / "QUADRO.md").write_text(self.para_markdown(), encoding="utf-8")
        if self.ao_mudar:
            self.ao_mudar()

    def para_markdown(self, hoje: date | None = None) -> str:
        hoje = hoje or date.today()
        linhas = ["# Quadro", "", "Gerado a partir de `quadro.json`. Peça ao Vox para criar, mover ou editar tarefas.", ""]
        for c in COLUNAS:
            doc = [t for t in self.listar(coluna=c)]
            linhas.append(f"## {c} ({len(doc)})")
            linhas.append("")
            for t in doc:
                prazo = f" · prazo {_br(t.prazo)}" + (" (vencida)" if t.situacao_prazo(hoje) == "vencida" else "") if t.prazo else ""
                projeto = f" · {t.projeto}" if t.projeto else ""
                linhas.append(f"- [{'x' if c == 'Feito' else ' '}] **{t.id}** {t.titulo}{projeto}{prazo}")
                if t.nota:
                    linhas.append(f"  - {t.nota}")
            linhas.append("")
        return "\n".join(linhas)

    def para_painel(self, hoje: date | None = None) -> dict:
        hoje = hoje or date.today()
        feitas_recentes = sorted((t for t in self.tarefas if t.coluna == "Feito"),
                                 key=lambda t: t.atualizada, reverse=True)[:15]
        cartoes = [t for t in self.tarefas if t.coluna != "Feito"] + feitas_recentes
        return {"colunas": COLUNAS, "hoje": hoje.isoformat(),
                "tarefas": [{**asdict(t), "situacao": t.situacao_prazo(hoje)} for t in
                            sorted(cartoes, key=lambda t: (t.prazo or "9999", t.id_num))]}


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _br(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}" if iso else ""


Tarefa.id_num = property(lambda self: int(self.id[1:]) if self.id[1:].isdigit() else 0)  # type: ignore[attr-defined]


def descrever(t: Tarefa, hoje: date | None = None) -> str:
    hoje = hoje or date.today()
    partes = [f"{t.id} {t.titulo}", t.coluna]
    if t.projeto:
        partes.append(t.projeto)
    if t.prazo:
        sit = t.situacao_prazo(hoje)
        extra = {"vencida": " (vencida)", "hoje": " (hoje)"}.get(sit, "")
        partes.append(f"prazo {date.fromisoformat(t.prazo):%d/%m}{extra}")
    texto = " · ".join(partes)
    return texto + (f" — {t.nota}" if t.nota else "")
