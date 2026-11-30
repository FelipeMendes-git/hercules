"""Tema da interface: tokens de cor para o claro e o escuro, e a folha de estilo montada a partir deles.

A ideia: a bolinha é a única coisa viva e colorida; o resto é uma mesa de trabalho calma, em tons
de grafite (escuro) ou papel azulado (claro), com um único acento índigo. A cor do estado aparece
só na bolinha, no texto do estado e na faixa fina abaixo do cabeçalho.

``CORES`` é um dicionário mutável: ``aplicar`` troca o conteúdo dele e avisa os componentes
(``notificador().mudou``) para que redesenhem os ícones.
"""

from __future__ import annotations

from ..eventos import Estado

# ---------------------------------------------------------------------- tokens
_COMPAT = {  # cores que não mudam com o tema (usadas por partes antigas)
    "violeta": "#3f8cff",
    "ciano": "#0aa8c9",
    "azul": "#3f6fe0",
    "roxo": "#8a5cff",
}

TEMAS: dict[str, dict[str, str]] = {
    "claro": {
        "fundo": "#eceef4",  # área da conversa
        "superficie": "#ffffff",  # cabeçalho, cartões, caixa de mensagem
        "superficie2": "#f5f6fa",  # campos
        "superficie3": "#e4e6ee",  # hover e pressionado
        "borda": "#d9dce6",
        "borda_viva": "#b5b9cc",
        "texto": "#161925",
        "suave": "#525870",
        "fraco": "#878ca1",
        "acento": "#5141e6",
        "acento_hover": "#4333d2",
        "acento_texto": "#ffffff",
        "acento_suave": "#e6e3fd",
        "usuario": "#e3e0fc",
        "usuario_texto": "#1d165c",
        "vermelho": "#c4233e",
        "perigo_suave": "#fae3e7",
        "laranja": "#a85a00",
        "aviso_suave": "#fff0d9",
        "aviso_borda": "#f0b660",
        "verde": "#13805a",
        "codigo": "#f0f1f7",
        "codigo_texto": "#3a2f88",
        "sombra_rolagem": "#c4c7d6",
        "vidro": "rgba(255, 255, 255, 140)",  # painéis translúcidos sobre o fundo vivo
        "vidro_forte": "rgba(255, 255, 255, 185)",  # onde há texto para ler
        "vidro_hover": "rgba(255, 255, 255, 120)",
        "vidro_borda": "rgba(255, 255, 255, 220)",
    },
    "escuro": {
        "fundo": "#0f1117",
        "superficie": "#171a23",
        "superficie2": "#1e222e",
        "superficie3": "#282d3c",
        "borda": "#272c3a",
        "borda_viva": "#424961",
        "texto": "#e7e9f1",
        "suave": "#a2a8bd",
        "fraco": "#6d748b",
        "acento": "#8c7fff",
        "acento_hover": "#a095ff",
        "acento_texto": "#120d33",
        "acento_suave": "#272250",
        "usuario": "#262150",
        "usuario_texto": "#e5e1ff",
        "vermelho": "#ff6b80",
        "perigo_suave": "#3a1b23",
        "laranja": "#ffb45c",
        "aviso_suave": "#33240f",
        "aviso_borda": "#8a5a1c",
        "verde": "#3dd69a",
        "codigo": "#11141c",
        "codigo_texto": "#c7bfff",
        "sombra_rolagem": "#3a4055",
        "vidro": "rgba(30, 34, 48, 135)",
        "vidro_forte": "rgba(32, 36, 52, 180)",
        "vidro_hover": "rgba(255, 255, 255, 18)",
        "vidro_borda": "rgba(255, 255, 255, 28)",
    },
}

CORES: dict[str, str] = {}
TEMA_ATUAL = "claro"


def _carregar_tokens(nome: str) -> None:
    global TEMA_ATUAL
    TEMA_ATUAL = nome
    CORES.clear()
    CORES.update(_COMPAT)
    CORES.update(TEMAS[nome])
    # nomes antigos, usados por outras partes do app
    CORES["cinza"] = CORES["fraco"]
    CORES["acento_escuro"] = CORES["acento_hover"]
    CORES["verde_escuro"] = CORES["verde"]


_carregar_tokens("claro")

FONTE = '"Segoe UI Variable Text", "Segoe UI", "Noto Sans", sans-serif'
FONTE_TITULO = '"Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", sans-serif'
FONTE_MONO = '"Cascadia Mono", "Cascadia Code", Consolas, monospace'

