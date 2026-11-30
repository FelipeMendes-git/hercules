"""Gera recursos/icone.png (e, no Windows, recursos/icone.ico) para os atalhos.

O ícone é o mesmo da janela (``icones.icone_app``): a bolha "falando", de contorno ondulado e colorida.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from assistente_local.interface import icones

    QApplication.instance() or QApplication(sys.argv)
    destino = Path(__file__).resolve().parents[1] / "recursos" / "icone.ico"
    destino.parent.mkdir(parents=True, exist_ok=True)
    imagem = icones.icone_app().pixmap(256, 256).toImage()
    png = destino.with_suffix(".png")
    if not imagem.save(str(png), "PNG"):
        print("Não consegui salvar o ícone.")
        return 1
    if sys.platform == "win32" and not imagem.save(str(destino), "ICO"):
        print("Não consegui salvar o ícone .ico.")
        return 1
    print(destino if sys.platform == "win32" else png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
