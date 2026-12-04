"""Carrega o config.toml em dataclasses tipadas."""

from __future__ import annotations

import sys
from typing import Any
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10
    import tomli as tomllib


@dataclass
class ClaudeCfg:
    modelo: str = "sonnet"
    ferramentas: list[str] = field(default_factory=lambda: ["WebSearch", "WebFetch"])
    # Subconjunto de `ferramentas` que roda sem pedir confirmação na interface.
    # Legado (até a v0.7): ferramentas sem confirmação. Hoje use [permissoes]; ainda é respeitado.
    sem_confirmacao: list[str] = field(default_factory=list)
    workspace: str = "workspace"


@dataclass
class MemoriaCfg:
    retomar_sessao: bool = True
    pasta_dados: str = "dados"


@dataclass
class SttCfg:
    modelo: str = "small"
    idioma: str = "pt"
    dispositivo: str = "auto"


@dataclass
class MicCfg:
    taxa_amostragem: int = 16000
    # Índice (python -m vox.diagnostico_mic) ou trecho do nome. Vazio = padrão do Windows.
    dispositivo: int | str = ""
    # Canal a usar em microfones de matriz (1 = primeiro). 0 = mistura todos.
    canal: int = 0
    # Ganho por software em dB, para microfones com nível muito baixo.
    ganho_db: float = 0.0
    vad_agressividade: int = 2
    silencio_fim_ms: int = 800
    duracao_max_s: int = 30


@dataclass
class AtivacaoCfg:
    # "botao": fala só quando você clica no microfone. "palavra": o microfone fica
    # aberto e o Vox atende quando você diz o nome dele ("Vox, que horas são?").
    modo: str = "botao"
    palavras: list[str] = field(default_factory=lambda: ["vox", "voks", "vocs", "vós"])
    # Modelo pequeno, só para reconhecer o nome (o comando usa o modelo de [stt]).
    modelo: str = "tiny"
    # Interromper o Vox enquanto ele fala: "palavra" (dizer "Vox"), "voz" (qualquer
    # fala; só com fone de ouvido, senão ele se interrompe sozinho) ou "nao".
    interromper: str = "palavra"
    # Depois de "Vox" sozinho, quanto tempo esperar o comando.
    espera_comando_s: float = 8.0


def _fontes_padrao() -> list[dict[str, str]]:
    from .noticias import FONTES_PADRAO

    return [dict(f) for f in FONTES_PADRAO]


@dataclass
class NoticiasCfg:
    # Feeds RSS/Atom: [[noticias.fontes]] com nome, categoria e url. Sem nenhum, usa os padrão.
    fontes: list[dict[str, str]] = field(default_factory=_fontes_padrao)
    por_categoria: int = 8
    validade_min: int = 20      # reaproveita o que já baixou por esse tempo


@dataclass
class LocalCfg:
    # Modelo local (Ollama). Escolha com: python -m vox --testar-local
    host: str = "http://localhost:11434"
    modelo: str = "qwen2.5:3b"
    modelo_automacoes: str = ""     # vazio = o mesmo; automações toleram um modelo maior e mais lento
    timeout_s: float = 180.0


@dataclass
class AutomacoesCfg:
    rotina_manha: str = "08:00"     # "" desliga
    dias: list[str] = field(default_factory=lambda: ["seg", "ter", "qua", "qui", "sex"])
    emails_intervalo_min: int = 10
    # [[automacoes.email]]: nome, remetentes (trechos), assunto (palavras), contas (opcional)
    email: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class TtsCfg:
    voz: str = "vozes/pt_BR-faber-medium.onnx"
    velocidade: float = 1.0


@dataclass
class ContasCfg:
    fuso: str = "America/Sao_Paulo"
    google_credenciais: str = "dados/google-oauth.json"
    microsoft_client_id: str = ""
    # Conta corporativa (Microsoft 365), somente leitura. App próprio, multilocatário.
    trabalho_client_id: str = ""
    # "organizations" aceita qualquer empresa; pode ser o ID do diretório da empresa.
    trabalho_locatario: str = "organizations"


@dataclass
class CerebroCfg:
    # Projetos e conversas importados do Claude. Fica dentro do workspace para o
    # Claude Code do Vox enxergar (e fora do Git: veja .gitignore).
    pasta: str = "workspace/cerebro"


@dataclass
class GuiCfg:
    tela_cheia: bool = True


