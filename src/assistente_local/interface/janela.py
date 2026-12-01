"""Janela principal e ícone na bandeja do Windows."""

from __future__ import annotations

import copy
import os
import time

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QCheckBox,
    QPushButton,
    QSizePolicy,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import config as cfgmod
from .. import eventos as ev
from ..controlador import NOME_AREA_LIVRE
from ..marca import NOME_APP
from ..plataforma import LINUX
from ..texto_fala import uma_linha
from . import acoes, icones, tema
from .barra_lateral import BarraLateral, chave_do_caminho, nome_do_projeto, pode_continuar
from .componentes import Botao, BotaoIcone, BotaoRedondo, CampoTexto, Chip, PainelEscolha, Seletor
from .conversa import (
    BlocoResposta,
    BolhaUsuario,
    CaixaDeAprovacoes,
    CartaoAprovacao,
    CartaoCarregando,
    CartaoInfo,
    CartaoLogin,
    LinhaAviso,
    ListaConversa,
    PainelEspera,
    renderizar_entradas,
)
from .fundo import FundoVivo
from .janela_compacta import JanelaCompacta
from .orbe import Orbe
from .tema import CORES, ESTADOS, cor_legivel


def _mesmo_caminho(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class JanelaPrincipal(QMainWindow):
    def __init__(self, cfg: cfgmod.Config, controlador) -> None:
        super().__init__()
        self.cfg = cfg
        self.controlador = controlador
        self._bloco: BlocoResposta | None = None
        self._cartoes: dict[str, CartaoAprovacao] = {}
        self._linha_foco = ""  # chave da linha (projeto) cuja conversa está na tela
        self._acoes_marcar: list[QAction] = []  # "Marcar este momento" dos menus (só aparece com o diagnóstico ligado)
        self._abertos: dict[str, ev.PedidoAprovacao] = {}  # permissões esperando resposta, de todos os projetos
        self._aprovacao_da_vez = ""
        self._cartao_login: CartaoLogin | None = None
        self._estado = ev.Estado.CARREGANDO
        self._detalhe_estado = ""
        self._info_base = ""
        self._avisou_bandeja = False
        self._ultima_acao = float("-inf")
        self._saindo = False
        self.setWindowTitle(NOME_APP)
        self.setWindowIcon(icones.icone_app())
        self.resize(1200, 800)  # o tamanho ao restaurar; ela abre maximizada
        self.setMinimumSize(820, 520)
        if cfg.interface.sempre_no_topo:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._montar()
        self._menu = self._criar_menu()
        self._atualizar_diagnostico()
        self._bandeja = self._criar_bandeja()
        self._compacta = JanelaCompacta(
            self._menu,
            self._ao_clicar_compacta,
            cfg.ativacao.nome,
            fonte_voz=controlador.nivel_da_voz,
            no_topo=cfg.interface.bolinha_no_topo,
        )
        self._preencher_projetos()
        self._lateral.atualizar()
        self._carregando: CartaoCarregando | None = self._lista.adicionar(CartaoCarregando())
        self._timer_info = QTimer(self)
        self._timer_info.setSingleShot(True)
        self._timer_info.timeout.connect(self._info.hide)
        self._pintar_estado(ev.Estado.CARREGANDO, "")

    @property
    def tem_bandeja(self) -> bool:
        return self._bandeja is not None

    # ------------------------------------------------------------------ montagem
    def _montar(self) -> None:
        # o fundo vivo ocupa a janela toda; os painéis de vidro ficam por cima dele
        central = FundoVivo()
        self._fundo = central
        central.definir_fonte_trabalhando(lambda: time.monotonic() - self._ultima_acao < 3.0)
        janela = QHBoxLayout(central)
        janela.setContentsMargins(12, 12, 12, 12)
        janela.setSpacing(12)
        self._lateral = BarraLateral(self.controlador.historico, NOME_AREA_LIVRE)
        self._lateral.escolhida.connect(self._abrir_conversa)
        self._lateral.novo_projeto.connect(self._novo_projeto)
        self._lateral.pedido_no_projeto.connect(self._ao_pedir_no_projeto)
        self._lateral.pedido_na_linha.connect(self._ao_pedir_na_linha)
        self._lateral.memoria_externa_ligada = self.cfg.memoria_externa.ligada
        self._combo = self._lateral.projeto
        self._botao_nova = self._lateral.botao_nova
        coluna = QVBoxLayout()
        coluna.setContentsMargins(0, 0, 0, 0)
        coluna.setSpacing(0)
        janela.addWidget(self._lateral)
        janela.addLayout(coluna, 1)

        # topo: a bolinha e o estado à esquerda, os botões de ícone à direita
        topo = QFrame()
        topo.setObjectName("topo")
        linha = QHBoxLayout(topo)
        linha.setContentsMargins(14, 10, 12, 10)
        linha.setSpacing(12)
        self._orbe = Orbe(52)
        self._orbe.definir_fonte_voz(self.controlador.nivel_da_voz)
        identidade = QVBoxLayout()
        identidade.setSpacing(1)
        marca = QLabel(NOME_APP)
        marca.setObjectName("marca")
        self._rotulo_estado = QLabel("Inicializando…")
        self._rotulo_estado.setObjectName("estado")
        identidade.addStretch(1)
        identidade.addWidget(marca)
        identidade.addWidget(self._rotulo_estado)
        identidade.addStretch(1)
        self._botao_mic = BotaoIcone("mic", "Microfone ligado (Ctrl+M desliga)", alternavel=True)
        self._botao_mic.setChecked(True)
        self._botao_compacto = BotaoIcone("recolher", "Recolher para a bolinha flutuante")
        self._botao_config = BotaoIcone("config", "Configurações")
        self._botao_tema = BotaoIcone("lua", "Tema escuro")
        linha.addWidget(self._orbe)
        linha.addLayout(identidade, 1)
        for botao in (self._botao_mic, self._botao_compacto, self._botao_tema, self._botao_config):
            linha.addWidget(botao, 0, Qt.AlignmentFlag.AlignVCenter)

        # faixa fina na cor do estado, entre o topo e a conversa
        self._faixa = QFrame()
        self._faixa.setObjectName("faixaEstado")

        self._lista = ListaConversa()
        meio = QVBoxLayout()
        meio.setContentsMargins(0, 8, 0, 0)
        meio.setSpacing(8)
        self._caixa_aprovacoes = CaixaDeAprovacoes(self.controlador.responder_aprovacao)
        meio.addWidget(self._caixa_aprovacoes)  # permissões de outros projetos, em cima da conversa
        meio.addWidget(self._lista, 1)
        self._espera = PainelEspera(
            self.controlador.enviar_rascunho, self.controlador.descartar_rascunho, self.controlador.tirar_da_fila
        )
        meio.addWidget(self._espera)

        # rodapé: a caixa de mensagem e, embaixo, o modelo e a permissão
        rodape = QVBoxLayout()
        rodape.setContentsMargins(0, 8, 0, 0)
        rodape.setSpacing(6)
        self._compositor = QFrame()
        self._compositor.setObjectName("compositor")
        entrada = QHBoxLayout(self._compositor)
        entrada.setContentsMargins(14, 4, 5, 4)
        entrada.setSpacing(6)
        self._entrada = CampoTexto(f"Fale “{self.cfg.ativacao.nome}” ou escreva aqui…", embutido=True)
        self._entrada.installEventFilter(self)
        self._botao_parar = BotaoRedondo("parar", "Interrompe o Claude e a fala (Esc)")
        self._botao_parar.hide()
        self._botao_enviar = BotaoRedondo("enviar", "Enviar (Enter)")
        entrada.addWidget(self._entrada, 1)
        entrada.addWidget(self._botao_parar)
        entrada.addWidget(self._botao_enviar)
        chips = QHBoxLayout()
        chips.setContentsMargins(4, 0, 0, 0)
        chips.setSpacing(6)
        self._painel_claude = PainelEscolha(self._escolher_claude, parent=self)
        self._chip_modelo = Chip("…", dica="Modelo e esforço do Claude. Clique para trocar.")
        self._chip_permissao = Chip("…", dica="Quando o Claude pede a sua permissão. Clique para trocar.")
        for chip in (self._chip_modelo, self._chip_permissao):
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self._chip_modelo.clicked.connect(lambda: self._abrir_painel_claude(permissoes=False))
        self._chip_permissao.clicked.connect(lambda: self._abrir_painel_claude(permissoes=True))
        self._info = QLabel("")
        self._info.setObjectName("suave")
        self._info.setWordWrap(True)
        self._info.hide()  # só para avisos rápidos (copiei, não era comigo...)
        chips.addWidget(self._chip_modelo)
        chips.addWidget(self._chip_permissao)
        chips.addSpacing(6)
        chips.addWidget(self._info, 1)
        chips.addStretch(0)
        chips.setAlignment(Qt.AlignmentFlag.AlignLeft)
        rodape.addWidget(self._compositor)
        self.setFocusProxy(self._entrada)
        self._entrada.setFocus()
        rodape.addLayout(chips)

        # a conversa fica numa coluna central, para as linhas não esticarem pelo monitor todo
        conversa = QWidget()
        conversa.setMaximumWidth(960)
        dentro = QVBoxLayout(conversa)
        dentro.setContentsMargins(0, 0, 0, 0)
        dentro.setSpacing(0)
        dentro.addLayout(meio, 1)
        dentro.addLayout(rodape)
        centro = QHBoxLayout()
        centro.addStretch(1)
        centro.addWidget(conversa, 100)
        centro.addStretch(1)

        coluna.addWidget(topo)
        coluna.addWidget(self._faixa)
        coluna.addLayout(centro, 1)
        self.setCentralWidget(central)

        self._botao_mic.toggled.connect(self._alternar_mic)
        self._botao_compacto.clicked.connect(self.recolher)
        self._botao_config.clicked.connect(self._abrir_configuracoes)
        self._botao_tema.clicked.connect(self._alternar_tema)
        tema.notificador().mudou.connect(self._atualizar_botao_tema)
        self._atualizar_botao_tema()
        self._botao_nova.clicked.connect(self.controlador.nova_conversa)
        self._combo.activated.connect(self._ao_escolher_projeto)
        self._entrada.returnPressed.connect(self._enviar)
        self._botao_enviar.clicked.connect(self._enviar)
        self._botao_parar.clicked.connect(self.controlador.interromper)
        QShortcut(QKeySequence("Esc"), self, activated=self.controlador.interromper)
        QShortcut(QKeySequence("Ctrl+Shift+M"), self, activated=lambda: self.controlador.marcar_momento())
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._botao_mic.toggle)
        tema.notificador().mudou.connect(lambda: self._pintar_estado(self._estado, self._detalhe_estado))

    def eventFilter(self, objeto, evento) -> bool:  # noqa: N802 (nome do Qt)
        if objeto is getattr(self, "_entrada", None) and evento.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self._compositor.setProperty("foco", evento.type() == QEvent.Type.FocusIn)
            self._compositor.style().unpolish(self._compositor)
            self._compositor.style().polish(self._compositor)
        return super().eventFilter(objeto, evento)

    def _criar_menu(self) -> QMenu:
        """Menu da bandeja e do botão direito na bolinha."""
        menu = QMenu(self)
        self._status_menu: dict[str, QAction] = {}
        self._sub_projeto = None
        self._caminho_projeto_menu: str | None = None
        if LINUX:
            self._montar_menu_linux(menu)
            return menu
        menu.addAction("Mostrar janela", self.mostrar)
        self._acao_microfone(menu)
        menu.addAction("Nova conversa", self.controlador.nova_conversa)
        menu.addAction("Conversas salvas…", self._abrir_historico)
        self._acao_marcar(menu)
        menu.addAction("Configurações…", self._abrir_configuracoes)
        menu.addSeparator()
        self._acao_topo(menu)
        menu.addSeparator()
        menu.addAction("Sair", self.sair)
        return menu

    def _acao_microfone(self, menu: QMenu) -> None:
        self._acao_mic = menu.addAction("Microfone ligado")
        self._acao_mic.setCheckable(True)
        self._acao_mic.setChecked(True)
        self._acao_mic.toggled.connect(self._botao_mic.setChecked)

    def _acao_topo(self, menu: QMenu) -> None:
        self._acao_no_topo = menu.addAction("Sempre em primeiro plano")
        self._acao_no_topo.setCheckable(True)
        self._acao_no_topo.setChecked(self.cfg.interface.bolinha_no_topo)
        self._acao_no_topo.setToolTip("A bolinha fica por cima de todas as janelas")
        self._acao_no_topo.toggled.connect(self._definir_bolinha_no_topo)

    def _acao_marcar(self, menu: QMenu) -> None:
        acao = menu.addAction("Marcar este momento (diagnóstico)", lambda: self.controlador.marcar_momento())
        acao.setToolTip("Guarda no diagnóstico o instante em que algo ficou ruim (ou bom). Atalho: Ctrl+Shift+M")
        acao.setVisible(self.cfg.diagnostico.ligado)
        self._acoes_marcar.append(acao)

    def _atualizar_diagnostico(self) -> None:
        """Mostra que o modo diagnóstico está ligado (título da janela e menus) e libera o atalho de marcar."""
        ligado = self.cfg.diagnostico.ligado
        self.setWindowTitle(f"{NOME_APP} · diagnóstico ligado" if ligado else NOME_APP)
        for acao in self._acoes_marcar:
            acao.setVisible(ligado)

    def _montar_menu_linux(self, menu: QMenu) -> None:
        """Menu completo da bandeja do GNOME: status ao vivo, controles e os submenus Claude e Projeto."""
        for chave in ("estado", "voce", "resposta", "acao"):
            acao = menu.addAction("")
            acao.setVisible(False)
            acao.setEnabled(chave in ("voce", "resposta"))  # as duas falas abrem a janela
            if acao.isEnabled():
                acao.triggered.connect(self.mostrar)
            self._status_menu[chave] = acao
        self._status_menu["estado"].setVisible(True)
        menu.addSeparator()
        self._acao_parar = menu.addAction("Parar", self.controlador.interromper)
        self._acao_parar.setToolTip("Interrompe o Claude e a fala (Esc)")
        self._acao_parar.setEnabled(False)
        menu.addAction("Mostrar janela", self.mostrar)
        self._acao_recolher = menu.addAction("Recolher para a bolinha", self.recolher)
        menu.addSeparator()
        self._acao_microfone(menu)
        menu.addAction("Nova conversa", self.controlador.nova_conversa)
        menu.addAction("Conversas salvas…", self._abrir_historico)
        self._acao_marcar(menu)
        menu.addSeparator()
        # O appindicator do GNOME lê o menu inteiro antes do clique: os submenus já saem preenchidos
        # e são refeitos só quando algo muda (_atualizar_menu_linux). Refazer no aboutToShow (do
        # submenu ou do menu) esvazia o submenu enquanto ele abre, e ele pisca e fecha.
        self._sub_claude = menu.addMenu("Claude")
        self._sub_projeto = menu.addMenu("Projeto")
        menu.addSeparator()
        menu.addAction("Configurações…", self._abrir_configuracoes)
        self._acao_topo(menu)
        menu.addSeparator()
        menu.addAction("Sair", self.sair)
        self._atualizar_menu_linux()

    def _atualizar_menu_linux(self, caminho_atual: str | None = None) -> None:
        """Refaz o que o menu da bandeja mostra de configuração: submenus e a linha Recolher."""
        if getattr(self, "_sub_projeto", None) is None:
            return
        self._acao_recolher.setVisible(self.cfg.interface.janela_compacta)
        self._preencher_submenu_claude()
        self._preencher_menu_projeto(caminho_atual)

    def _preencher_submenu_claude(self) -> None:
        self._preencher_menu_claude(self._sub_claude, com_permissao=True)

    def _preencher_menu_projeto(self, caminho_atual: str | None = None) -> None:
        menu = self._sub_projeto
        if not isinstance(caminho_atual, str):  # o sinal aboutToShow não traz argumento
            caminho_atual = self._caminho_projeto_menu
        if caminho_atual is None:
            atual = self.controlador.projeto_atual
            caminho_atual = atual.caminho if atual is not None else None
        self._caminho_projeto_menu = caminho_atual
        projetos = self.controlador.projetos()
        assinatura = (caminho_atual, tuple((p.nome, p.caminho) for p in projetos))
        if menu.property("assinatura") == assinatura and not menu.isEmpty():
            return  # igual ao que já está aberto: não refaz
        menu.setProperty("assinatura", assinatura)
        menu.clear()
        grupo = QActionGroup(menu)
        for projeto in projetos:
            acao = menu.addAction(projeto.nome)
            acao.setCheckable(True)
            acao.setChecked(caminho_atual is not None and _mesmo_caminho(projeto.caminho, caminho_atual))
            grupo.addAction(acao)
            acao.triggered.connect(lambda _=False, c=projeto.caminho: self.controlador.trocar_projeto(c))

    def _linha_status(self, chave: str, rotulo: str, texto: str) -> None:
        acao = self._status_menu.get(chave)
        if acao is not None:
            acao.setText(uma_linha(f"{rotulo}: {texto}").replace("&", "&&"))
            acao.setVisible(bool(texto))

    def _atualizar_status_menu(self, evento: object) -> None:
        """Mantém as linhas de status do menu da bandeja (só no Linux) em dia com os eventos."""
        if not self._status_menu:
            return
        if isinstance(evento, ev.FalaUsuario):
            self._linha_status("voce", "Você", evento.texto)
        elif isinstance(evento, ev.InicioResposta):
            self._resposta_menu = ""
        elif isinstance(evento, ev.TextoClaude):
            self._resposta_menu = getattr(self, "_resposta_menu", "") + evento.texto
            self._linha_status("resposta", NOME_APP, self._resposta_menu)
        elif isinstance(evento, ev.FimResposta):
            self._linha_status("resposta", NOME_APP, evento.fala or evento.texto or getattr(self, "_resposta_menu", ""))
            self._linha_status("acao", "Claude", "")
        elif isinstance(evento, ev.AcaoClaude):
            self._linha_status("acao", "Claude", evento.descricao)

    def _definir_bolinha_no_topo(self, ligado: bool) -> None:
        """Liga ou desliga "Sempre em primeiro plano" da bolinha e guarda a escolha."""
        if self.cfg.interface.bolinha_no_topo != ligado:
            self.cfg.interface.bolinha_no_topo = ligado
            cfgmod.salvar(self.cfg)
        self._compacta.definir_no_topo(ligado)

    def _criar_bandeja(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        bandeja = QSystemTrayIcon(icones.icone_app(CORES["cinza"]), self)
        bandeja.setContextMenu(self._menu)
        bandeja.activated.connect(self._ao_clicar_bandeja)
        bandeja.setToolTip(NOME_APP)
        bandeja.show()
        return bandeja

    # ------------------------------------------------------------------ eventos do controlador
    def tratar_evento(self, evento: object) -> None:
        if isinstance(evento, (ev.ConversaCarregada, ev.ConversaNova, ev.ConversasMudaram, ev.FalaUsuario, ev.FimResposta)):
            self._lateral.atualizar_depois()
        if isinstance(evento, ev.LinhaMudou):
            self._lateral.definir_linha(evento)
            return
        if isinstance(evento, ev.LinhaFechada):
            self._lateral.tirar_linha(evento.chave)
            return
        if isinstance(evento, ev.LinhaRenovada):
            if evento.chave == self._linha_foco:
                self._lista.adicionar(LinhaAviso("Contexto renovado: a conversa continua, mais leve"))
                self._lista.rolar_para_o_fim()
            return
        if not self._eh_do_foco(evento):
            self._tratar_evento_de_fundo(evento)
            return
        self._compacta.tratar_evento(evento)
        self._atualizar_status_menu(evento)
        if isinstance(evento, ev.NivelMicrofone):
            self._orbe.definir_nivel(evento.nivel)
        elif isinstance(evento, ev.EstadoMudou):
            self._pintar_estado(evento.estado, evento.detalhe)
        elif isinstance(evento, ev.Carregando):
            if self._carregando is not None:
                self._carregando.atualizar(evento.mensagem, evento.fracao)
        elif isinstance(evento, ev.Pronto):
            self._ao_ficar_pronto(evento)
        elif isinstance(evento, ev.ProjetoAtual):
            self._ao_mudar_projeto(evento)
            self._atualizar_menu_linux(evento.caminho)
        elif isinstance(evento, ev.FalaUsuario):
            self._lista.adicionar(BolhaUsuario(evento.texto, evento.origem))
            self._lista.rolar_para_o_fim()
        elif isinstance(evento, ev.FalaIgnorada):
            self._info_temporaria(
                f"Ouvi “{evento.texto}”, mas não era comigo. Comece com “{self.cfg.ativacao.nome}”."
            )
        elif isinstance(evento, ev.Rascunho):
            self._espera.definir_rascunho(evento)
        elif isinstance(evento, ev.Fila):
            self._espera.definir_fila(evento.itens)
        elif isinstance(evento, ev.InicioResposta):
            self._bloco = self._lista.adicionar(BlocoResposta())
        elif isinstance(evento, ev.TextoClaude):
            self._bloco_atual().adicionar_texto(evento.texto)
        elif isinstance(evento, ev.AcaoClaude):
            self._ultima_acao = time.monotonic()
            self._bloco_atual().adicionar_acao(evento.descricao)
            self._orbe.marcar_acao(evento.ferramenta)
        elif isinstance(evento, ev.InfoClaude):
            self._mostrar_info_claude(evento)
        elif isinstance(evento, ev.ConfigAlterada):
            self.cfg = evento.cfg  # as configurações abrem já com o que mudou por voz
            self._preencher_projetos()  # o Claude pode ter cadastrado um projeto ou uma pasta de projetos
            self._atualizar_menu_linux()
        elif isinstance(evento, ev.FimResposta):
            self._bloco_atual().finalizar(evento)
            self._bloco = None
        elif isinstance(evento, ev.PedidoAprovacao):
            self._abertos[evento.id] = evento
            cartao = CartaoAprovacao(evento, self.controlador.responder_aprovacao)
            self._cartoes[evento.id] = cartao
            self._lista.adicionar(cartao)
            self._lista.rolar_para_o_fim()
            self._atualizar_caixa()
            if not self.isVisible() and self._bandeja is not None:
                self._bandeja.showMessage(NOME_APP, evento.pergunta, QSystemTrayIcon.MessageIcon.Warning, 8000)
        elif isinstance(evento, ev.AprovacaoDaVez):
            self._aprovacao_da_vez = evento.id
            self._atualizar_caixa()
        elif isinstance(evento, ev.AprovacaoResolvida):
            self._abertos.pop(evento.id, None)
            cartao = self._cartoes.pop(evento.id, None)
            if cartao is not None:
                cartao.resolver(evento.aprovado, evento.por)
            self._atualizar_caixa()
        elif isinstance(evento, ev.ConversaCarregada):
            self._carregar_conversa(evento)
        elif isinstance(evento, ev.ConversaNova):
            self._lista.adicionar(LinhaAviso("Nova conversa"))
        elif isinstance(evento, ev.LoginNecessario):
            self._mostrar_login()
        elif isinstance(evento, ev.LoginConfirmado):
            if self._cartao_login is not None:
                self._cartao_login.concluir()
        elif isinstance(evento, ev.Copiar):
            acoes.copiar(evento.texto)
            self._info_temporaria(f"Copiei {evento.descricao or 'o texto'} para a área de transferência (Ctrl+V cola).")
        elif isinstance(evento, ev.Abrir):
            if evento.na_pasta:
                acoes.mostrar_na_pasta(evento.caminho)
            else:
                acoes.abrir(evento.caminho)
        elif isinstance(evento, ev.Aviso):
            self._lista.adicionar(LinhaAviso(evento.mensagem, evento.nivel == "erro"))

    def _eh_do_foco(self, evento: object) -> bool:
        """O evento é da conversa que está na tela? (Eventos sem linha são sempre da conversa em foco.)"""
        if isinstance(evento, ev.ConversaCarregada):
            return True  # é ela que define qual conversa passa a estar na tela
        linha = getattr(evento, "linha", "")
        return not linha or not self._linha_foco or linha == self._linha_foco

    def _tratar_evento_de_fundo(self, evento: object) -> None:
        """O que uma linha em segundo plano mostra: só o essencial. O resto já foi para o histórico dela."""
        if isinstance(evento, ev.PedidoAprovacao):
            nome = evento.projeto or "Outro projeto"
            self._abertos[evento.id] = evento
            self._atualizar_caixa()  # os botões ficam na caixa em cima da conversa, sem sujar a conversa da tela
            if not self.isVisible() and self._bandeja is not None:
                self._bandeja.showMessage(
                    NOME_APP, f"{nome}: {evento.pergunta}", QSystemTrayIcon.MessageIcon.Warning, 8000
                )
        elif isinstance(evento, ev.AprovacaoResolvida):
            self._abertos.pop(evento.id, None)
            self._atualizar_caixa()
        elif isinstance(evento, ev.AprovacaoDaVez):
            self._aprovacao_da_vez = evento.id
            self._atualizar_caixa()
        elif isinstance(evento, ev.FimResposta) and evento.projeto == "Música" and (evento.fala or evento.texto):
            # a resposta da conversa de música aparece na conversa que está na tela (é o que você acabou de pedir)
            self._lista.adicionar(LinhaAviso(f"🎵 {evento.fala or evento.texto}", bool(evento.erro)))
            self._lista.rolar_para_o_fim()
        elif isinstance(evento, ev.FimResposta) and not evento.erro and (evento.fala or evento.texto):
            self._compacta.tratar_evento(evento)
            if not self.isVisible() and self._bandeja is not None and evento.projeto:
                self._bandeja.showMessage(
                    NOME_APP,
                    f"{evento.projeto}: {evento.fala or evento.texto}"[:200],
                    QSystemTrayIcon.MessageIcon.Information,
                    6000,
                )

    def _atualizar_caixa(self) -> None:
        """A caixa mostra as permissões dos outros projetos; as do projeto em foco ficam como cartões na conversa."""
        de_fora = [p for p in self._abertos.values() if p.linha and p.linha != self._linha_foco]
        self._caixa_aprovacoes.definir(de_fora, self._aprovacao_da_vez)

    def _carregar_conversa(self, evento: ev.ConversaCarregada) -> None:
        """Redesenha a lista com a conversa salva do projeto (ou vazia, numa conversa nova)."""
        self._linha_foco = evento.linha or self._linha_foco
        self._lista.limpar()
        self._carregando = None
        self._bloco = None
        self._cartoes.clear()
        login_pendente = self._cartao_login is not None and not self._cartao_login.concluido
        self._cartao_login = None
        if evento.entradas:
            renderizar_entradas(self._lista, evento.entradas)
            self._lista.adicionar(LinhaAviso("Conversa salva · continua daqui"))
        if login_pendente:
            self._mostrar_login()
        for pedido in self._abertos.values():  # permissões que já esperavam por esta conversa voltam como cartões
            if not pedido.linha or pedido.linha == self._linha_foco:
                cartao = CartaoAprovacao(pedido, self.controlador.responder_aprovacao)
                self._cartoes[pedido.id] = cartao
                self._lista.adicionar(cartao)
        self._atualizar_caixa()
        self._lista.rolar_para_o_fim()

    def _mostrar_login(self) -> None:
        if self._cartao_login is not None and not self._cartao_login.concluido:
            return
        self._cartao_login = CartaoLogin(self.controlador.abrir_login, self.controlador.confirmar_login)
        self._lista.adicionar(self._cartao_login)
        self._lista.rolar_para_o_fim()
        self.mostrar()

    def _abrir_historico(self, _marcado: bool = False, arquivo=None) -> None:
        from .janela_historico import JanelaHistorico

        self.mostrar()
        JanelaHistorico(self.controlador.historico, self.controlador.continuar_conversa, self, arquivo).exec()

    def _abrir_conversa(self, resumo) -> None:
        """Clique numa conversa da barra lateral: continua nela; se não der, abre só para leitura."""
        if resumo.arquivo == self.controlador.historico.arquivo_atual:
            return
        if pode_continuar(resumo):
            self.controlador.continuar_conversa(resumo.caminho_projeto, resumo.sessao)
        else:
            self._abrir_historico(arquivo=resumo.arquivo)

    def _bloco_atual(self) -> BlocoResposta:
        if self._bloco is None or self._bloco.finalizado:
            self._bloco = self._lista.adicionar(BlocoResposta())
        return self._bloco

    def _ao_ficar_pronto(self, evento: ev.Pronto) -> None:
        if self._carregando is not None:
            self._lista.remover(self._carregando)
            self._carregando = None
        nome = self.cfg.ativacao.nome
        if self.cfg.ativacao.modo == "continuo":
            como = "Modo contínuo: tudo o que você falar vai para o Claude."
        else:
            como = (
                f"Diga **“{nome}”** e o seu pedido. Por exemplo: "
                f"*“{nome}, explica o que esse projeto faz.”*"
            )
        janela = self.cfg.ativacao.janela_conversa_s
        texto = como
        palavra = self.cfg.ativacao.palavra_parar
        if self.cfg.ativacao.modo == "continuo":
            pass
        elif self.cfg.ativacao.nome_so_para_acordar:
            texto += (
                f"\n\nO nome só acorda: depois disso, tudo o que você falar é com ele, sem repetir o nome. "
                f"*“{palavra}”* o põe para dormir de novo, e aí é preciso chamar “{nome}” outra vez."
            )
        elif janela > 0:
            texto += f"\n\nDepois de cada resposta, por {janela:.0f} segundos, dá para continuar sem repetir o nome."
        espera, enviar = self.cfg.ativacao.espera_envio_s, self.cfg.ativacao.palavra_enviar
        if espera > 0:
            texto += (
                f"\n\nPode parar para pensar no meio do pedido: ele só vai depois de {espera:g} segundos de silêncio. "
                f"Para mandar na hora, termine com *“{enviar}”*. “Cancela” descarta o pedido antes de ir."
            )
        texto += (
            "\n\nDepois do nome, o Claude assume: fale do seu jeito, inclusive para trocar de projeto, começar "
            f"uma conversa nova, abrir ou copiar um arquivo, repetir ou desfazer. Para interromper na hora, diga "
            f"*“{palavra}”* (não precisa do nome).\n\n"
            "Tudo fica salvo: as conversas anteriores estão na barra à esquerda. Esc interrompe; Ctrl+M liga e desliga "
            "o microfone."
        )
        self._lista.adicionar(CartaoInfo("Tudo pronto", texto))
        self._info_base = f"Reconhecimento: {evento.reconhecimento} · Voz: {evento.voz} · {evento.claude}"
        self._orbe.setToolTip(self._info_base)

    def _mostrar_info_claude(self, evento: ev.InfoClaude) -> None:
        self._chip_modelo.setText(f"{evento.modelo} · esforço {evento.esforco}")
        self._chip_permissao.setText(f"Permissões: {evento.permissao}")
        origem = "confirmado pelo Claude Code" if evento.confirmado else "configurado; o Claude Code confirma ao abrir"
        self._chip_modelo.setToolTip(f"Modelo e esforço do Claude ({origem}). Clique para trocar.")

    def _preencher_menu_claude(self, menu: QMenu, com_permissao: bool = False) -> None:
        """Menu de modelo e esforço (chip e, no Linux, o submenu da bandeja, com as permissões):
        a opção atual vem marcada; escolher outra troca na hora."""
        from .configuracoes import _ESFORCOS, _MODELOS, _MODOS_PERMISSAO

        atual = self.cfg.claude
        # Refazer um submenu aberto da bandeja o fecha (o dbusmenu manda LayoutUpdated): só refaz se mudou.
        assinatura = (atual.modelo, atual.esforco, atual.modo_permissao, com_permissao)
        if menu.property("assinatura") == assinatura and not menu.isEmpty():
            return
        menu.setProperty("assinatura", assinatura)
        menu.clear()
        secoes = [
            ("Modelo", "modelo", _MODELOS, atual.modelo),
            ("Esforço", "esforco", _ESFORCOS, atual.esforco),
        ]
        if com_permissao:
            secoes.append(("Permissões", "modo_permissao", _MODOS_PERMISSAO, atual.modo_permissao))
        for titulo, campo, opcoes, valor_atual in secoes:
            if not menu.isEmpty():
                menu.addSeparator()
            cabecalho = menu.addAction(titulo)
            cabecalho.setEnabled(False)
            fonte = cabecalho.font()
            fonte.setBold(True)
            cabecalho.setFont(fonte)
            grupo = QActionGroup(menu)
            grupo.setExclusive(True)
            valores = [valor for valor, _ in opcoes]
            if valor_atual not in valores:  # um modelo escrito à mão nas configurações
                opcoes = [*opcoes, (valor_atual, valor_atual)]
            for valor, texto in opcoes:
                acao = menu.addAction(texto)
                acao.setCheckable(True)
                acao.setChecked(valor == valor_atual)
                grupo.addAction(acao)
                acao.triggered.connect(lambda _=False, c=campo, v=valor: self._escolher_claude(c, v))

    def _abrir_painel_claude(self, permissoes: bool) -> None:
        """Painel do chip: modelo e esforço, ou as permissões."""
        from .configuracoes import _ESFORCOS, _MODELOS, _MODOS_PERMISSAO

        atual = self.cfg.claude

        def separar(texto: str) -> tuple[str, str]:
            if " (" in texto and texto.endswith(")"):
                nome, dica = texto[:-1].split(" (", 1)
                return nome, dica[:1].upper() + dica[1:]
            return texto, ""

        def opcoes(lista, valor_atual, nomes=None):
            saida = []
            for valor, texto in lista:
                if nomes:
                    nome, dica = nomes.get(valor, texto), texto.split(": ", 1)[-1]
                    dica = dica[:1].upper() + dica[1:]
                else:
                    nome, dica = separar(texto)
                saida.append((valor, nome, dica))
            if valor_atual not in [v for v, *_ in saida]:  # um modelo escrito à mão nas configurações
                saida.append((valor_atual, valor_atual, ""))
            return saida

        if permissoes:
            nomes = {"auto": "Automático", "acceptEdits": "Aceitar edições", "default": "Perguntar sempre",
                     "plan": "Só planejar"}
            secoes = [("Permissões", "modo_permissao", opcoes(_MODOS_PERMISSAO, atual.modo_permissao, nomes),
                       atual.modo_permissao)]
            ancora = self._chip_permissao
        else:
            secoes = [
                ("Modelo", "modelo", opcoes(_MODELOS, atual.modelo), atual.modelo),
                ("Esforço", "esforco", opcoes(_ESFORCOS, atual.esforco), atual.esforco),
            ]
            ancora = self._chip_modelo
        self._painel_claude.montar(secoes)
        self._painel_claude.abrir_acima(ancora)

    def _escolher_claude(self, campo: str, valor: str) -> None:
        if getattr(self.cfg.claude, campo) == valor:
            return
        self.controlador.mudar_claude(**{campo: valor})

    def _ao_mudar_projeto(self, evento: ev.ProjetoAtual) -> None:
        self._linha_foco = chave_do_caminho(evento.caminho)
        indice = -1
        for i in range(self._combo.count()):
            dado = self._combo.itemData(i)
            if dado and _mesmo_caminho(dado, evento.caminho):
                indice = i
                break
        if indice < 0:
            self._combo.addItem(evento.nome, evento.caminho)
            indice = self._combo.count() - 1
        self._combo.blockSignals(True)
        self._combo.setCurrentIndex(indice)
        self._combo.blockSignals(False)
        self._combo.setToolTip(evento.caminho)
        sufixo = " · continuando a conversa de antes" if evento.retomada else ""
        self._lista.adicionar(LinhaAviso(f"Projeto: {evento.nome}{sufixo}"))

    def _pintar_estado(self, estado: ev.Estado, detalhe: str) -> None:
        self._estado = estado
        self._detalhe_estado = detalhe
        texto, cor = ESTADOS.get(estado, ("", CORES["cinza"]))
        texto = texto.format(nome=self.cfg.ativacao.nome, detalhe=detalhe)
        if estado is ev.Estado.ERRO and detalhe:
            texto = f"Erro: {detalhe[:90]}"
        self._rotulo_estado.setText(texto)
        self._linha_status("estado", "Estado", texto)
        if estado is not ev.Estado.PENSANDO:
            self._linha_status("acao", "Claude", "")
        self._rotulo_estado.setStyleSheet(f"color: {cor_legivel(cor)};")
        self._faixa.setStyleSheet(f"background: {cor};")
        self._orbe.definir_estado(estado)
        self._fundo.definir_estado(estado)
        self._botao_parar.setVisible(estado in (ev.Estado.PENSANDO, ev.Estado.FALANDO, ev.Estado.APROVACAO))
        if getattr(self, "_acao_parar", None) is not None:
            self._acao_parar.setEnabled(estado in (ev.Estado.PENSANDO, ev.Estado.FALANDO, ev.Estado.APROVACAO))
        if self._bandeja is not None:
            self._bandeja.setIcon(icones.icone_app(cor))
            self._bandeja.setToolTip(f"{NOME_APP}: {texto}")

    def _info_temporaria(self, texto: str, ms: int = 7000) -> None:
        self._info.setText(texto)
        self._info.show()
        self._timer_info.start(ms)

    # ------------------------------------------------------------------ ações
    def _preencher_projetos(self) -> None:
        atual = self.controlador.projeto_atual
        self._combo.blockSignals(True)
        self._combo.clear()
        fora = {chave_do_caminho(c) for c in (*self.cfg.projetos.arquivados, *self.cfg.projetos.removidos)}
        projetos = list(self.controlador.projetos())
        for novo in self.cfg.projetos.lista:
            if novo.caminho and not any(_mesmo_caminho(novo.caminho, p.caminho) for p in projetos):
                projetos.append(novo)
        for projeto in projetos:
            if chave_do_caminho(projeto.caminho) in fora:
                continue
            self._combo.addItem(projeto.nome, projeto.caminho)
            self._combo.setItemData(self._combo.count() - 1, projeto.caminho, Qt.ItemDataRole.ToolTipRole)
        if atual is not None:
            for i in range(self._combo.count()):
                if _mesmo_caminho(self._combo.itemData(i), atual.caminho):
                    self._combo.setCurrentIndex(i)
                    break
        self._combo.blockSignals(False)
        self._atualizar_lateral()

    def _ao_escolher_projeto(self, indice: int) -> None:
        caminho = self._combo.itemData(indice)
        if caminho:
            self.controlador.trocar_projeto(caminho)

    def _novo_projeto(self) -> None:
        pasta = QFileDialog.getExistingDirectory(self, "Escolha a pasta do novo projeto")
        if pasta:
            self.adicionar_projeto(os.path.normpath(pasta))

    def adicionar_projeto(self, caminho: str) -> None:
        """Guarda a pasta como projeto (se ainda não for um) e passa a trabalhar nela.

        Se ela estava arquivada ou tinha sido removida, volta para a lista."""
        novo = copy.deepcopy(self.cfg)
        self._tirar_das_listas(novo, caminho)
        existentes = self.controlador.projetos()
        conhecidos = [*existentes, *cfgmod.projetos_disponiveis(novo)]
        if not any(_mesmo_caminho(p.caminho, caminho) for p in conhecidos):
            nome = nome_do_projeto(caminho, {p.nome for p in conhecidos})
            novo.projetos.lista.append(cfgmod.Projeto(nome, caminho))
        if novo.projetos != self.cfg.projetos:
            self._aplicar_projetos(novo)
        self.controlador.trocar_projeto(caminho)

    def _ao_pedir_na_linha(self, acao: str, chave: str) -> None:
        """Menu da barra lateral sobre a linha de trabalho de um projeto."""
        if acao == "focar":
            self.controlador.trocar_projeto(chave)
        elif acao == "parar":
            self.controlador.interromper_linha(chave)
        elif acao == "descansar":
            self.controlador.descansar_linha(chave)
        elif acao == "ouvir":
            self.controlador.ouvir_resposta(chave)
        elif acao == "renovar":
            self.controlador.renovar_linha(chave)
        elif acao == "registrar":
            self.controlador.registrar_linha(chave)

    def _ao_pedir_no_projeto(self, acao: str, nome: str, caminho: str) -> None:
        if acao == "arquivar":
            self.arquivar_projeto(caminho)
        elif acao == "restaurar":
            novo = copy.deepcopy(self.cfg)
            self._tirar_das_listas(novo, caminho)
            self._aplicar_projetos(novo)
        elif acao == "remover":
            apagar = self._confirmar_remocao(nome)
            if apagar is not None:
                self.remover_projeto(caminho, apagar)

    def _confirmar_remocao(self, nome: str) -> bool | None:
        """None: desistiu. Senão, se é para apagar também as conversas."""
        caixa = QMessageBox(self)
        caixa.setIcon(QMessageBox.Icon.Question)
        caixa.setWindowTitle("Remover projeto")
        caixa.setText(f"Remover “{nome}” do {NOME_APP}?")
        caixa.setInformativeText("A pasta no computador não é apagada.")
        apagar = QCheckBox("Apagar também as conversas salvas (não dá para desfazer)")
        caixa.setCheckBox(apagar)
        remover = caixa.addButton("Remover", QMessageBox.ButtonRole.DestructiveRole)
        cancelar = caixa.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        caixa.setDefaultButton(cancelar)
        caixa.setEscapeButton(cancelar)
        caixa.exec()
        return apagar.isChecked() if caixa.clickedButton() is remover else None

    def arquivar_projeto(self, caminho: str) -> None:
        novo = copy.deepcopy(self.cfg)
        self._tirar_das_listas(novo, caminho)
        novo.projetos.arquivados.append(caminho)
        self._aplicar_projetos(novo)
        self.controlador.retirar_projeto(caminho)

    def remover_projeto(self, caminho: str, apagar_conversas: bool = False) -> None:
        novo = copy.deepcopy(self.cfg)
        self._tirar_das_listas(novo, caminho)
        novo.projetos.lista = [p for p in novo.projetos.lista if not _mesmo_caminho(p.caminho, caminho)]
        novo.projetos.removidos.append(caminho)
        self._aplicar_projetos(novo)
        self.controlador.retirar_projeto(caminho, apagar_conversas)

    @staticmethod
    def _tirar_das_listas(cfg: cfgmod.Config, caminho: str) -> None:
        """Tira a pasta dos arquivados e dos removidos."""
        for lista in (cfg.projetos.arquivados, cfg.projetos.removidos):
            lista[:] = [c for c in lista if not _mesmo_caminho(c, caminho)]

    def _aplicar_projetos(self, novo: cfgmod.Config) -> None:
        cfgmod.salvar(novo)
        self.cfg = novo
        self.controlador.aplicar_config(novo)
        # o controlador aplica em outra thread: a lista daqui já sai da configuração nova
        self._preencher_projetos()
        self._atualizar_menu_linux()

    def _atualizar_lateral(self) -> None:
        p = self.cfg.projetos
        self._lateral.definir_projetos([(i.nome, i.caminho) for i in p.lista if i.caminho], p.arquivados, p.removidos)

    def _enviar(self) -> None:
        texto = self._entrada.text().strip()
        if texto:
            self.controlador.enviar_texto(texto)
            self._entrada.clear()

    def _alternar_mic(self, ligado: bool) -> None:
        self.controlador.definir_microfone(ligado)
        self._botao_mic.definir_icone("mic" if ligado else "mic_off")
        self._botao_mic.definir_alerta(not ligado)
        self._botao_mic.setToolTip("Microfone ligado (Ctrl+M desliga)" if ligado else "Microfone desligado (Ctrl+M liga)")
        acao = getattr(self, "_acao_mic", None)
        if acao is not None:
            acao.setChecked(ligado)
            acao.setText("Microfone ligado" if ligado else "Microfone desligado")

    def _alternar_tema(self) -> None:
        """Troca entre claro e escuro e guarda a escolha (deixa de seguir o sistema)."""
        novo = "claro" if tema.TEMA_ATUAL == "escuro" else "escuro"
        self.cfg.interface.tema = novo
        cfgmod.salvar(self.cfg)
        tema.aplicar(novo)

    def _atualizar_botao_tema(self) -> None:
        escuro = tema.TEMA_ATUAL == "escuro"
        self._botao_tema.definir_icone("sol" if escuro else "lua")
        self._botao_tema.setToolTip("Mudar para o tema claro" if escuro else "Mudar para o tema escuro")

    def _abrir_configuracoes(self) -> None:
        from .configuracoes import DialogoConfiguracoes

        self.mostrar()
        dialogo = DialogoConfiguracoes(self.cfg, self, self.controlador.grafias_aprendidas())
        if dialogo.exec():
            novo = dialogo.resultado()
            for caminho, grafia in dialogo.grafias_a_esquecer:
                self.controlador.esquecer_grafia(caminho, grafia)
            cfgmod.salvar(novo)
            no_topo_mudou = novo.interface.sempre_no_topo != self.cfg.interface.sempre_no_topo
            self.cfg = novo
            self._atualizar_diagnostico()
            self._lateral.memoria_externa_ligada = novo.memoria_externa.ligada
            self.controlador.aplicar_config(novo)
            self._preencher_projetos()
            self._atualizar_menu_linux()
            tema.aplicar(novo.interface.tema)
            self._pintar_estado(self._estado, "")
            self._compacta.nome_ativacao = novo.ativacao.nome
            self._acao_no_topo.blockSignals(True)
            self._acao_no_topo.setChecked(novo.interface.bolinha_no_topo)
            self._acao_no_topo.blockSignals(False)
            self._compacta.definir_no_topo(novo.interface.bolinha_no_topo)
            self._atualizar_compacta()
            if no_topo_mudou:
                self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, novo.interface.sempre_no_topo)
                self.show()

    # ------------------------------------------------------------------ janela e bandeja
    def mostrar(self) -> None:
        """Traz a janela. Se estava escondida ou minimizada, ela abre maximizada, no monitor da bolinha."""
        if not self.isVisible() or self.isMinimized():
            if self._compacta.isVisible() and self._compacta.screen() is not self.screen():
                self.setWindowState(Qt.WindowState.WindowNoState)
                self.setGeometry(self._compacta.screen().availableGeometry().adjusted(80, 60, -80, -60))
            self.showMaximized()
        self.raise_()
        self.activateWindow()

    def recolher(self) -> None:
        """Esconde a janela e deixa só a bolinha (ou a bandeja, se a bolinha estiver desligada)."""
        if self.cfg.interface.janela_compacta or self._bandeja is not None:
            self.hide()
        else:
            self.showMinimized()

    def _ao_clicar_compacta(self) -> None:
        self.mostrar()

    def _atualizar_compacta(self) -> None:
        """A bolinha aparece quando a janela principal não está à vista."""
        janela_a_vista = self.isVisible() and not self.isMinimized()
        mostrar = self.cfg.interface.janela_compacta and not janela_a_vista and not self._saindo
        if mostrar and not self._compacta.isVisible():
            self._compacta.show()
        elif not mostrar and self._compacta.isVisible():
            self._compacta.hide()

    def atualizar_compacta_depois(self) -> None:
        QTimer.singleShot(0, self._atualizar_compacta)

    def showEvent(self, evento) -> None:  # noqa: N802 (nome do Qt)
        super().showEvent(evento)
        tema.barra_de_titulo(self)
        self._lateral.atualizar_depois()
        self.atualizar_compacta_depois()

    def hideEvent(self, evento) -> None:  # noqa: N802 (nome do Qt)
        super().hideEvent(evento)
        self.atualizar_compacta_depois()

    def changeEvent(self, evento) -> None:  # noqa: N802 (nome do Qt)
        super().changeEvent(evento)
        if evento.type() == QEvent.Type.WindowStateChange:
            self.atualizar_compacta_depois()

    def _ao_clicar_bandeja(self, motivo) -> None:
        if motivo in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self.mostrar()

    def closeEvent(self, evento) -> None:  # noqa: N802 (nome do Qt)
        if not self._saindo and self.cfg.interface.fechar_para_bandeja and self._bandeja is not None:
            evento.ignore()
            self.hide()
            if not self._avisou_bandeja and not self.cfg.interface.janela_compacta:
                self._bandeja.showMessage(
                    NOME_APP,
                    "Continuo ouvindo aqui na bandeja. Para fechar de vez, use “Sair” no menu deste ícone.",
                    QSystemTrayIcon.MessageIcon.Information,
                    5000,
                )
                self._avisou_bandeja = True
            return
        self._saindo = True
        evento.accept()
        QApplication.instance().quit()

    def sair(self) -> None:
        self._saindo = True
        self._compacta.hide()
        if self._bandeja is not None:
            self._bandeja.hide()
        QApplication.instance().quit()