# Texto e cor de cada estado ({nome} vira o nome de ativação; {detalhe}, o detalhe do estado). A cor é a mesma da bolha.
ESTADOS: dict[Estado, tuple[str, str]] = {
    Estado.CARREGANDO: ("Inicializando…", "#8a8fa8"),
    Estado.ESPERA: ("Cochilando · diga “{nome}”", "#8b7bff"),
    Estado.ACORDANDO: ("Acordando…", "#ff9f43"),
    Estado.OUVINDO: ("Na escuta · diga “{nome}”", "#2ee6a0"),
    Estado.CONVERSA: ("Pode falar", "#36e2c8"),
    Estado.GRAVANDO: ("Ouvindo você…", "#ff4f8b"),
    Estado.TRANSCREVENDO: ("Entendendo…", "#ff9f43"),
    Estado.RASCUNHO: ("Pode continuar · “{detalhe}” manda já", "#e05cff"),
    Estado.PENSANDO: ("Pensando…", "#4d8dff"),
    Estado.FALANDO: ("Falando…", "#ffb020"),
    Estado.APROVACAO: ("Esperando a sua permissão", "#ff8a00"),
    Estado.MUDO: ("Microfone desligado", "#8a8fa8"),
    Estado.SEM_MICROFONE: ("Sem microfone · tentando de novo", "#ff3d5a"),
    Estado.ERRO: ("Erro", "#ff3d5a"),
}
COR_TRABALHANDO = "#00d1ff"  # a bolha enquanto o Claude usa ferramentas (editando, rodando comandos...)


def cor_legivel(cor: str) -> str:
    """A cor de um estado ajustada para texto: mais escura no claro, mais clara no escuro."""
    from PySide6.QtGui import QColor

    base = QColor(cor)
    return (base.lighter(115) if TEMA_ATUAL == "escuro" else base.darker(150)).name()