@dataclass
class Config:
    nome: str = "Vox"
    claude: ClaudeCfg = field(default_factory=ClaudeCfg)
    stt: SttCfg = field(default_factory=SttCfg)
    mic: MicCfg = field(default_factory=MicCfg)
    tts: TtsCfg = field(default_factory=TtsCfg)
    gui: GuiCfg = field(default_factory=GuiCfg)
    memoria: MemoriaCfg = field(default_factory=MemoriaCfg)
    contas: ContasCfg = field(default_factory=ContasCfg)
    cerebro: CerebroCfg = field(default_factory=CerebroCfg)
    ativacao: AtivacaoCfg = field(default_factory=AtivacaoCfg)
    noticias: NoticiasCfg = field(default_factory=NoticiasCfg)
    local: LocalCfg = field(default_factory=LocalCfg)
    automacoes: AutomacoesCfg = field(default_factory=AutomacoesCfg)
    # [permissoes]: ferramenta -> "sempre" | "perguntar" | "nunca" (veja vox/registro.py)
    permissoes: dict[str, str] = field(default_factory=dict)
    raiz: Path = field(default_factory=Path.cwd)

    def caminho(self, relativo: str) -> Path:
        p = Path(relativo)
        return p if p.is_absolute() else (self.raiz / p)


def _mesclar(base: dict, extra: dict) -> dict:
    """Mescla tabelas TOML: o que está em `extra` vence, seção por seção."""
    saida = dict(base)
    for chave, valor in extra.items():
        if isinstance(valor, dict) and isinstance(saida.get(chave), dict):
            saida[chave] = _mesclar(saida[chave], valor)
        else:
            saida[chave] = valor
    return saida


DICAS = {
    ("automacoes", "nome"): "as linhas de uma regra de e-mail precisam do cabeçalho [[automacoes.email]] antes delas",
    ("automacoes", "remetentes"): "as linhas de uma regra de e-mail precisam do cabeçalho [[automacoes.email]] antes delas",
    ("automacoes", "assunto"): "as linhas de uma regra de e-mail precisam do cabeçalho [[automacoes.email]] antes delas",
    ("noticias", "url"): "cada fonte precisa do cabeçalho [[noticias.fontes]] antes de nome, categoria e url",
}


def _secao(classe, dados: dict, nome: str, avisos: list[str]):
    """Monta a seção ignorando chaves desconhecidas, com um aviso claro em vez de quebrar."""
    valores = dados.get(nome, {})
    if not isinstance(valores, dict):
        avisos.append(f"[{nome}] deveria ser uma seção; ignorada.")
        return classe()
    campos = set(classe.__dataclass_fields__)
    estranhas = [k for k in valores if k not in campos]
    for k in estranhas:
        dica = DICAS.get((nome, k), f"essa opção não existe em [{nome}]")
        avisos.append(f"[{nome}] {k} ignorado: {dica}.")
    try:
        return classe(**{k: v for k, v in valores.items() if k in campos})
    except (TypeError, ValueError) as erro:
        avisos.append(f"[{nome}] inválida ({erro}); usando os valores padrão.")
        return classe()


def carregar(caminho: str | Path = "config.toml") -> Config:
    """Lê config.toml (padrões, no Git) e, por cima, config.local.toml (seus ajustes, fora do Git)."""
    caminho = Path(caminho).resolve()
    dados: dict = {}
    if caminho.exists():
        dados = tomllib.loads(caminho.read_text(encoding="utf-8"))
    local = caminho.with_name(caminho.stem + ".local" + caminho.suffix)
    if local.exists():
        dados = _mesclar(dados, tomllib.loads(local.read_text(encoding="utf-8")))
    if not dados:
        return Config(raiz=caminho.parent)
    avisos: list[str] = []
    noticias = dict(dados.get("noticias", {}))
    if not noticias.get("fontes"):
        noticias.pop("fontes", None)     # sem fontes próprias, usa as padrão
    cfg = Config(
        nome=dados.get("assistente", {}).get("nome", "Vox"),
        claude=_secao(ClaudeCfg, dados, "claude", avisos),
        stt=_secao(SttCfg, dados, "stt", avisos),
        mic=_secao(MicCfg, dados, "microfone", avisos),
        tts=_secao(TtsCfg, dados, "tts", avisos),
        gui=_secao(GuiCfg, dados, "interface", avisos),
        memoria=_secao(MemoriaCfg, dados, "memoria", avisos),
        contas=_secao(ContasCfg, dados, "contas", avisos),
        cerebro=_secao(CerebroCfg, dados, "cerebro", avisos),
        ativacao=_secao(AtivacaoCfg, dados, "ativacao", avisos),
        local=_secao(LocalCfg, dados, "local", avisos),
        automacoes=_secao(AutomacoesCfg, dados, "automacoes", avisos),
        noticias=_secao(NoticiasCfg, {"noticias": noticias}, "noticias", avisos),
        permissoes={str(k): str(v) for k, v in dados.get("permissoes", {}).items()},
        raiz=caminho.parent,
    )
    for aviso in avisos:
        print(f"[vox] Config: {aviso}")
    return cfg
