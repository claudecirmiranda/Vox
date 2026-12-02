"""Contas de agenda e e-mail (Google e Microsoft) reunidas numa visão só.

Os ids que o Claude recebe levam o prefixo da conta ("google:abc123",
"microsoft:AAMk..."), para que ler, responder ou criar caia na conta certa.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..config import Config
from .base import Email, ErroConta, Evento


class Contas:
    def __init__(self, cfg: Config, requisitar=None) -> None:
        from .base import requisitar_http
        from .google import ContaGoogle
        from .microsoft import ContaMicrosoft

        c = cfg.contas
        pasta = cfg.caminho(cfg.memoria.pasta_dados)
        req = requisitar or requisitar_http
        self.fuso_nome = c.fuso
        self.fuso = ZoneInfo(c.fuso)
        self.todas = {
            "google": ContaGoogle(pasta, cfg.caminho(c.google_credenciais), c.fuso, req),
            "microsoft": ContaMicrosoft(pasta, c.microsoft_client_id, c.fuso, req),
            "trabalho": ContaMicrosoft(pasta, c.trabalho_client_id, c.fuso, req, nome="trabalho",
                                       rotulo="Trabalho", somente_leitura=True,
                                       autoridade=f"https://login.microsoftonline.com/{c.trabalho_locatario}"),
        }

    # ---------- estado ----------
    def conectadas(self) -> list[Any]:
        return [c for c in self.todas.values() if c.conectada]

    def status(self) -> list[dict[str, Any]]:
        return [{"nome": c.nome, "rotulo": c.rotulo, "conectada": c.conectada, "endereco": c.endereco,
                 "somente_leitura": getattr(c, "somente_leitura", False)}
                for c in self.todas.values()]

    def _conta(self, nome: str):
        nome = (nome or "").strip().lower()
        conta = self.todas.get(nome)
        if not conta:
            raise ErroConta(f"Conta desconhecida: {nome or '(vazia)'}. Use google, microsoft ou trabalho.")
        if not conta.conectada:
            raise ErroConta(f"A conta {conta.rotulo} não está conectada. Rode: python -m vox --conectar {conta.nome}")
        return conta

    def _separar(self, id_composto: str) -> tuple[Any, str]:
        if ":" not in id_composto:
            raise ErroConta("Id inválido: use o id completo devolvido pela lista (ex.: google:abc123).")
        nome, id_ = id_composto.split(":", 1)
        return self._conta(nome), id_

    async def _em_todas(self, metodo: str, *args: Any, conta: str = "", **kw: Any) -> tuple[list[Any], list[str]]:
        alvo = [self._conta(conta)] if conta else self.conectadas()
        if not alvo:
            raise ErroConta("Nenhuma conta conectada. Rode: python -m vox --conectar google (ou microsoft)")
        resultados = await asyncio.gather(*(getattr(c, metodo)(*args, **kw) for c in alvo), return_exceptions=True)
        itens, erros = [], []
        for c, r in zip(alvo, resultados):
            if isinstance(r, Exception):
                erros.append(f"{c.rotulo}: {r}")
            else:
                itens.extend(r)
        return itens, erros

    # ---------- agenda ----------
    async def agenda(self, dia: date, dias: int = 1, conta: str = "") -> tuple[list[Evento], list[str]]:
        inicio = datetime.combine(dia, time(), self.fuso)
        eventos, erros = await self._em_todas("listar_eventos", inicio, inicio + timedelta(days=dias), conta=conta)
        return sorted(eventos, key=lambda e: (e.inicio, not e.dia_inteiro)), erros

    async def criar_evento(self, conta: str, titulo: str, inicio: datetime, fim: datetime,
                           local: str = "", descricao: str = "") -> Evento:
        return await self._conta(conta).criar_evento(titulo, inicio, fim, local, descricao)

    # ---------- e-mail ----------
    async def emails(self, consulta: str = "", nao_lidos: bool = False, maximo: int = 10,
                     conta: str = "") -> tuple[list[Email], list[str]]:
        emails, erros = await self._em_todas("listar_emails", consulta, nao_lidos, maximo, conta=conta)
        emails.sort(key=lambda e: e.data or datetime.min.replace(tzinfo=self.fuso), reverse=True)
        return emails[:maximo * max(1, len(self.conectadas()))], erros

    async def ler_email(self, id_composto: str):
        conta, id_ = self._separar(id_composto)
        return await conta.ler_email(id_)

    def _agrupar(self, ids_compostos: list[str]) -> list[tuple[Any, list[str]]]:
        """Separa ids de contas diferentes: cada conta recebe só os seus."""
        grupos: dict[str, tuple[Any, list[str]]] = {}
        for composto in ids_compostos:
            conta, id_ = self._separar(composto)
            grupos.setdefault(conta.nome, (conta, []))[1].append(id_)
        return list(grupos.values())

    async def marcar_lido(self, ids_compostos: list[str], lido: bool = True) -> int:
        grupos = self._agrupar(ids_compostos)
        await asyncio.gather(*(c.marcar_lido(ids, lido) for c, ids in grupos))
        return sum(len(ids) for _, ids in grupos)

    async def organizar(self, ids_compostos: list[str], acao: str) -> int:
        if acao not in ("arquivar", "spam"):
            raise ErroConta(f"Ação desconhecida: {acao}. Use arquivar ou spam.")
        grupos = self._agrupar(ids_compostos)
        await asyncio.gather(*(c.organizar(ids, acao) for c, ids in grupos))
        return sum(len(ids) for _, ids in grupos)

    async def criar_rascunho(self, conta: str, para: str, assunto: str, corpo: str, responder_a: str = "") -> str:
        # numa resposta, a conta vem do próprio id do e-mail original
        c, resp = self._separar(responder_a) if responder_a else (self._conta(conta), "")
        return await c.criar_rascunho(para, assunto, corpo, resp)

    async def enviar_email(self, conta: str, para: str, assunto: str, corpo: str, responder_a: str = "") -> str:
        # numa resposta, a conta vem do próprio id do e-mail original
        c, resp = self._separar(responder_a) if responder_a else (self._conta(conta), "")
        return await c.enviar_email(para, assunto, corpo, resp)


__all__ = ["Contas", "ErroConta"]