# ---------------------------------------------------------------------- folha de estilo
# Componentes (componentes.py) se identificam pela propriedade "variante"; os nomes de objeto
# antigos (#primario, #pequeno, #perigo) continuam funcionando como apelidos.
_ESTILO = """
QMainWindow, QDialog { background: @fundo; }
QWidget { color: @texto; font-family: @fonte; font-size: 10pt; }

/* ---------- estrutura da janela ---------- */
QFrame#topo, QFrame#lateral { background: @vidro; border: 1px solid @vidro_borda; border-radius: 18px; }
QFrame#lateral QComboBox, QFrame#lateral QLineEdit { background: @vidro_hover; border-color: @vidro_borda; }
QFrame#lateral QLineEdit:focus { border-color: @acento; }
QFrame#lateral QPushButton[variante="secundario"] { background: @vidro_hover; border-color: @vidro_borda; }
QFrame#lateral QPushButton[variante="secundario"]:hover { background: @vidro_forte; border-color: @borda_viva; }
QLabel#tituloProjeto { font-weight: 700; }
QToolButton#opcoesProjeto { padding: 0 6px; color: @suave; font-weight: 700; border-radius: 8px; }
QToolButton#opcoesProjeto:hover { background: @vidro_forte; color: @texto; }
QListWidget#conversas { background: transparent; border: none; border-radius: 0; padding: 0; }
QListWidget#conversas::item { padding: 7px 8px; border-radius: 10px; border: 1px solid transparent; }
QListWidget#conversas::item:hover { background: @vidro_hover; }
QListWidget#conversas::item:selected { background: @vidro_forte; border-color: @vidro_borda; color: @texto; }
QListWidget#conversas::item:disabled { background: transparent; color: @fraco; }
QLabel#marca { font-family: @titulo; font-size: 15pt; font-weight: 600; color: @texto; }
QLabel#estado { font-size: 9.5pt; font-weight: 600; }
QLabel#versao { font-size: 8pt; color: @fraco; }
QFrame#faixaEstado { border: none; min-height: 2px; max-height: 2px; margin: 0 24px; }
QFrame#compositor { background: @vidro_forte; border: 1px solid @vidro_borda; border-radius: 18px; }
QFrame#compositor[foco="true"] { border-color: @acento; }

/* ---------- botões (componentes.Botao) ---------- */
QPushButton { background: @superficie; color: @texto; border: 1px solid @borda; border-radius: 10px;
              padding: 7px 14px; font-weight: 600; }
QPushButton:hover { background: @superficie2; border-color: @borda_viva; }
QPushButton:pressed { background: @superficie3; }
QPushButton:focus { border-color: @acento; }
QPushButton:disabled { color: @fraco; background: @superficie2; border-color: @borda; }

QPushButton[variante="primario"], QPushButton#primario {
    background: @acento; color: @acento_texto; border: 1px solid @acento; }
QPushButton[variante="primario"]:hover, QPushButton#primario:hover { background: @acento_hover; border-color: @acento_hover; }
QPushButton[variante="primario"]:disabled, QPushButton#primario:disabled {
    background: @acento_suave; border-color: @acento_suave; color: @fraco; }

QPushButton[variante="fantasma"], QPushButton#fantasma { background: transparent; border-color: transparent; color: @suave; }
QPushButton[variante="fantasma"]:hover, QPushButton#fantasma:hover { background: @superficie3; color: @texto; }

QPushButton[variante="perigo"], QPushButton#perigo { background: @perigo_suave; border-color: @perigo_suave; color: @vermelho; }
QPushButton[variante="perigo"]:hover, QPushButton#perigo:hover { border-color: @vermelho; }

QPushButton[tamanho="pequeno"], QPushButton#pequeno { padding: 4px 10px; font-size: 8.5pt; border-radius: 8px; }

QPushButton[variante="redondo"] { background: @acento; border: none; border-radius: 17px; padding: 0; }
QPushButton[variante="redondo"]:hover { background: @acento_hover; }
QPushButton[variante="redondo"]:disabled { background: @superficie3; }
QPushButton[variante="redondoPerigo"] { background: @perigo_suave; border: none; border-radius: 17px; padding: 0; }
QPushButton[variante="redondoPerigo"]:hover { border: 1px solid @vermelho; }

QFrame#cartaoAprovacao QPushButton[variante="primario"], QFrame#cartaoAprovacao QPushButton#primario {
    background: @laranja; border-color: @laranja; color: @superficie; }

/* botões de ícone (componentes.BotaoIcone) */
QToolButton { background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 6px; }
QToolButton:hover { background: @superficie3; }
QToolButton:pressed { background: @borda; }
QToolButton:checked { background: transparent; border-color: transparent; }
QToolButton:checked:hover { background: @superficie3; }
QToolButton:focus { border-color: @acento; }
QToolButton[variante="icone"][alerta="true"] { background: @perigo_suave; }
QToolButton::menu-indicator { image: none; width: 0; }

/* chips (componentes.Chip) */
QToolButton[variante="chip"], QLabel[variante="chip"] {
    background: @vidro; border: 1px solid @vidro_borda; border-radius: 9px; padding: 3px 10px;
    color: @suave; font-size: 8.5pt; }
QToolButton[variante="chip"]:hover { background: @superficie3; color: @texto; }
QToolButton[variante="chip"]:checked { background: @acento_suave; border-color: @acento; color: @texto; }

/* painel de escolha (componentes.PainelEscolha), que abre dos chips */
QFrame#painelEscolha { background: @superficie; border: 1px solid @borda_viva; border-radius: 12px; }
QFrame#divisorPainel { background: @borda; border: none; margin: 0 8px; }
QLabel#tituloSecao { color: @fraco; font-size: 8.5pt; font-weight: 600; padding: 6px 10px 3px 10px; }
QFrame#opcao { background: transparent; border: 1px solid transparent; border-radius: 8px; }
QFrame#opcao:hover { background: @superficie2; border-color: @borda; }
QFrame#opcao[marcado="true"] { background: @acento_suave; border-color: transparent; }
QLabel#opcaoTitulo { font-size: 9.5pt; font-weight: 600; color: @texto; }
QLabel#opcaoDica { font-size: 8.5pt; color: @suave; }
QLabel#marcaOpcao { border-radius: 4px; background: transparent; border: 1.5px solid @borda_viva; }
QLabel#marcaOpcao[ligado="true"] { background: @acento; border-color: @acento; }

/* ---------- campos (componentes.CampoTexto / Seletor) ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background: @superficie2; border: 1px solid @borda; border-radius: 10px; padding: 7px 10px;
    selection-background-color: @acento_suave; selection-color: @texto; }
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QPlainTextEdit:hover { border-color: @borda_viva; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: @acento; background: @superficie; }
QLineEdit:disabled, QComboBox:disabled { color: @fraco; }
QLineEdit[campo="embutido"], QLineEdit[campo="embutido"]:focus, QLineEdit[campo="embutido"]:hover {
    background: transparent; border: none; padding: 8px 4px; font-size: 10.5pt; }
QComboBox[campo="discreto"] { background: transparent; border-color: transparent; font-weight: 600; padding: 6px 10px; }
QComboBox[campo="discreto"]:hover { background: @superficie3; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox QAbstractItemView { background: @superficie; border: 1px solid @borda; border-radius: 10px; padding: 4px;
    selection-background-color: @acento_suave; selection-color: @texto; outline: none; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { width: 16px; border: none; background: transparent; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid @borda_viva; border-radius: 5px; background: @superficie2; }
QCheckBox::indicator:hover { border-color: @acento; }
QCheckBox::indicator:checked { background: @acento; border-color: @acento; }

/* ---------- conversa ---------- */
QScrollArea { border: none; background: transparent; }
QWidget#lista { background: transparent; }
QFrame#bolhaUsuario { background: @acento; border: none; border-radius: 16px; border-bottom-right-radius: 4px; }
QLabel#textoUsuario { color: @acento_texto; font-size: 10.5pt; }
QLabel#metaUsuario { color: @acento_texto; font-size: 8pt; }
QFrame#bolhaClaude { background: @vidro_forte; border: 1px solid @vidro_borda; border-radius: 16px;
                     border-top-left-radius: 4px; margin-right: 40px; }
QLabel#nomeAssistente { font-family: @titulo; font-size: 9.5pt; font-weight: 600; color: @texto; }
QFrame#atividade { background: transparent; border: none; border-left: 2px solid @borda; border-radius: 0; }
QFrame#cartao { background: @vidro_forte; border: 1px solid @vidro_borda; border-radius: 14px; }
QFrame#cartaoAprovacao { background: @aviso_suave; border: 1px solid @aviso_borda; border-radius: 14px; }
QFrame#cartaoAprovacao QLabel#autor { color: @laranja; }
QLabel#autor { color: @acento; font-size: 8.5pt; font-weight: 700; }
QLabel#acao { color: @suave; font-size: 9pt; }
QLabel#fala { color: @suave; background: transparent; border: none; border-top: 1px solid @borda;
              padding: 7px 0 0 0; font-size: 9pt; font-style: italic; }
QLabel#meta { color: @fraco; font-size: 8.5pt; }
QLabel#aviso { color: @fraco; font-size: 8.5pt; qproperty-alignment: AlignCenter; }
QLabel#avisoErro { color: @vermelho; font-size: 9pt; }
QLabel#tituloCartao { font-family: @titulo; font-size: 11.5pt; font-weight: 600; color: @texto; }
QLabel#detalhe { background: @codigo; border: 1px solid @borda; border-radius: 8px; padding: 8px;
                 font-family: @mono; font-size: 9pt; color: @codigo_texto; }
QFrame#arquivo { background: @vidro; border: 1px solid @vidro_borda; border-radius: 10px; }
QLabel#nomeArquivo { font-weight: 600; }
QTextBrowser#texto { background: transparent; border: none; selection-background-color: @acento_suave; }
QLabel#suave { color: @suave; font-size: 8.5pt; }
QLabel#rotulo { color: @suave; font-size: 8.5pt; }

/* ---------- listas, abas, menus ---------- */
QListWidget { background: @superficie; border: 1px solid @borda; border-radius: 12px; padding: 6px; outline: none; }
QListWidget::item { padding: 9px 8px; border-radius: 8px; margin: 1px 0; }
QListWidget::item:hover { background: @superficie2; }
QListWidget::item:selected { background: @acento_suave; color: @texto; }
QSplitter::handle { background: transparent; width: 8px; }
QTabWidget::pane { background: @superficie; border: 1px solid @borda; border-radius: 12px; top: -1px; }
QTabBar::tab { background: transparent; border: none; padding: 7px 12px; margin-right: 2px; color: @suave;
               border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: @texto; border-bottom-color: @acento; }
QTabBar::tab:hover { color: @texto; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 3px; }
QScrollBar::handle:vertical { background: @sombra_rolagem; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: @borda_viva; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 3px; }
QScrollBar::handle:horizontal { background: @sombra_rolagem; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QProgressBar { background: @superficie3; border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: @acento; border-radius: 3px; }
QToolTip { background: @superficie; color: @texto; border: 1px solid @borda; border-radius: 6px; padding: 5px 8px; }
QMenu { background: @superficie; border: 1px solid @borda; border-radius: 10px; padding: 5px; }
QMenu::item { padding: 7px 18px; border-radius: 6px; }
QMenu::item:selected { background: @acento_suave; color: @texto; }
QMenu::item:disabled { color: @fraco; }
QMenu::separator { height: 1px; background: @borda; margin: 4px 8px; }
QDialogButtonBox QPushButton { min-width: 84px; }
"""


