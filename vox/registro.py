"""Registro central de ferramentas: a única fonte de risco, permissão e textos de tela.

Cada ferramenta que o Claude pode usar no Vox é declarada aqui (as nativas do
Claude Code) ou no módulo que a implementa (memória, contas, cérebro, entregas),
com `registrar(Ferramenta(...))`. O registro responde três perguntas:

1. Qual o risco? `leitura`, `escrita`, `envio` ou `execucao`.
2. Precisa perguntar? A política vem do risco (leitura = sempre; o resto =
   perguntar) e pode ser mudada pelo usuário em `[permissoes]` no config.
3. O que mostrar? A linha de atividade e o cartão de confirmação.

Ferramenta que não está no registro (um servidor MCP de terceiros, por exemplo)
é tratada como `execucao` e sempre pergunta.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

RISCOS = ("leitura", "escrita", "envio", "execucao")
POLITICAS = ("sempre", "perguntar", "nunca")
ROTULO_RISCO = {"leitura": "Leitura", "escrita": "Escrita", "envio": "Envio", "execucao": "Execução"}
PADRAO_POR_RISCO = {"leitura": "sempre", "escrita": "perguntar", "envio": "perguntar", "execucao": "perguntar"}

Texto = Callable[[dict[str, Any]], tuple[str, str]]


@dataclass(frozen=True)
class Ferramenta:
    nome: str                      # nome completo, como o Claude chama: "Bash", "mcp__vox__email_enviar"
    risco: str
    atividade: Texto               # linha curta mostrada sempre que a ferramenta é usada
    cartao: Texto | None = None    # cartão de confirmação; sem ele, usa a atividade
    padrao: str | None = None      # política padrão; sem ela, vem do risco
    sempre_na_conversa: bool = True  # o cartão oferece "sempre nesta conversa"?

    def __post_init__(self) -> None:
        if self.risco not in RISCOS:
            raise ValueError(f"{self.nome}: risco inválido {self.risco!r}")
        if self.padrao and self.padrao not in POLITICAS:
            raise ValueError(f"{self.nome}: política inválida {self.padrao!r}")

    @property
    def politica_padrao(self) -> str:
        return self.padrao or PADRAO_POR_RISCO[self.risco]

    @property
    def nome_curto(self) -> str:
        return self.nome.split("__")[-1]


REGISTRO: dict[str, Ferramenta] = {}


def registrar(*ferramentas: Ferramenta) -> None:
    for f in ferramentas:
        REGISTRO[f.nome] = f


def obter(nome: str) -> Ferramenta:
    if nome in REGISTRO:
        return REGISTRO[nome]
    return Ferramenta(nome, "execucao", lambda e, n=nome: _generico(n, e))


@dataclass
class Politica:
    """Política efetiva: padrão do registro + escolhas do usuário em [permissoes]."""

    sobrescritas: dict[str, str] = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)

    @classmethod
    def do_config(cls, permissoes: dict[str, str], legado_sem_confirmacao: list[str] | None = None) -> "Politica":
        p = cls()
        for nome in legado_sem_confirmacao or []:     # config antigo: [claude] sem_confirmacao
            p.sobrescritas[_nome_completo(nome)] = "sempre"
        for nome, valor in (permissoes or {}).items():
            valor = str(valor).strip().lower()
            if valor not in POLITICAS:
                raise ValueError(f"[permissoes] {nome} = {valor!r}: use sempre, perguntar ou nunca.")
            completo = _nome_completo(nome)
            p.sobrescritas[completo] = valor
            if valor == "sempre" and obter(completo).risco in ("envio", "execucao"):
                p.avisos.append(f"{nome} vai rodar sem confirmação, mas é uma ferramenta de "
                                f"{ROTULO_RISCO[obter(completo).risco].lower()}.")
        return p

    def decidir(self, nome: str) -> str:
        return self.sobrescritas.get(nome) or obter(nome).politica_padrao

    def livres(self, nomes: list[str]) -> list[str]:
        return [n for n in nomes if self.decidir(n) == "sempre"]

    def bloqueadas(self, nomes: list[str]) -> list[str]:
        return [n for n in nomes if self.decidir(n) == "nunca"]

    def tabela(self, nomes: list[str]) -> list[tuple[str, str, str]]:
        """(nome, risco, política) para mostrar ao usuário."""
        return [(n, obter(n).risco, self.decidir(n)) for n in sorted(nomes)]


def _nome_completo(nome: str) -> str:
    """Aceita o nome curto do config ("email_enviar") ou o completo ("mcp__vox__email_enviar")."""
    if nome in REGISTRO or nome.startswith("mcp__"):
        return nome
    candidato = f"mcp__vox__{nome}"
    return candidato if candidato in REGISTRO else nome


def resumir(entrada: dict[str, Any], limite: int = 300) -> str:
    texto = ", ".join(f"{k}: {v}" for k, v in entrada.items())
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def _generico(nome: str, entrada: dict[str, Any]) -> tuple[str, str]:
    if nome.startswith("mcp__"):
        _, servidor, curto = (nome.split("__") + ["", ""])[:3]
        return f"Usar {curto} ({servidor})", resumir(entrada)
    return f"Usar a ferramenta {nome}", resumir(entrada)


def descrever_atividade(nome: str, entrada: dict[str, Any]) -> tuple[str, str]:
    return obter(nome).atividade(entrada)


def descrever_acao(nome: str, entrada: dict[str, Any]) -> tuple[str, str]:
    f = obter(nome)
    return (f.cartao or f.atividade)(entrada)


# ---------- ferramentas nativas do Claude Code ----------
def _caminho(e: dict[str, Any]) -> str:
    return str(e.get("file_path") or e.get("path") or "")


registrar(
    Ferramenta("Read", "leitura", lambda e: ("Lendo arquivo", _caminho(e))),
    Ferramenta("Glob", "leitura", lambda e: ("Procurando arquivos", str(e.get("pattern", "")))),
    Ferramenta("Grep", "leitura", lambda e: ("Procurando texto", str(e.get("pattern", "")))),
    Ferramenta("WebSearch", "leitura", lambda e: ("Buscando na web", str(e.get("query", "")))),
    Ferramenta("WebFetch", "leitura", lambda e: ("Abrindo página", str(e.get("url", ""))),
               cartao=lambda e: ("Abrir uma página da web", str(e.get("url", "")))),
    Ferramenta("Skill", "leitura",
               lambda e: ("Usando a skill", str(e.get("skill") or e.get("command") or e.get("name") or ""))),
    Ferramenta("Write", "escrita", lambda e: ("Criando arquivo", _caminho(e)),
               cartao=lambda e: ("Criar ou substituir um arquivo", _caminho(e))),
    Ferramenta("Edit", "escrita", lambda e: ("Alterando arquivo", _caminho(e)),
               cartao=lambda e: ("Alterar um arquivo", _caminho(e))),
    Ferramenta("Bash", "execucao", lambda e: ("Comando", str(e.get("command", "")).strip()),
               cartao=lambda e: ("Executar um comando", str(e.get("command", "")).strip())),
)
