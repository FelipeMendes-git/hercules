"""Ícones desenhados na hora (sem arquivos de imagem)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient

_TAMANHOS = (16, 20, 24, 32, 40, 48, 64, 128, 256)
_cache: dict[str, QIcon] = {}


# As cores do ícone padrão: um giro pelas cores dos estados (violeta, azul, ciano, verde, rosa).
_CORES_ICONE = ("#7b5cff", "#3f8cff", "#14d2e6", "#2ee6a0", "#ff4f8b", "#c45cff", "#7b5cff")


def _contorno_falando(centro: QPointF, raio: float):
    """O contorno do ícone: um círculo."""
    import math

    from PySide6.QtGui import QPainterPath

    caminho = QPainterPath()
    passos = 120
    for i in range(passos + 1):
        a = math.tau * i / passos
        r = raio
        ponto = QPointF(centro.x() + r * math.cos(a), centro.y() + r * math.sin(a))
        if i == 0:
            caminho.moveTo(ponto)
        else:
            caminho.lineTo(ponto)
    caminho.closeSubpath()
    return caminho


def icone_app(cor: str | None = None) -> QIcon:
    """A bolha do Hércules: redonda, com manchas de cor que se misturam. Com ``cor`` (a bandeja, conforme o
    estado), as cores giram em volta da cor do estado."""
    from .orbe import _girar_matiz

    chave = cor or "padrao"
    if chave in _cache:
        return _cache[chave]
    if cor:
        base = QColor(cor)
        cores = [_girar_matiz(base, g).name() for g in (-40, -15, 15, 40, 15, -15, -40)]
    else:
        cores = list(_CORES_ICONE)
    icone = QIcon()
    for tamanho in _TAMANHOS:
        imagem = QPixmap(tamanho, tamanho)
        imagem.fill(Qt.GlobalColor.transparent)
        pintor = QPainter(imagem)
        pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
        pintor.setPen(Qt.PenStyle.NoPen)
        centro = QPointF(tamanho / 2, tamanho / 2)
        raio = tamanho * 0.47
        contorno = _contorno_falando(centro, raio)
        # manchas de cor que se misturam (como tinta), recortadas pelo contorno
        pintor.setClipPath(contorno)
        pintor.fillPath(contorno, QColor(cores[0]))
        manchas = ((-0.55, -0.45, cores[1]), (0.6, -0.35, cores[5]), (0.55, 0.6, cores[4]),
                   (-0.6, 0.55, cores[3]), (-0.15, 0.05, cores[2]))
        for dx, dy, c in manchas:
            ponto = QPointF(centro.x() + dx * raio, centro.y() + dy * raio)
            mancha = QRadialGradient(ponto, raio * 1.05)
            forte, nada = QColor(c), QColor(c)
            nada.setAlpha(0)
            mancha.setColorAt(0.0, forte)
            mancha.setColorAt(1.0, nada)
            pintor.fillRect(imagem.rect(), mancha)
        pintor.setClipping(False)
        # miolo mais claro, para dar volume
        miolo = QRadialGradient(QPointF(centro.x() - raio * 0.25, centro.y() - raio * 0.3), raio * 1.0)
        miolo.setColorAt(0.0, QColor(255, 255, 255, 150))
        miolo.setColorAt(0.45, QColor(255, 255, 255, 40))
        miolo.setColorAt(1.0, QColor(255, 255, 255, 0))
        pintor.setBrush(miolo)
        pintor.drawPath(contorno)
        pintor.end()
        icone.addPixmap(imagem)
    _cache[chave] = icone
    return icone


# ---------------------------------------------------------------------- ícones de linha (botões)
_cache_linha: dict[tuple[str, str], QIcon] = {}


def _tracar(pintor: QPainter, nome: str, s: float) -> None:
    """Desenha o ícone ``nome`` num quadrado de lado ``s`` (traço já configurado no pintor)."""
    from PySide6.QtGui import QPainterPath

    m = s / 2
    if nome in ("mic", "mic_off"):
        pintor.drawRoundedRect(QRectF(s * 0.37, s * 0.12, s * 0.26, s * 0.46), s * 0.13, s * 0.13)
        pintor.drawArc(QRectF(s * 0.24, s * 0.28, s * 0.52, s * 0.44), 200 * 16, 140 * 16)
        pintor.drawLine(QPointF(m, s * 0.72), QPointF(m, s * 0.86))
        pintor.drawLine(QPointF(s * 0.36, s * 0.86), QPointF(s * 0.64, s * 0.86))
        if nome == "mic_off":
            pintor.drawLine(QPointF(s * 0.18, s * 0.14), QPointF(s * 0.82, s * 0.86))
    elif nome == "historico":
        pintor.drawArc(QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68), 120 * 16, 300 * 16)
        caminho = QPainterPath(QPointF(s * 0.12, s * 0.30))
        caminho.lineTo(QPointF(s * 0.22, s * 0.40))
        caminho.lineTo(QPointF(s * 0.34, s * 0.31))
        pintor.drawPath(caminho)
        pintor.drawLine(QPointF(m, s * 0.32), QPointF(m, m))
        pintor.drawLine(QPointF(m, m), QPointF(s * 0.63, s * 0.60))
    elif nome == "config":
        import math

        pintor.drawEllipse(QPointF(m, m), s * 0.12, s * 0.12)
        caminho = QPainterPath()
        dentes = 8
        for i in range(dentes * 2):
            ang = math.pi * 2 * i / (dentes * 2)
            for k, raio in enumerate((0.36, 0.36) if i % 2 == 0 else (0.27, 0.27)):
                a = ang + (k - 0.5) * math.pi / (dentes * 2) * 0.9
                ponto = QPointF(m + s * raio * math.cos(a), m + s * raio * math.sin(a))
                if i == 0 and k == 0:
                    caminho.moveTo(ponto)
                else:
                    caminho.lineTo(ponto)
        caminho.closeSubpath()
        pintor.drawPath(caminho)
    elif nome == "recolher":
        pintor.drawRoundedRect(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72), s * 0.14, s * 0.14)
        pintor.drawEllipse(QPointF(s * 0.64, s * 0.64), s * 0.09, s * 0.09)
    elif nome == "enviar":
        pintor.drawLine(QPointF(m, s * 0.80), QPointF(m, s * 0.22))
        caminho = QPainterPath(QPointF(s * 0.28, s * 0.44))
        caminho.lineTo(QPointF(m, s * 0.22))
        caminho.lineTo(QPointF(s * 0.72, s * 0.44))
        pintor.drawPath(caminho)
    elif nome == "parar":
        pintor.setBrush(pintor.pen().color())
        pintor.drawRoundedRect(QRectF(s * 0.30, s * 0.30, s * 0.40, s * 0.40), s * 0.06, s * 0.06)
    elif nome == "sol":
        import math

        pintor.drawEllipse(QPointF(m, m), s * 0.17, s * 0.17)
        for i in range(8):
            a = math.pi * 2 * i / 8
            pintor.drawLine(QPointF(m + s * 0.29 * math.cos(a), m + s * 0.29 * math.sin(a)),
                            QPointF(m + s * 0.40 * math.cos(a), m + s * 0.40 * math.sin(a)))
    elif nome == "lua":
        caminho = QPainterPath()
        caminho.addEllipse(QPointF(m, m), s * 0.34, s * 0.34)
        recorte = QPainterPath()
        recorte.addEllipse(QPointF(m + s * 0.2, m - s * 0.16), s * 0.28, s * 0.28)
        pintor.drawPath(caminho.subtracted(recorte))
    elif nome == "pasta":
        caminho = QPainterPath(QPointF(s * 0.14, s * 0.24))
        for x, y in ((0.40, 0.24), (0.50, 0.35), (0.86, 0.35), (0.86, 0.78), (0.14, 0.78)):
            caminho.lineTo(QPointF(s * x, s * y))
        caminho.closeSubpath()
        pintor.drawPath(caminho)
    elif nome == "mais":
        pintor.drawLine(QPointF(m, s * 0.22), QPointF(m, s * 0.78))
        pintor.drawLine(QPointF(s * 0.22, m), QPointF(s * 0.78, m))


def icone_linha(nome: str, cor: str = "#c9cfdb") -> QIcon:
    """Ícone de traço fino (estilo dos apps atuais), desenhado na hora."""
    chave = (nome, cor)
    if chave in _cache_linha:
        return _cache_linha[chave]
    icone = QIcon()
    for tamanho in (16, 20, 24, 32, 40, 48):
        imagem = QPixmap(tamanho, tamanho)
        imagem.fill(Qt.GlobalColor.transparent)
        pintor = QPainter(imagem)
        pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
        caneta = QPen(QColor(cor), max(1.4, tamanho * 0.085))
        caneta.setCapStyle(Qt.PenCapStyle.RoundCap)
        caneta.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pintor.setPen(caneta)
        pintor.setBrush(Qt.BrushStyle.NoBrush)
        _tracar(pintor, nome, float(tamanho))
        pintor.end()
        icone.addPixmap(imagem)
    _cache_linha[chave] = icone
    return icone