def _montar_estilo() -> str:
    texto = _ESTILO.replace("@mono", FONTE_MONO).replace("@titulo", FONTE_TITULO).replace("@fonte", FONTE)
    for nome in sorted(CORES, key=len, reverse=True):  # "@superficie2" antes de "@superficie"
        texto = texto.replace(f"@{nome}", CORES[nome])
    return texto


ESTILO = _montar_estilo()


def estilo_completo() -> str:
    """O estilo mais as setinhas das listas e dos campos de número, desenhadas na hora (precisa do app Qt)."""
    import tempfile
    from pathlib import Path

    estilo = _montar_estilo()
    try:
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

        pasta = Path(tempfile.gettempdir()) / "hercules-tema"
        pasta.mkdir(parents=True, exist_ok=True)

        def seta(nome: str, pontos: tuple[tuple[float, float], ...], cor: str, lado: int = 24) -> str:
            imagem = QImage(lado, lado, QImage.Format.Format_ARGB32)
            imagem.fill(Qt.GlobalColor.transparent)
            pintor = QPainter(imagem)
            pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
            caneta = QPen(QColor(cor), 2.4 * lado / 24)
            caneta.setCapStyle(Qt.PenCapStyle.RoundCap)
            caneta.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pintor.setPen(caneta)
            caminho = QPainterPath(QPointF(*pontos[0]))
            for ponto in pontos[1:]:
                caminho.lineTo(QPointF(*ponto))
            pintor.drawPath(caminho)
            pintor.end()
            arquivo = pasta / f"{nome}-{TEMA_ATUAL}.png"
            imagem.save(str(arquivo))
            return arquivo.as_posix()

        baixo = seta("baixo", ((6, 9), (12, 15), (18, 9)), CORES["suave"])
        cima = seta("cima", ((6, 15), (12, 9), (18, 15)), CORES["suave"])
        marca = seta("marca", ((4, 8.5), (7, 11.5), (12.5, 4.5)), CORES["acento_texto"], 16)
    except Exception:
        return estilo
    return estilo + f"""
QComboBox::down-arrow {{ image: url({baixo}); width: 12px; height: 12px; border: none; margin-right: 8px; }}
QAbstractSpinBox::down-arrow {{ image: url({baixo}); width: 10px; height: 10px; border: none; }}
QAbstractSpinBox::up-arrow {{ image: url({cima}); width: 10px; height: 10px; border: none; }}
QCheckBox::indicator:checked {{ image: url({marca}); }}
"""


