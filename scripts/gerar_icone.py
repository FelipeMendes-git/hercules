"""Gera recursos/icone.png (e, no Windows, recursos/icone.ico) para os atalhos.

O ícone é a bolha líquida do app (``interface.orbe.Orbe``, estado FALANDO, a dourada), com o
tempo da animação fixo para o desenho sair igual em toda execução. O ícone da bandeja
(``icones.icone_app``) não muda.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def main() -> int:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from assistente_local.eventos import Estado
    from assistente_local.interface import orbe

    QApplication.instance() or QApplication(sys.argv)
    destino = Path(__file__).resolve().parents[1] / "recursos" / "icone.ico"
    destino.parent.mkdir(parents=True, exist_ok=True)
    # Orbe grande, recorte central (a gota fica com ~70% do quadro) e redução suave.
    grande, recorte = 840, 624
    orbe.time.monotonic = lambda: 0.0  # animação parada no instante 0
    widget = orbe.Orbe(grande)
    widget.definir_estado(Estado.FALANDO)
    widget._timer.stop()
    quadro = QImage(grande, grande, QImage.Format.Format_ARGB32_Premultiplied)
    quadro.fill(Qt.GlobalColor.transparent)
    widget.render(quadro)
    margem = (grande - recorte) // 2
    imagem = quadro.copy(QRect(margem, margem, recorte, recorte)).scaled(
        256, 256, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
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
