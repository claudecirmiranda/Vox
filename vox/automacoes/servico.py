"""Serviço de automações: roda sem janela, desde o login do Windows.

    python -m vox --servico             # roda em primeiro plano (Ctrl+C para sair)
    python -m vox --instalar-servico    # inicia sozinho no login (Agendador de Tarefas)
    python -m vox --rodar rotina_manha  # roda uma automação agora, para testar
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

from . import Contexto, Registro, regras_do_config, rotina_manha, verificar_emails, hora_da_rotina
from .notificar import avisar_janela, notificar_sistema

NOME_TAREFA = "Vox Automacoes"


def montar_contexto(cfg) -> Contexto:
    from ..brain.quadro import Quadro
    from ..contas import Contas
    from ..local import ModeloLocal
    from ..noticias import Noticiario

    pasta_dados = cfg.caminho(cfg.memoria.pasta_dados)
    n = cfg.noticias
    return Contexto(
        contas=Contas(cfg),
        quadro=Quadro.abrir(cfg.caminho(cfg.cerebro.pasta)),
        noticias=Noticiario(n.fontes, pasta_dados / "noticias.json", n.por_categoria, n.validade_min * 60),
        local=ModeloLocal(cfg.local.host, cfg.local.modelo_automacoes or cfg.local.modelo, cfg.local.timeout_s),
    )


def entregar(cfg, registro: Registro, automacao: str, titulo: str, texto: str, motor: str) -> None:
    registro.anotar(automacao, titulo, texto, motor)
    notificar_sistema(f"Vox · {titulo}", texto)
    avisar_janela(cfg.caminho(cfg.memoria.pasta_dados), titulo, texto, falar=True)
    print(f"[vox] {datetime.now():%H:%M} {titulo} ({motor}): {texto[:120]}")


async def rodar_uma(cfg, nome: str, reprocessar: bool = False) -> None:
    ctx = montar_contexto(cfg)
    registro = Registro(cfg.caminho(cfg.memoria.pasta_dados) / "automacoes")
    if reprocessar:
        registro.reiniciar_emails()
    if nome == "rotina_manha":
        entregar(cfg, registro, nome, *await rotina_manha(ctx))
    elif nome == "emails":
        regras = regras_do_config(cfg.automacoes.email)
        if not regras:
            raise SystemExit("[vox] Nenhuma regra em [[automacoes.email]] no config.")
        if not ctx.contas.conectadas():
            raise SystemExit("[vox] Nenhuma conta de e-mail conectada (python -m vox --contas).")
        avisos = await verificar_emails(ctx, regras, registro)
        for a in avisos:
            entregar(cfg, registro, nome, *a)
        d = registro.diagnostico
        print(f"[vox] {d['conferidos']} e-mails não lidos conferidos, {d['novos']} novos, "
              f"{d['casaram']} casaram com as regras, {len(avisos)} aviso(s)."
              + (" Primeira verificação: avisei só os das últimas 24 h." if d["primeira"] else ""))
        for erro in d["erros"]:
            print(f"[vox] Conta com problema: {erro}")
        if d["conferidos"] and not d["casaram"] and not d["novos"]:
            print("[vox] Todos já tinham sido vistos. Para conferir de novo do zero: --rodar emails --reprocessar")
    else:
        raise SystemExit(f"Automação desconhecida: {nome}. Use rotina_manha ou emails.")


async def servico(cfg, parar: asyncio.Event | None = None) -> None:
    pasta = cfg.caminho(cfg.memoria.pasta_dados) / "automacoes"
    trava = TravaDeInstancia(pasta / "servico.lock")
    if not trava.adquirir():
        print("[vox] O serviço de automações já está rodando; nada a fazer.")
        return
    if sys.stdout is None or not sys.stdout.isatty():   # pythonw: sem console, o registro vai para arquivo
        log = open(pasta / "servico.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    a = cfg.automacoes
    ctx = montar_contexto(cfg)
    registro = Registro(cfg.caminho(cfg.memoria.pasta_dados) / "automacoes")
    regras = regras_do_config(a.email)
    parar = parar or asyncio.Event()
    print(f"[vox] Serviço de automações no ar. Rotina da manhã: {a.rotina_manha or 'desligada'} "
          f"({', '.join(a.dias)}); regras de e-mail: {len(regras)}; modelo local: {ctx.local.modelo}.")
    if not await ctx.local.disponivel():
        print(f"[vox] Atenção: o modelo {ctx.local.modelo} não está disponível em {ctx.local.host}. "
              "As automações vão usar textos sem modelo até ele voltar.")
    proximo_email = 0.0
    while not parar.is_set():
        agora = datetime.now()
        try:
            if hora_da_rotina(agora, a.rotina_manha, a.dias, registro.estado["rotinas"].get("rotina_manha")):
                registro.estado["rotinas"]["rotina_manha"] = agora.date().isoformat()
                registro.salvar()
                entregar(cfg, registro, "rotina_manha", *await rotina_manha(ctx))
            if regras and asyncio.get_running_loop().time() >= proximo_email:
                proximo_email = asyncio.get_running_loop().time() + a.emails_intervalo_min * 60
                for aviso in await verificar_emails(ctx, regras, registro):
                    entregar(cfg, registro, "emails", *aviso)
        except Exception as erro:   # uma falha não derruba o serviço
            print(f"[vox] Erro numa automação: {erro.__class__.__name__}: {erro}")
        try:
            await asyncio.wait_for(parar.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass


def _pasta_inicializar() -> Path:
    import os

    return Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "Microsoft/Windows/Start Menu/Programs/Startup"


def instalar(cfg, remover: bool = False, iniciar_agora: bool = True) -> None:
    """Inicia o serviço no login, pela pasta Inicializar do Windows (não precisa de administrador)."""
    import subprocess

    if sys.platform != "win32":
        raise SystemExit("A instalação automática é para Windows. Em outros sistemas, rode "
                         "'python -m vox --servico' pelo gerenciador de serviços (systemd, launchd).")
    atalho = _pasta_inicializar() / "Vox Automacoes.cmd"
    if remover:
        atalho.unlink(missing_ok=True)
        subprocess.run(["schtasks", "/Delete", "/TN", NOME_TAREFA, "/F"], capture_output=True)  # versões antigas
        print("[vox] Início automático removido. Se o serviço estiver rodando, ele para no próximo login "
              "(ou feche o pythonw.exe no Gerenciador de Tarefas).")
        return
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    raiz = cfg.raiz
    atalho.parent.mkdir(parents=True, exist_ok=True)
    atalho.write_text(
        "@echo off\r\n"
        "rem Inicia o serviço de automações do Vox no login (criado por python -m vox --instalar-servico)\r\n"
        f'cd /d "{raiz}"\r\n'
        f'start "" "{exe}" -m vox --servico --config "{raiz / "config.toml"}"\r\n', encoding="utf-8")
    print(f"[vox] Pronto: o serviço inicia sozinho no login ({atalho}).")
    if iniciar_agora:
        subprocess.Popen([str(exe), "-m", "vox", "--servico", "--config", str(raiz / "config.toml")], cwd=raiz,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | NEW_PROCESS_GROUP
        print("[vox] Serviço iniciado agora, em segundo plano. O registro fica em dados/automacoes/servico.log.")


class TravaDeInstancia:
    """Garante um serviço só: o segundo que tentar subir sai na hora."""

    def __init__(self, arquivo: Path) -> None:
        self.arquivo = Path(arquivo)
        self._f = None

    def adquirir(self) -> bool:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.arquivo, "a+")
        try:
            if sys.platform == "win32":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._f.close()
            self._f = None
            return False
        return True
