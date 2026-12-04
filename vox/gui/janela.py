"""Abre a interface: janela nativa (pywebview) ou, na falta dela, o navegador.

O pywebview precisa da thread principal, então o servidor e o assistente
rodam num loop asyncio em outra thread.
"""

from __future__ import annotations

import asyncio
import os
import threading
import webbrowser

from ..config import Config
from ..sair import ao_pedir_saida, esperar
from .servidor import ServidorGui


class ApiJanela:
    """Funções que a página chama via window.pywebview.api.

    A referência da janela fica num atributo com "_" para o pywebview não
    tentar expô-la ao JavaScript.
    """

    _janela = None

    def alternar_tela_cheia(self) -> None:
        if self._janela:
            self._janela.toggle_fullscreen()

    def fechar(self) -> None:
        if self._janela:
            self._janela.destroy()


def abrir(cfg: Config, usar_voz: bool, usar_mic: bool, navegador: bool = False) -> None:
    servidor = ServidorGui(cfg, usar_voz=usar_voz, usar_mic=usar_mic)
    loop = asyncio.new_event_loop()
    pronto = threading.Event()
    url: dict[str, str] = {}
    erro: dict[str, BaseException] = {}

    def _rodar_loop() -> None:
        asyncio.set_event_loop(loop)
        try:
            url["valor"] = loop.run_until_complete(servidor.iniciar())
        except BaseException as e:  # noqa: BLE001 - repassa para a thread principal
            erro["valor"] = e
            pronto.set()
            return
        pronto.set()
        loop.run_forever()

    threading.Thread(target=_rodar_loop, daemon=True).start()
    print("[vox] Iniciando o assistente (Claude, voz e microfone)…")
    esperar(pronto)
    if "valor" in erro:
        raise erro["valor"]
    print(f"[vox] Interface em {url['valor']}")

    terminou = threading.Event()   # o usuário pediu para sair (Ctrl+C, botão ou janela fechada)
    encerrado = threading.Event()  # a limpeza terminou
    api = ApiJanela()

    def _limpar() -> None:
        """Fecha a sessão do Claude e o servidor. Roda uma vez só."""
        if encerrado.is_set():
            return
        encerrado.set()
        fut = asyncio.run_coroutine_threadsafe(servidor.encerrar(), loop)
        try:
            fut.result(timeout=8)
        except Exception:
            print("[vox] A sessão do Claude demorou para fechar; saindo assim mesmo.", flush=True)
        finally:
            loop.call_soon_threadsafe(loop.stop)

    def _pedir_saida() -> None:
        """Chamado pelo Ctrl+C em outra thread: fecha a janela, o que destrava a thread principal."""
        terminou.set()
        if api._janela is not None:
            try:
                api._janela.destroy()
            except Exception:
                pass

    ao_pedir_saida(_pedir_saida)

    webview = None
    if not navegador:
        try:
            import webview  # pywebview
        except Exception as erro_import:  # ImportError ou falha do pythonnet/WebView2 no Windows
            print(f"[vox] Janela nativa indisponível ({type(erro_import).__name__}: {erro_import}).")
            print("[vox] Abrindo no navegador. Para a janela: pip install pywebview")
            webview = None

    try:
        if webview:
            api._janela = webview.create_window(
                cfg.nome, url["valor"], width=1100, height=760, min_size=(420, 560),
                fullscreen=cfg.gui.tela_cheia, background_color="#0B1020", js_api=api,
                text_select=True,   # permite selecionar e copiar textos (comandos, respostas)
            )
            print("[vox] Feche a janela ou aperte Ctrl+C aqui para encerrar.")
            webview.start()
        else:
            webbrowser.open(url["valor"])
            print("[vox] Ctrl+C para encerrar.")
            esperar(terminou)
    except KeyboardInterrupt:
        pass
    finally:
        _limpar()
        print("[vox] Até mais!", flush=True)
        # threads de áudio e do SDK não podem segurar o terminal aberto
        os._exit(0)
