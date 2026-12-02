"""Monitor de uso: quanto do plano as sessões do Vox estão consumindo.

Duas fontes, ambas vindas do próprio Agent SDK:

1. **Limites do plano** (RateLimitEvent): percentual usado da janela de 5 horas
   e da semana, e quando cada uma reinicia. É o número que importa no plano
   Pro/Max. O SDK envia esse evento junto das respostas; quando ele não vem,
   o painel mostra o último valor conhecido e a hora em que foi lido.
2. **Registro por resposta** (ResultMessage): tokens de entrada/saída/cache,
   buscas na web e o custo equivalente em API. No plano você não paga esse
   valor; ele serve para comparar o peso de cada conversa.

Atenção: os campos de custo e tokens do ResultMessage são TOTAIS ACUMULADOS da
conexão, não o valor da resposta. Por isso os tokens são contados chamada a
chamada a partir do streaming (ContadorDeTurno) e o custo é a diferença entre
um total e o anterior. A v0.4.0 somava os totais e inflava os números; essas
linhas antigas (sem "v": 2) são ignoradas.

Tudo fica em arquivos locais na pasta de dados: `uso.jsonl` (uma linha por
resposta) e `limites.json`.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

VERSAO_REGISTRO = 2

NOMES_LIMITE = {
    "five_hour": "Janela de 5 horas",
    "seven_day": "Semana",
    "seven_day_opus": "Semana (Opus)",
    "seven_day_sonnet": "Semana (Sonnet)",
    "overage": "Uso extra",
}


class MonitorDeUso:
    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.arquivo_uso = pasta / "uso.jsonl"
        self.arquivo_limites = pasta / "limites.json"
        self.sessao_atual: str | None = None
        self._inicio_sessao = time.time()

    # ---------- registro ----------
    def iniciar_conexao(self, nova: bool) -> None:
        """Zera a base do custo acumulado. Numa sessão retomada, o total inicial
        é desconhecido: o custo da primeira resposta fica em branco."""
        self._custo_base = 0.0 if nova else None

    def reiniciar_conversa(self) -> None:
        """A conversa foi limpa no meio da conexão (ConversationResetMessage)."""
        self._custo_base = 0.0

    def _custo_da_resposta(self, total: float | None) -> float | None:
        if total is None:
            return None
        base = getattr(self, "_custo_base", 0.0)
        self._custo_base = total
        if base is None:
            return None
        delta = total - base
        return round(total if delta < 0 else delta, 6)

    def registrar_resposta(self, sessao: str | None, tokens: dict[str, int], custo_total: float | None,
                           duracao_ms: int | None = None, agora: float | None = None) -> dict[str, Any]:
        """Grava uma linha por resposta. `tokens` vem do ContadorDeTurno; `custo_total`
        é o total acumulado informado pelo ResultMessage."""
        linha = {
            "v": VERSAO_REGISTRO,
            "ts": agora or time.time(),
            "sessao": sessao,
            "custo_usd": self._custo_da_resposta(custo_total),
            "duracao_ms": duracao_ms,
            "chamadas": tokens.get("chamadas", 0),
            "entrada": tokens.get("entrada", 0),
            "saida": tokens.get("saida", 0),
            "cache_leitura": tokens.get("cache_leitura", 0),
            "cache_escrita": tokens.get("cache_escrita", 0),
            "buscas_web": tokens.get("buscas_web", 0),
        }
        self.pasta.mkdir(parents=True, exist_ok=True)
        with self.arquivo_uso.open("a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
        return linha

    def registrar_limite(self, info: Any, agora: float | None = None) -> None:
        """Atualiza limites.json a partir de um RateLimitInfo."""
        tipo = getattr(info, "rate_limit_type", None) or "desconhecido"
        limites = self._ler_limites()
        anterior = limites.get(tipo, {})
        utilizacao = getattr(info, "utilization", None)
        limites[tipo] = {
            "status": getattr(info, "status", None),
            # alguns eventos chegam sem percentual: mantém o último conhecido
            "utilizacao": utilizacao if utilizacao is not None else anterior.get("utilizacao"),
            "reinicia_em": getattr(info, "resets_at", None) or anterior.get("reinicia_em"),
            "lido_em": agora or time.time(),
            "bruto": getattr(info, "raw", None),   # evento original, para diagnóstico
        }
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.arquivo_limites.write_text(json.dumps(limites, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- leitura ----------
    def resumo(self, agora: float | None = None) -> dict[str, Any]:
        agora = agora or time.time()
        linhas = self._ler_uso()
        hoje = datetime.fromtimestamp(agora).date()
        inicio_semana = agora - 7 * 86400

        def agregado(filtro) -> dict[str, Any]:
            sel = [l for l in linhas if filtro(l)]
            return {
                "respostas": len(sel),
                "tokens_entrada": sum(l["entrada"] + l["cache_leitura"] + l["cache_escrita"] for l in sel),
                "tokens_saida": sum(l["saida"] for l in sel),
                "buscas_web": sum(l["buscas_web"] for l in sel),
                "custo_equivalente_usd": round(sum(l["custo_usd"] or 0 for l in sel), 4),
                # alguma resposta sem custo conhecido (1ª resposta de uma sessão retomada)
                "custo_parcial": any(l["custo_usd"] is None for l in sel),
            }

        por_dia = []
        for d in range(6, -1, -1):
            dia = hoje - timedelta(days=d)
            ag = agregado(lambda l, dia=dia: datetime.fromtimestamp(l["ts"]).date() == dia)
            por_dia.append({"dia": dia.isoformat(), "respostas": ag["respostas"],
                            "custo_equivalente_usd": ag["custo_equivalente_usd"]})

        limites = []
        for tipo, v in self._ler_limites().items():
            if v.get("utilizacao") is None and not v.get("status"):
                continue
            reinicia = v.get("reinicia_em")
            if reinicia and reinicia < agora:  # a janela já virou: o valor guardado não vale mais
                v = {**v, "utilizacao": None, "status": None}
            limites.append({
                "tipo": tipo,
                "nome": NOMES_LIMITE.get(tipo, tipo),
                "utilizacao": v.get("utilizacao"),
                "status": v.get("status"),
                "reinicia_em": reinicia,
                "lido_em": v.get("lido_em"),
            })
        ordem = list(NOMES_LIMITE)
        limites.sort(key=lambda x: ordem.index(x["tipo"]) if x["tipo"] in ordem else 99)

        return {
            "sessao": agregado(lambda l: self.sessao_atual is not None and l["sessao"] == self.sessao_atual),
            "hoje": agregado(lambda l: datetime.fromtimestamp(l["ts"]).date() == hoje),
            "semana": agregado(lambda l: l["ts"] >= inicio_semana),
            "por_dia": por_dia,
            "limites": limites,
        }

    def _ler_uso(self) -> list[dict[str, Any]]:
        if not self.arquivo_uso.exists():
            return []
        linhas = []
        for texto in self.arquivo_uso.read_text(encoding="utf-8").splitlines():
            try:
                linha = json.loads(texto)
            except ValueError:
                continue  # linha corrompida não derruba o painel
            if linha.get("v") == VERSAO_REGISTRO:   # ignora registros inflados da v0.4.0
                linhas.append(linha)
        return linhas

    def _ler_limites(self) -> dict[str, Any]:
        try:
            return json.loads(self.arquivo_limites.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


class ContadorDeTurno:
    """Soma os tokens de cada chamada à API a partir dos eventos do streaming.

    `message_start` traz os tokens de entrada (e de cache) daquela chamada;
    `message_delta` traz a contagem de saída, que cresce até o fim da mensagem.
    Uma resposta com ferramentas faz várias chamadas: todas entram na soma.
    """

    def __init__(self) -> None:
        self.total = {"chamadas": 0, "entrada": 0, "saida": 0, "cache_leitura": 0,
                      "cache_escrita": 0, "buscas_web": 0}
        self._saida_msg = 0
        self._buscas_msg = 0

    def alimentar(self, ev: dict[str, Any]) -> None:
        tipo = ev.get("type")
        if tipo == "message_start":
            u = (ev.get("message") or {}).get("usage") or {}
            self.total["chamadas"] += 1
            self.total["entrada"] += u.get("input_tokens") or 0
            self.total["cache_leitura"] += u.get("cache_read_input_tokens") or 0
            self.total["cache_escrita"] += u.get("cache_creation_input_tokens") or 0
            self._saida_msg = u.get("output_tokens") or 0
            self._buscas_msg = 0
        elif tipo == "message_delta":
            u = ev.get("usage") or {}
            if u.get("output_tokens") is not None:
                self._saida_msg = u["output_tokens"]
            buscas = (u.get("server_tool_use") or {}).get("web_search_requests")
            if buscas is not None:
                self._buscas_msg = buscas
        elif tipo == "message_stop":
            self.total["saida"] += self._saida_msg
            self.total["buscas_web"] += self._buscas_msg
            self._saida_msg = self._buscas_msg = 0

    def resultado(self) -> dict[str, int]:
        # mensagem interrompida antes do message_stop ainda conta o que saiu
        r = dict(self.total)
        r["saida"] += self._saida_msg
        r["buscas_web"] += self._buscas_msg
        return r