# ---------------------------------------------------------------------- troca de tema
_notificador = None
_preferencia = "sistema"


def notificador():
    """Objeto Qt com o sinal ``mudou`` (emitido depois de cada troca de tema)."""
    global _notificador
    if _notificador is None:
        from PySide6.QtCore import QObject, Signal

        class _Notificador(QObject):
            mudou = Signal()

        _notificador = _Notificador()
    return _notificador


def resolver(preferencia: str) -> str:
    """"claro", "escuro" ou "sistema" (segue o Windows) → "claro" ou "escuro"."""
    if preferencia in TEMAS:
        return preferencia
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark:
            return "escuro"
    except Exception:
        pass
    return "claro"


def aplicar(preferencia: str = "sistema") -> None:
    """Carrega os tokens, troca a folha de estilo do app e avisa os componentes."""
    global _preferencia, ESTILO
    from PySide6.QtWidgets import QApplication

    primeira = _notificador is None
    _preferencia = preferencia
    _carregar_tokens(resolver(preferencia))
    ESTILO = _montar_estilo()
    app = QApplication.instance()
    if app is not None:
        app.setStyleSheet(estilo_completo())
        if primeira:
            try:
                app.styleHints().colorSchemeChanged.connect(lambda *_: _preferencia == "sistema" and aplicar("sistema"))
            except Exception:
                pass
        for janela in app.topLevelWidgets():
            barra_de_titulo(janela)
    notificador().mudou.emit()


def barra_de_titulo(janela) -> None:
    """No Windows, deixa a barra de título escura no tema escuro (sem efeito fora do Windows)."""
    import sys

    from PySide6.QtWidgets import QDialog, QMainWindow

    if sys.platform != "win32" or not isinstance(janela, (QMainWindow, QDialog)) or not janela.isVisible():
        return
    try:
        import ctypes

        valor = ctypes.c_int(1 if TEMA_ATUAL == "escuro" else 0)
        hwnd = int(janela.winId())
        for atributo in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (e o número antigo)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, atributo, ctypes.byref(valor), ctypes.sizeof(valor)) == 0:
                break
    except Exception:
        pass
