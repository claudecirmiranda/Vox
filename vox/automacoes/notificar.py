"""Notificações do sistema e aviso à janela do Vox, se ela estiver aberta.

Windows: toast nativo via PowerShell (sem instalar nada). Linux: notify-send,
se existir. Em qualquer caso, a notificação também fica no histórico de
automações. Se a janela do Vox estiver aberta, ela recebe o aviso e fala.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

TOAST_PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml([Console]::In.ReadToEnd())
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast)
"""


def xml_toast(titulo: str, texto: str) -> str:
    texto = texto if len(texto) <= 280 else texto[:279].rsplit(" ", 1)[0] + "…"
    return ("<toast><visual><binding template=\"ToastGeneric\">"
            f"<text>{escape(titulo)}</text><text>{escape(texto)}</text>"
            "</binding></visual></toast>")


def notificar_sistema(titulo: str, texto: str) -> bool:
    try:
        if sys.platform == "win32":
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", TOAST_PS],
                           input=xml_toast(titulo, texto), text=True, encoding="utf-8",
                           capture_output=True, timeout=15, creationflags=0x08000000)  # sem janela
            return True
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", titulo, texto], timeout=5)
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def avisar_janela(pasta_dados: Path, titulo: str, texto: str, falar: bool = True) -> bool:
    """Manda o aviso para a janela do Vox (endereço e token em dados/gui.json, escritos por ela)."""
    arquivo = Path(pasta_dados) / "gui.json"
    if not arquivo.exists():
        return False
    try:
        info = json.loads(arquivo.read_text(encoding="utf-8"))
        import urllib.request

        req = urllib.request.Request(
            f"http://127.0.0.1:{int(info['porta'])}/automacao?t={info['token']}",
            data=json.dumps({"titulo": titulo, "texto": texto, "falar": falar}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status == 200
    except (OSError, ValueError, KeyError):
        return False   # janela fechada ou de outra execução
