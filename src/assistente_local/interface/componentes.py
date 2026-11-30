"""Componentes da interface: botões, campos e chips com variantes.

Cada componente marca a sua variante numa propriedade Qt (``variante``, ``tamanho``, ``campo``) e a
folha de estilo (``tema.py``) desenha cada uma. Os ícones são redesenhados sozinhos quando o tema muda.

    Botao("Salvar", "primario")          primario | secundario | fantasma | perigo
    Botao("Copiar", tamanho="pequeno")   normal | pequeno
    BotaoIcone("config", "Configurações")
    BotaoRedondo("enviar")               enviar (acento) ou parar (perigo)
    CampoTexto("Escreva…", embutido=True)
    Seletor(discreto=True)
    Chip("Sonnet", menu=...)
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icones, tema

VARIANTES_BOTAO = ("primario", "secundario", "fantasma", "perigo")
_COR_ICONE = {"primario": "acento_texto", "perigo": "vermelho", "fantasma": "suave", "secundario": "texto"}


def _repolir(widget: QWidget) -> None:
    """Faz o Qt reler a folha de estilo depois de mudar uma propriedade."""
    estilo = widget.style()
    estilo.unpolish(widget)
    estilo.polish(widget)
    widget.update()


class _ComIcone:
    """Guarda o nome do ícone e o token de cor, e repinta quando o tema muda."""

    _icone: str | None = None
    _token: str = "suave"

    def _ligar_tema(self) -> None:
        tema.notificador().mudou.connect(self._retingir)

    def definir_icone(self, nome: str | None, token: str | None = None) -> None:
        self._icone = nome
        if token is not None:
            self._token = token
        self._retingir()

    def _retingir(self) -> None:
        if self._icone:
            self.setIcon(icones.icone_linha(self._icone, tema.CORES[self._token]))  # type: ignore[attr-defined]


class Botao(_ComIcone, QPushButton):
    def __init__(
        self,
        texto: str = "",
        variante: str = "secundario",
        tamanho: str = "normal",
        icone: str | None = None,
        dica: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(texto, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("tamanho", tamanho)
        if dica:
            self.setToolTip(dica)
        self._ligar_tema()
        self.definir_variante(variante)
        if icone:
            self.setIconSize(QSize(16, 16) if tamanho == "normal" else QSize(14, 14))
            self.definir_icone(icone)

    def definir_variante(self, variante: str) -> None:
        if variante not in VARIANTES_BOTAO:
            raise ValueError(f"variante desconhecida: {variante}")
        self.setProperty("variante", variante)
        self._token = _COR_ICONE[variante]
        self._retingir()
        _repolir(self)


class BotaoIcone(_ComIcone, QToolButton):
    """Botão só com ícone. ``alternavel`` liga/desliga; ``definir_alerta`` pinta o fundo de vermelho."""

    def __init__(self, icone: str, dica: str, alternavel: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("variante", "icone")
        self.setToolTip(dica)
        self.setCheckable(alternavel)
        self.setIconSize(QSize(20, 20))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # tudo tem atalho; o clique não deixa a borda de foco
        self._ligar_tema()
        self.definir_icone(icone, "suave")

    def definir_alerta(self, ligado: bool) -> None:
        self.setProperty("alerta", ligado)
        self._token = "vermelho" if ligado else "suave"
        self._retingir()
        _repolir(self)


class BotaoRedondo(_ComIcone, QPushButton):
    """O botão redondo da caixa de mensagem: "enviar" (acento) ou "parar" (perigo)."""

    def __init__(self, tipo: str, dica: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        perigo = tipo == "parar"
        self.setProperty("variante", "redondoPerigo" if perigo else "redondo")
        self.setFixedSize(34, 34)
        self.setIconSize(QSize(18, 18))
        self.setToolTip(dica)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ligar_tema()
        self.definir_icone(tipo, "vermelho" if perigo else "acento_texto")


class CampoTexto(QLineEdit):
    """Campo de texto. ``embutido`` tira borda e fundo (para ir dentro de outro quadro)."""

    def __init__(self, placeholder: str = "", embutido: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setProperty("campo", "embutido" if embutido else "normal")


class Seletor(QComboBox):
    """Lista de escolha. ``discreto`` some com a borda até o mouse passar por cima."""

    def __init__(self, opcoes: list[tuple[str, str]] | None = None, atual: str | None = None,
                 discreto: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("campo", "discreto" if discreto else "normal")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        for valor, texto in opcoes or []:
            self.addItem(texto, valor)
        if atual is not None:
            self.setCurrentIndex(max(0, self.findData(atual)))


class Chip(QToolButton):
    """Etiqueta pequena e clicável; com ``menu``, abre o menu no clique."""

    def __init__(self, texto: str = "", menu: QMenu | None = None, dica: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("variante", "chip")
        self.setText(texto)
        self.setAutoRaise(True)
        if dica:
            self.setToolTip(dica)
        if menu is not None:
            self.setMenu(menu)
            self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            self.setCursor(Qt.CursorShape.PointingHandCursor)


class Etiqueta(QLabel):
    """Chip só de leitura."""

    def __init__(self, texto: str = "", dica: str = "", parent: QWidget | None = None) -> None:
        super().__init__(texto, parent)
        self.setProperty("variante", "chip")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if dica:
            self.setToolTip(dica)


class _LinhaOpcao(QFrame):
    """Uma opção do painel: título, dica curta e uma bolinha de marcado (o quadro segue a altura do texto)."""

    clicked = Signal()

    def __init__(self, titulo: str, dica: str, marcado: bool) -> None:
        super().__init__()
        self.setObjectName("opcao")
        self.setProperty("marcado", marcado)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        linha = QHBoxLayout(self)
        linha.setContentsMargins(10, 7, 10, 7)
        linha.setSpacing(10)
        marca = QLabel()
        marca.setObjectName("marcaOpcao")
        marca.setFixedSize(8, 8)
        marca.setProperty("ligado", marcado)
        textos = QVBoxLayout()
        textos.setSpacing(0)
        rotulo = QLabel(titulo)
        rotulo.setObjectName("opcaoTitulo")
        textos.addWidget(rotulo)
        if dica:
            detalhe = QLabel(dica)
            detalhe.setObjectName("opcaoDica")
            detalhe.setWordWrap(True)
            textos.addWidget(detalhe)
        linha.addWidget(marca, 0, Qt.AlignmentFlag.AlignVCenter)
        linha.addLayout(textos, 1)
        for filho in self.findChildren(QLabel):
            filho.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def mouseReleaseEvent(self, evento) -> None:  # noqa: N802 (nome do Qt)
        if evento.button() == Qt.MouseButton.LeftButton and self.rect().contains(evento.position().toPoint()):
            self.clicked.emit()


class PainelEscolha(QWidget):
    """Painel que abre acima de um botão, com seções de opções (substitui o menu nativo).

    ``secoes``: lista de (título, campo, [(valor, título, dica), ...], valor_atual).
    Escolher uma opção chama ``ao_escolher(campo, valor)`` e fecha o painel.
    """

    def __init__(self, ao_escolher, largura: int = 300, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._ao_escolher = ao_escolher
        fora = QVBoxLayout(self)
        fora.setContentsMargins(0, 0, 0, 0)
        self._quadro = QFrame()
        self._quadro.setObjectName("painelEscolha")
        self._quadro.setFixedWidth(largura)
        fora.addWidget(self._quadro)
        self._coluna = QVBoxLayout(self._quadro)
        self._coluna.setContentsMargins(6, 6, 6, 6)
        self._coluna.setSpacing(1)

    def montar(self, secoes) -> None:
        while self._coluna.count():
            item = self._coluna.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        for i, (titulo, campo, opcoes, atual) in enumerate(secoes):
            if i:
                divisor = QFrame()
                divisor.setObjectName("divisorPainel")
                divisor.setFixedHeight(1)
                self._coluna.addSpacing(4)
                self._coluna.addWidget(divisor)
                self._coluna.addSpacing(2)
            cabecalho = QLabel(titulo)
            cabecalho.setObjectName("tituloSecao")
            self._coluna.addWidget(cabecalho)
            for valor, nome, dica in opcoes:
                linha = _LinhaOpcao(nome, dica, valor == atual)
                linha.clicked.connect(lambda c=campo, v=valor: self._escolher(c, v))
                self._coluna.addWidget(linha)
        self._coluna.invalidate()
        self.layout().activate()
        self.resize(self.layout().sizeHint())

    def _escolher(self, campo: str, valor: str) -> None:
        self.close()
        self._ao_escolher(campo, valor)

    def abrir_acima(self, ancora: QWidget) -> None:
        """Abre alinhado à esquerda da âncora, por cima dela (ou embaixo, se não couber)."""
        from PySide6.QtCore import QPoint

        altura = self.height()
        topo = ancora.mapToGlobal(QPoint(0, 0))
        tela = ancora.screen().availableGeometry()
        y = topo.y() - altura - 6
        if y < tela.top():
            y = topo.y() + ancora.height() + 6
        x = min(max(topo.x(), tela.left() + 4), tela.right() - self.width() - 4)
        self.move(x, y)
        self.show()
