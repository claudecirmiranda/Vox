"""Relatório e verificação das licenças das dependências instaladas.

    python scripts/licencas.py              # gera docs/licencas-dependencias.md
    python scripts/licencas.py --verificar  # gera e falha se surgir licença fora da lista

Precisa do pip-licenses (pip install pip-licenses) no mesmo ambiente do Vox.
Permitidas: permissivas (MIT, BSD, Apache, ISC, PSF...) e copyleft fraco por
arquivo (MPL-2.0). GPL só nas exceções conhecidas e documentadas no README.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PERMITIDAS = ("MIT", "BSD", "APACHE", "ISC", "PSF", "PYTHON SOFTWARE FOUNDATION", "0BSD", "ZLIB",
              "CC0", "MPL", "MOZILLA PUBLIC LICENSE", "UNLICENSE", "HPND")
EXCECOES = {
    "piper-tts": "GPL-3.0: motor de voz, instalado pelo usuário via pip e não distribuído com o Vox (README › Licença).",
}
IGNORAR = {"vox", "pip-licenses", "prettytable", "wcwidth", "tomli"}


def main() -> int:
    saida = subprocess.run([sys.executable, "-m", "piplicenses", "--format=json", "--with-urls"],
                           capture_output=True, text=True, check=True).stdout
    pacotes = sorted((p for p in json.loads(saida) if p["Name"].lower() not in IGNORAR),
                     key=lambda p: p["Name"].lower())
    problemas = []
    linhas = ["# Licenças das dependências", "",
              "Gerado por `python scripts/licencas.py` a partir do ambiente instalado (extras gui e contas).", "",
              "| Pacote | Versão | Licença | Situação |", "| --- | --- | --- | --- |"]
    for p in pacotes:
        nome, licenca = p["Name"], p["License"] or "UNKNOWN"
        alto = licenca.upper()
        if nome.lower() in EXCECOES:
            situacao = f"Exceção: {EXCECOES[nome.lower()]}"
        elif any(t in alto for t in PERMITIDAS) and "AGPL" not in alto and "GPL" not in alto.replace("LGPL", ""):
            situacao = "OK"
        else:
            situacao = "Revisar"
            problemas.append(f"{nome} {p['Version']}: {licenca}")
        linhas.append(f"| [{nome}]({p['URL']}) | {p['Version']} | {licenca} | {situacao} |")
    destino = Path(__file__).resolve().parent.parent / "docs" / "licencas-dependencias.md"
    destino.parent.mkdir(exist_ok=True)
    destino.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    print(f"{len(pacotes)} pacotes; relatório em {destino}")
    if problemas:
        print("Licenças para revisar:\n  " + "\n  ".join(problemas))
        if "--verificar" in sys.argv:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
