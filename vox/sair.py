"""Encerramento com Ctrl+C que funciona também no Windows.

No Windows, o Python só trata o Ctrl+C quando a thread principal está
executando código Python. Com a janela nativa aberta, a thread principal fica
presa no laço de eventos do Windows (pywebview/WinForms) e o Ctrl+C nunca
chega. O mesmo acontece com `threading.Event().wait()` sem timeout.

A solução é registrar um handler de console direto no Windows
(SetConsoleCtrlHandler): o próprio Windows o chama numa thread nova quando
você aperta Ctrl+C ou fecha o terminal. O primeiro Ctrl+C pede um
encerramento limpo; o segundo encerra na hora.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from collections.abc import Callable

_referencias: list[object] = []   # mantém o callback do ctypes vivo
_pedidos = 0
_trava = threading.Lock()


def ao_pedir_saida(encerrar: Callable[[], None]) -> None:
    """Registra `encerrar` para o Ctrl+C (e para fechar o terminal, no Windows)."""

    def tratar() -> None:
        global _pedidos
        with _trava:
            _pedidos += 1
            n = _pedidos
        if n == 1:
            print("\n[vox] Encerrando… (Ctrl+C de novo para forçar)", flush=True)
            threading.Thread(target=_seguro, args=(encerrar,), daemon=True).start()
        else:
            print("\n[vox] Encerrado à força.", flush=True)
            os._exit(1)

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        CTRL_C, CTRL_BREAK, FECHAR_CONSOLE = 0, 1, 2
        TIPO = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        def handler(evento: int) -> bool:
            if evento in (CTRL_C, CTRL_BREAK):
                tratar()
                return True          # o Windows não passa adiante
            if evento == FECHAR_CONSOLE:
                _seguro(encerrar)    # janela do terminal fechando: tenta sair limpo
                return True
            return False

        callback = TIPO(handler)
        _referencias.append(callback)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(callback, True)
    else:
        signal.signal(signal.SIGINT, lambda *_: tratar())


def _seguro(encerrar: Callable[[], None]) -> None:
    try:
        encerrar()
    except Exception as erro:  # encerrar nunca deve impedir a saída
        print(f"[vox] Erro ao encerrar: {erro}", flush=True)


def esperar(evento: threading.Event) -> None:
    """Espera um evento sem bloquear o Ctrl+C (wait sem timeout ignora Ctrl+C no Windows)."""
    while not evento.wait(0.5):
        pass
