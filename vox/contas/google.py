"""Conta Google: Gmail e Google Agenda pelas APIs REST oficiais.

Autorização: OAuth para aplicativo de desktop. Você cria um "ID do cliente
OAuth" (tipo App para computador) no Google Cloud, baixa o JSON e roda
`python -m vox --conectar google`. O navegador abre, você autoriza, e o token
fica em dados/contas/google.json. Veja CONTAS.md.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import date, datetime, time
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .base import (ArmazemDeToken, Email, EmailCompleto, ErroConta, Evento, Requisitar,
                   requisitar_http, texto_de_html)

ESCOPOS = [
    "https://www.googleapis.com/auth/gmail.modify",       # ler e mudar marcadores (lido, arquivo, spam); não apaga
    "https://www.googleapis.com/auth/gmail.compose",      # rascunhos e envio
    "https://www.googleapis.com/auth/calendar.events",    # ler e criar eventos
]
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
AGENDA = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


class ContaGoogle:
    nome = "google"
    rotulo = "Google"

    def __init__(self, pasta_dados: Path, arquivo_credenciais: Path, fuso: str,
                 requisitar: Requisitar = requisitar_http) -> None:
        self.armazem = ArmazemDeToken(pasta_dados, self.nome)
        self.arquivo_credenciais = arquivo_credenciais
        self.fuso = ZoneInfo(fuso)
        self._req = requisitar
        self._credenciais = None

    # ---------- autorização ----------
    @property
    def conectada(self) -> bool:
        return self.armazem.ler() is not None

    @property
    def endereco(self) -> str:
        return (self.armazem.ler() or {}).get("endereco", "")

    def autorizar(self) -> str:
        """Fluxo interativo (abre o navegador). Roda uma vez, pelo terminal."""
        from google_auth_oauthlib.flow import InstalledAppFlow

        if not self.arquivo_credenciais.exists():
            raise ErroConta(f"Arquivo do cliente OAuth não encontrado: {self.arquivo_credenciais}. Veja CONTAS.md.")
        fluxo = InstalledAppFlow.from_client_secrets_file(str(self.arquivo_credenciais), ESCOPOS)
        cred = fluxo.run_local_server(port=0, prompt="consent", open_browser=True)
        dados = {"token": _cred_para_dict(cred)}
        self._credenciais = cred
        self.armazem.gravar(dados)
        perfil = asyncio.run(self._req("GET", f"{GMAIL}/profile", cred.token))
        dados["endereco"] = perfil.get("emailAddress", "")
        self.armazem.gravar(dados)
        return dados["endereco"]

    async def _token(self) -> str:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        if self._credenciais is None:
            dados = self.armazem.ler()
            if not dados:
                raise ErroConta("Conta Google não conectada. Rode: python -m vox --conectar google")
            concedidos = set(dados["token"].get("scopes") or [])
            faltando = [e.rsplit("/", 1)[-1] for e in ESCOPOS if concedidos and e not in concedidos]
            if faltando:
                raise ErroConta("O Vox precisa de uma permissão nova do Google (" + ", ".join(faltando) + "). "
                                "Rode uma vez: python -m vox --conectar google")
            self._credenciais = Credentials.from_authorized_user_info(dados["token"], ESCOPOS)
        cred = self._credenciais
        if not cred.valid:
            try:
                await asyncio.to_thread(cred.refresh, Request())
            except Exception as erro:
                raise ErroConta(f"Não foi possível renovar o acesso ao Google ({erro}). "
                                "Rode de novo: python -m vox --conectar google") from erro
            dados = self.armazem.ler() or {}
            dados["token"] = _cred_para_dict(cred)
            self.armazem.gravar(dados)
        return cred.token

    async def _get(self, url: str, **params: Any) -> dict[str, Any]:
        return await self._req("GET", url, await self._token(), params=params or None)

    async def _post(self, url: str, corpo: dict[str, Any]) -> dict[str, Any]:
        return await self._req("POST", url, await self._token(), corpo=corpo)

    # ---------- agenda ----------
    async def listar_eventos(self, inicio: datetime, fim: datetime) -> list[Evento]:
        r = await self._get(AGENDA, timeMin=inicio.isoformat(), timeMax=fim.isoformat(),
                            singleEvents="true", orderBy="startTime", maxResults="100")
        return [ev for ev in (self._evento(i) for i in r.get("items", [])) if ev]

    def _evento(self, item: dict[str, Any]) -> Evento | None:
        if item.get("status") == "cancelled":
            return None
        ini, fim = item.get("start", {}), item.get("end", {})
        if "date" in ini:   # evento de dia inteiro
            d0, d1 = date.fromisoformat(ini["date"]), date.fromisoformat(fim.get("date", ini["date"]))
            return Evento(self.nome, item.get("id", ""), item.get("summary", "(sem título)"),
                          datetime.combine(d0, time(), self.fuso), datetime.combine(d1, time(), self.fuso),
                          dia_inteiro=True, local=item.get("location", ""))
        return Evento(self.nome, item.get("id", ""), item.get("summary", "(sem título)"),
                      datetime.fromisoformat(ini["dateTime"]).astimezone(self.fuso),
                      datetime.fromisoformat(fim["dateTime"]).astimezone(self.fuso),
                      local=item.get("location", ""))

    async def criar_evento(self, titulo: str, inicio: datetime, fim: datetime,
                           local: str = "", descricao: str = "") -> Evento:
        corpo: dict[str, Any] = {
            "summary": titulo,
            "start": {"dateTime": inicio.isoformat(), "timeZone": str(self.fuso)},
            "end": {"dateTime": fim.isoformat(), "timeZone": str(self.fuso)},
        }
        if local:
            corpo["location"] = local
        if descricao:
            corpo["description"] = descricao
        return self._evento(await self._post(AGENDA, corpo))

    # ---------- e-mail ----------
    async def listar_emails(self, consulta: str = "", nao_lidos: bool = False, maximo: int = 10) -> list[Email]:
        q = " ".join(p for p in ["in:inbox", "is:unread" if nao_lidos else "", consulta] if p)
        r = await self._get(f"{GMAIL}/messages", q=q, maxResults=str(maximo))
        ids = [m["id"] for m in r.get("messages", [])]
        detalhes = await asyncio.gather(*(
            self._get(f"{GMAIL}/messages/{i}", format="metadata", metadataHeaders=["From", "Subject", "Date"])
            for i in ids))
        return [self._email(d) for d in detalhes]

    def _email(self, d: dict[str, Any]) -> Email:
        h = _cabecalhos(d)
        return Email(self.nome, d.get("id", ""), _remetente(h.get("from", "")), h.get("subject", "(sem assunto)"),
                     _data(h.get("date"), d.get("internalDate"), self.fuso),
                     trecho=d.get("snippet", ""), nao_lido="UNREAD" in d.get("labelIds", []))

    async def ler_email(self, id_: str) -> EmailCompleto:
        d = await self._get(f"{GMAIL}/messages/{id_}", format="full")
        base = self._email(d)
        h = _cabecalhos(d)
        return EmailCompleto(**base.__dict__, para=[a.strip() for a in h.get("to", "").split(",") if a.strip()],
                             corpo=_corpo(d.get("payload", {})), message_id=h.get("message-id", ""),
                             thread_id=d.get("threadId", ""))

    async def _mensagem(self, para: str, assunto: str, corpo: str, responder_a: str = "") -> dict[str, Any]:
        msg = EmailMessage()
        msg["To"] = para
        msg["From"] = self.endereco or "me"
        thread = ""
        if responder_a:
            original = await self.ler_email(responder_a)
            thread = original.thread_id
            if original.message_id:
                msg["In-Reply-To"] = original.message_id
                msg["References"] = original.message_id
            if not assunto:
                assunto = original.assunto if original.assunto.lower().startswith("re:") else f"Re: {original.assunto}"
        msg["Subject"] = assunto
        msg.set_content(corpo)
        bruto = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        return {"raw": bruto, **({"threadId": thread} if thread else {})}

    async def marcar_lido(self, ids: list[str], lido: bool = True) -> None:
        mudanca = {"removeLabelIds": ["UNREAD"]} if lido else {"addLabelIds": ["UNREAD"]}
        await self._post(f"{GMAIL}/messages/batchModify", {"ids": ids, **mudanca})

    async def organizar(self, ids: list[str], acao: str) -> None:
        mudancas = {
            "arquivar": {"removeLabelIds": ["INBOX"]},
            "spam": {"addLabelIds": ["SPAM"], "removeLabelIds": ["INBOX"]},
        }
        await self._post(f"{GMAIL}/messages/batchModify", {"ids": ids, **mudancas[acao]})

    async def criar_rascunho(self, para: str, assunto: str, corpo: str, responder_a: str = "") -> str:
        r = await self._post(f"{GMAIL}/drafts", {"message": await self._mensagem(para, assunto, corpo, responder_a)})
        return r.get("id", "")

    async def enviar_email(self, para: str, assunto: str, corpo: str, responder_a: str = "") -> str:
        r = await self._post(f"{GMAIL}/messages/send", await self._mensagem(para, assunto, corpo, responder_a))
        return r.get("id", "")


# ---------- auxiliares ----------
def _cred_para_dict(cred: Any) -> dict[str, Any]:
    import json

    return json.loads(cred.to_json())


def _cabecalhos(d: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in d.get("payload", {}).get("headers", [])}


def _remetente(valor: str) -> str:
    nome, endereco = parseaddr(valor)
    return f"{nome} <{endereco}>" if nome and endereco else (endereco or valor)


def _data(cabecalho: str | None, interno: str | None, fuso: ZoneInfo) -> datetime | None:
    if interno:
        return datetime.fromtimestamp(int(interno) / 1000, fuso)
    try:
        return parsedate_to_datetime(cabecalho).astimezone(fuso) if cabecalho else None
    except (TypeError, ValueError):
        return None


def _decodificar(dados: str) -> str:
    return base64.urlsafe_b64decode(dados + "=" * (-len(dados) % 4)).decode("utf-8", errors="replace")


def _corpo(parte: dict[str, Any]) -> str:
    """Prefere text/plain; usa text/html convertido se for o que houver."""
    texto, html = [], []

    def visitar(p: dict[str, Any]) -> None:
        tipo, dados = p.get("mimeType", ""), (p.get("body") or {}).get("data")
        if dados and tipo == "text/plain":
            texto.append(_decodificar(dados))
        elif dados and tipo == "text/html":
            html.append(_decodificar(dados))
        for filha in p.get("parts", []) or []:
            visitar(filha)

    visitar(parte)
    if texto:
        return "\n".join(texto).strip()
    return texto_de_html("\n".join(html))
