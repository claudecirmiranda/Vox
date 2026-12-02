"""Carrega o config.toml em dataclasses tipadas."""

from __future__ import annotations

import sys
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
    return Config(
        nome=dados.get("assistente", {}).get("nome", "Vox"),
        claude=ClaudeCfg(**dados.get("claude", {})),
        stt=SttCfg(**dados.get("stt", {})),
        mic=MicCfg(**dados.get("microfone", {})),
        tts=TtsCfg(**dados.get("tts", {})),
        gui=GuiCfg(**dados.get("interface", {})),
        memoria=MemoriaCfg(**dados.get("memoria", {})),
        contas=ContasCfg(**dados.get("contas", {})),
        cerebro=CerebroCfg(**dados.get("cerebro", {})),
        permissoes={str(k): str(v) for k, v in dados.get("permissoes", {}).items()},
        raiz=caminho.parent,
    )
