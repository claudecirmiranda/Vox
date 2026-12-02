"""Conta Microsoft pessoal (Outlook.com/Hotmail/Live): e-mail e calendário via Microsoft Graph.

Autorização: você registra um aplicativo no Microsoft Entra (portal do Azure)
aceitando "contas pessoais da Microsoft", com a plataforma "Aplicativos móveis
e da área de trabalho" e o redirecionamento http://localhost. Copia o ID do
aplicativo (client id) para o config.toml e roda
`python -m vox --conectar microsoft`. O token fica em dados/contas/microsoft.json.
Veja CONTAS.md.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .base import (ArmazemDeToken, Email, EmailCompleto, ErroConta, Evento, Requisitar,
                   requisitar_http, texto_de_html)

ESCOPOS = ["User.Read", "Mail.ReadWrite", "Mail.Send", "Calendars.ReadWrite"]
ESCOPOS_LEITURA = ["User.Read", "Mail.Read", "Calendars.Read"]
AUTORIDADE = "https://login.microsoftonline.com/consumers"   # contas pessoais
AUTORIDADE_TRABALHO = "https://login.microsoftonline.com/organizations"   # qualquer empresa (Microsoft 365)
GRAPH = "https://graph.microsoft.com/v1.0/me"
CAMPOS_LISTA = "id,subject,from,receivedDateTime,bodyPreview,isRead"


class ContaMicrosoft:

    def __init__(self, pasta_dados: Path, client_id: str, fuso: str,
                 requisitar: Requisitar = requisitar_http, *, nome: str = "microsoft",
                 rotulo: str = "Microsoft", autoridade: str = AUTORIDADE,
                 somente_leitura: bool = False) -> None:
        self.nome, self.rotulo = nome, rotulo
        self.autoridade = autoridade
        self.somente_leitura = somente_leitura
        self.escopos = ESCOPOS_LEITURA if somente_leitura else ESCOPOS
        self.armazem = ArmazemDeToken(pasta_dados, self.nome)
        self.client_id = client_id
        self.fuso_nome = fuso
        self.fuso = ZoneInfo(fuso)
        self._req = requisitar
        self._app = None

    # ---------- autorização ----------
    @property
    def conectada(self) -> bool:
        return bool((self.armazem.ler() or {}).get("cache"))

    @property
    def endereco(self) -> str:
        return (self.armazem.ler() or {}).get("endereco", "")

    def _aplicativo(self):
        import msal

        if self._app is None:
            if not self.client_id:
                campo = "trabalho_client_id" if self.nome == "trabalho" else "microsoft_client_id"
                raise ErroConta(f"Falta o {campo} em [contas] no config.toml. Veja CONTAS.md.")
            cache = msal.SerializableTokenCache()
            dados = self.armazem.ler() or {}
            if dados.get("cache"):
                cache.deserialize(dados["cache"])
            self._cache = cache
            self._app = msal.PublicClientApplication(self.client_id, authority=self.autoridade, token_cache=cache)
        return self._app

    def _salvar_cache(self, endereco: str | None = None) -> None:
        if self._cache.has_state_changed or endereco is not None:
            dados = self.armazem.ler() or {}
            dados["cache"] = self._cache.serialize()
            if endereco is not None:
                dados["endereco"] = endereco
            self.armazem.gravar(dados)

    def autorizar(self) -> str:
        """Fluxo interativo (abre o navegador). Roda uma vez, pelo terminal."""
        app = self._aplicativo()
        r = app.acquire_token_interactive(self.escopos, prompt="select_account")
        if "access_token" not in r:
            detalhe = r.get("error_description") or r.get("error") or ""
            if any(c in detalhe for c in ("AADSTS65001", "AADSTS90094", "AADSTS90008", "admin")):
                raise ErroConta("A organização exige que um administrador aprove o Vox antes do primeiro acesso. "
                                f"Peça à TI para aprovar o app (ID {self.client_id}). Detalhe: {detalhe}")
            raise ErroConta(f"Autorização recusada: {detalhe}")
        perfil = asyncio.run(self._req("GET", GRAPH, r["access_token"], params={"$select": "mail,userPrincipalName"}))
        endereco = perfil.get("mail") or perfil.get("userPrincipalName") or ""
        self._salvar_cache(endereco)
        return endereco

    async def _token(self) -> str:
        if not self.conectada:
            raise ErroConta(f"Conta {self.rotulo} não conectada. Rode: python -m vox --conectar {self.nome}")
        app = self._aplicativo()

        def silencioso() -> dict[str, Any] | None:
            contas = app.get_accounts()
            return app.acquire_token_silent(self.escopos, account=contas[0]) if contas else None

        r = await asyncio.to_thread(silencioso)
        if not r or "access_token" not in r:
            raise ErroConta(f"O acesso à conta {self.rotulo} expirou. Rode de novo: python -m vox --conectar {self.nome}")
        self._salvar_cache()
        return r["access_token"]

    async def _chamar(self, metodo: str, caminho: str, params: dict | None = None,
                      corpo: dict | None = None, cabecalhos: dict | None = None) -> dict[str, Any]:
        return await self._req(metodo, f"{GRAPH}{caminho}", await self._token(), params=params,
                               corpo=corpo, cabecalhos=cabecalhos)

    # ---------- calendário ----------
    async def listar_eventos(self, inicio: datetime, fim: datetime) -> list[Evento]:
        r = await self._chamar("GET", "/calendarView", params={
            "startDateTime": inicio.isoformat(), "endDateTime": fim.isoformat(),
            "$orderby": "start/dateTime", "$top": "100",
            "$select": "id,subject,start,end,isAllDay,location,isCancelled",
        }, cabecalhos={"Prefer": f'outlook.timezone="{self.fuso_nome}"'})
        return [ev for ev in (self._evento(i) for i in r.get("value", [])) if ev]

    def _evento(self, item: dict[str, Any]) -> Evento | None:
        if item.get("isCancelled"):
            return None
        return Evento(self.nome, item.get("id", ""), item.get("subject") or "(sem título)",
                      _dt(item["start"], self.fuso), _dt(item["end"], self.fuso),
                      dia_inteiro=bool(item.get("isAllDay")),
                      local=(item.get("location") or {}).get("displayName", ""))

    async def criar_evento(self, titulo: str, inicio: datetime, fim: datetime,
                           local: str = "", descricao: str = "") -> Evento:
        self._exigir_escrita()
        corpo: dict[str, Any] = {
            "subject": titulo,
            "start": {"dateTime": inicio.replace(tzinfo=None).isoformat(), "timeZone": self.fuso_nome},
            "end": {"dateTime": fim.replace(tzinfo=None).isoformat(), "timeZone": self.fuso_nome},
        }
        if local:
            corpo["location"] = {"displayName": local}
        if descricao:
            corpo["body"] = {"contentType": "Text", "content": descricao}
        return self._evento(await self._chamar("POST", "/events", corpo=corpo,
                                               cabecalhos={"Prefer": f'outlook.timezone="{self.fuso_nome}"'}))

    # ---------- e-mail ----------
    async def listar_emails(self, consulta: str = "", nao_lidos: bool = False, maximo: int = 10) -> list[Email]:
        params: dict[str, str] = {"$top": str(maximo), "$select": CAMPOS_LISTA}
        if consulta:
            # $search não combina com $orderby; o Graph já devolve por relevância/data
            params["$search"] = f'"{consulta.replace(chr(34), "")}"'
        else:
            params["$orderby"] = "receivedDateTime desc"
            if nao_lidos:
                # o Graph exige que o campo do $orderby apareça antes no $filter
                params["$filter"] = "receivedDateTime ge 1900-01-01T00:00:00Z and isRead eq false"
        r = await self._chamar("GET", "/mailFolders/inbox/messages", params=params)
        emails = [self._email(m) for m in r.get("value", [])]
        if consulta and nao_lidos:
            emails = [e for e in emails if e.nao_lido]
        return emails

    def _email(self, m: dict[str, Any]) -> Email:
        de = (m.get("from") or {}).get("emailAddress", {})
        remetente = f"{de.get('name')} <{de.get('address')}>" if de.get("name") else de.get("address", "")
        data = m.get("receivedDateTime")
        return Email(self.nome, m.get("id", ""), remetente, m.get("subject") or "(sem assunto)",
                     datetime.fromisoformat(data.replace("Z", "+00:00")).astimezone(self.fuso) if data else None,
                     trecho=m.get("bodyPreview", ""), nao_lido=not m.get("isRead", True))

    async def ler_email(self, id_: str) -> EmailCompleto:
        m = await self._chamar("GET", f"/messages/{id_}", params={
            "$select": CAMPOS_LISTA + ",toRecipients,body,conversationId"},
            cabecalhos={"Prefer": 'outlook.body-content-type="text"'})
        base = self._email(m)
        corpo = (m.get("body") or {})
        texto = corpo.get("content", "")
        if corpo.get("contentType", "").lower() == "html":
            texto = texto_de_html(texto)
        return EmailCompleto(**base.__dict__,
                             para=[r["emailAddress"]["address"] for r in m.get("toRecipients", [])],
                             corpo=texto.strip(), thread_id=m.get("conversationId", ""))

    async def marcar_lido(self, ids: list[str], lido: bool = True) -> None:
        self._exigir_escrita()
        await asyncio.gather(*(self._chamar("PATCH", f"/messages/{i}", corpo={"isRead": lido}) for i in ids))

    async def organizar(self, ids: list[str], acao: str) -> None:
        self._exigir_escrita()
        pasta = {"arquivar": "archive", "spam": "junkemail"}[acao]   # nomes conhecidos do Graph
        await asyncio.gather(*(self._chamar("POST", f"/messages/{i}/move", corpo={"destinationId": pasta})
                               for i in ids))

    def _exigir_escrita(self) -> None:
        if self.somente_leitura:
            raise ErroConta(f"A conta {self.rotulo} está em modo somente leitura no Vox: "
                            "dá para consultar agenda e e-mails, mas não criar, enviar, marcar ou organizar.")

    def _mensagem(self, para: str, assunto: str, corpo: str) -> dict[str, Any]:
        return {
            "subject": assunto,
            "body": {"contentType": "Text", "content": corpo},
            "toRecipients": [{"emailAddress": {"address": a.strip()}} for a in para.split(",") if a.strip()],
        }

    async def criar_rascunho(self, para: str, assunto: str, corpo: str, responder_a: str = "") -> str:
        self._exigir_escrita()
        if responder_a:
            # cria a resposta (com o histórico) e depois ajusta destinatário/texto
            r = await self._chamar("POST", f"/messages/{responder_a}/createReply", corpo={"comment": corpo})
            if para:
                await self._chamar("PATCH", f"/messages/{r['id']}", corpo={
                    "toRecipients": self._mensagem(para, assunto, corpo)["toRecipients"]})
            return r.get("id", "")
        r = await self._chamar("POST", "/messages", corpo=self._mensagem(para, assunto, corpo))
        return r.get("id", "")

    async def enviar_email(self, para: str, assunto: str, corpo: str, responder_a: str = "") -> str:
        self._exigir_escrita()
        if responder_a:
            await self._chamar("POST", f"/messages/{responder_a}/reply", corpo={"comment": corpo})
            return responder_a
        await self._chamar("POST", "/sendMail", corpo={"message": self._mensagem(para, assunto, corpo),
                                                       "saveToSentItems": True})
        return ""


def _dt(valor: dict[str, Any], fuso: ZoneInfo) -> datetime:
    """O Graph devolve dateTime sem fuso + timeZone separado (já no fuso pedido no Prefer)."""
    texto = valor["dateTime"]
    texto = texto[:26] if "." in texto else texto   # corta frações com 7 casas
    dt = datetime.fromisoformat(texto)
    nome = valor.get("timeZone") or "UTC"
    tz = ZoneInfo("UTC") if nome.upper() == "UTC" else _zona(nome, fuso)
    return dt.replace(tzinfo=tz).astimezone(fuso)


def _zona(nome: str, padrao: ZoneInfo) -> ZoneInfo:
    try:
        return ZoneInfo(nome)
    except Exception:   # nomes do Windows ("E. South America Standard Time")
        return padrao
