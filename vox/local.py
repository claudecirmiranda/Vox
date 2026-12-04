"""Modelo local via Ollama (http://localhost:11434 por padrão).

O Vox usa o modelo local sempre que dá e deixa o Claude para o que ele não
consegue. Aqui fica só o cliente: perguntar, checar se está no ar e listar os
modelos. Se o Ollama não responder, quem chama decide o plano B (nas
automações, um texto montado sem modelo; nunca o Claude escondido).

    ollama pull qwen2.5:3b     # exemplo; escolha com python -m vox --testar-local
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any


class LocalIndisponivel(Exception):
    """Ollama fora do ar, modelo não baixado ou resposta inválida."""


@dataclass
class Resposta:
    texto: str
    segundos: float
    tokens: int = 0


class ModeloLocal:
    def __init__(self, host: str = "http://localhost:11434", modelo: str = "qwen2.5:3b",
                 timeout_s: float = 180.0, contexto: int = 4096) -> None:
        self.host = host.rstrip("/")
        self.modelo = modelo
        self.timeout_s = timeout_s
        self.contexto = contexto

    @property
    def pensa(self) -> bool:
        nome = self.modelo.lower()
        return nome.startswith(("qwen3", "deepseek-r1", "magistral", "gpt-oss")) or "think" in nome

    async def disponivel(self) -> bool:
        try:
            return self.modelo in await self.modelos()
        except LocalIndisponivel:
            return False

    async def modelos(self) -> list[str]:
        import aiohttp

        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as s:
                async with s.get(f"{self.host}/api/tags") as r:
                    r.raise_for_status()
                    dados = await r.json()
        except Exception as erro:
            raise LocalIndisponivel(f"Ollama não respondeu em {self.host}: {erro.__class__.__name__}") from erro
        nomes = []
        for m in dados.get("models", []):
            nome = m.get("name") or m.get("model") or ""
            nomes += [nome, nome.removesuffix(":latest")]
        return nomes

    async def perguntar(self, mensagem: str, sistema: str = "", json_saida: bool = False,
                        temperatura: float = 0.3) -> Resposta:
        """Uma pergunta, sem ferramentas. `json_saida` pede ao Ollama um JSON válido."""
        import aiohttp

        corpo: dict[str, Any] = {
            "model": self.modelo, "stream": False,
            "messages": ([{"role": "system", "content": sistema}] if sistema else [])
                        + [{"role": "user", "content": mensagem}],
            "options": {"temperature": temperatura, "num_ctx": self.contexto},
            "keep_alive": "5m",   # libera a memória alguns minutos depois de usar
        }
        if json_saida:
            corpo["format"] = "json"
        if self.pensa:
            corpo["think"] = False   # modelos que "pensam" (Qwen 3, DeepSeek R1): resposta direta, bem mais rápida
        t0 = time.perf_counter()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout_s)) as s:
                async with s.post(f"{self.host}/api/chat", json=corpo) as r:
                    if r.status == 404:
                        raise LocalIndisponivel(f"Modelo {self.modelo} não encontrado. Rode: ollama pull {self.modelo}")
                    r.raise_for_status()
                    dados = await r.json()
        except LocalIndisponivel:
            raise
        except Exception as erro:
            raise LocalIndisponivel(f"Falha no modelo local: {erro.__class__.__name__}: {erro}") from erro
        texto = ((dados.get("message") or {}).get("content") or "")
        texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.S).strip()   # se o raciocínio vier no texto
        if not texto:
            raise LocalIndisponivel("O modelo local devolveu uma resposta vazia.")
        if json_saida:
            try:
                json.loads(texto)
            except json.JSONDecodeError as erro:
                raise LocalIndisponivel("O modelo local não devolveu um JSON válido.") from erro
        return Resposta(texto, time.perf_counter() - t0, int(dados.get("eval_count") or 0))
