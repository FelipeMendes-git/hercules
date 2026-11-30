"""Barra lateral da janela: o projeto, "Nova conversa" e as conversas salvas, separadas por projeto."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QFrame, QListWidget, QListWidgetItem, QMenu, QVBoxLayout, QWidget

from ..historico import Historico, ResumoConversa
from . import acoes
from .componentes import Botao, CampoTexto, Seletor

LARGURA = 292
_ARQUIVO = Qt.ItemDataRole.UserRole
_GRUPO = Qt.ItemDataRole.UserRole + 1  # só nos títulos de projeto


def agrupar_por_projeto(resumos: list[ResumoConversa]) -> list[tuple[str, list[ResumoConversa]]]:
    """(projeto, conversas): as conversas da mais recente para a mais antiga, e primeiro o projeto usado por último."""
    grupos: dict[str, list[ResumoConversa]] = {}
    for resumo in sorted(resumos, key=lambda r: r.atualizado, reverse=True):
        grupos.setdefault(resumo.projeto, []).append(resumo)
    return list(grupos.items())


def quando(momento: datetime, hoje: date) -> str:
    """A hora, se a conversa é de hoje; senão, a data."""
    return momento.strftime("%H:%M" if momento.date() == hoje else "%d/%m/%Y")


def pode_continuar(resumo: ResumoConversa) -> bool:
    return bool(resumo.sessao and resumo.caminho_projeto and os.path.isdir(resumo.caminho_projeto))


class BarraLateral(QFrame):
    """``escolhida`` sai com o resumo da conversa clicada."""

    escolhida = Signal(object)

    def __init__(self, historico: Historico, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("lateral")
        self.setFixedWidth(LARGURA)
        self._historico = historico
        self._resumos: dict[str, ResumoConversa] = {}
        self._recolhidos: set[str] = set()  # projetos fechados com um clique no título

        self.projeto = Seletor()
        self.projeto.setToolTip("Projeto: a pasta em que o Claude trabalha")
        self.botao_nova = Botao("Nova conversa", "primario", icone="mais")
        self._busca = CampoTexto("Buscar conversas…")
        self._busca.setClearButtonEnabled(True)
        self.lista = QListWidget()
        self.lista.setObjectName("conversas")
        self.lista.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.lista.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lista.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.lista.setCursor(Qt.CursorShape.PointingHandCursor)

        coluna = QVBoxLayout(self)
        coluna.setContentsMargins(12, 14, 12, 12)
        coluna.setSpacing(8)
        for widget in (self.projeto, self.botao_nova, self._busca):
            coluna.addWidget(widget)
        coluna.addWidget(self.lista, 1)

        # vários eventos chegam juntos: um relógio curto junta todos numa atualização só
        self._relogio = QTimer(self)
        self._relogio.setSingleShot(True)
        self._relogio.setInterval(200)
        self._relogio.timeout.connect(self.atualizar)
        self._busca.textChanged.connect(lambda _: self._preencher())
        self.lista.itemClicked.connect(self._ao_clicar)
        self.lista.itemActivated.connect(self._ao_clicar)
        self.lista.customContextMenuRequested.connect(self._abrir_menu)

    # ------------------------------------------------------------------ conteúdo
    def atualizar_depois(self) -> None:
        self._relogio.start()

    def atualizar(self) -> None:
        self._resumos = {str(r.arquivo): r for r in self._historico.listar()}
        self._preencher()

    def _preencher(self) -> None:
        busca = self._busca.text().strip().casefold()
        atual = self._historico.arquivo_atual
        rolagem = self.lista.verticalScrollBar().value()
        self.lista.clear()
        hoje = datetime.now().date()
        visiveis = [r for r in self._resumos.values() if busca in f"{r.titulo} {r.projeto}".casefold()]
        for projeto, conversas in agrupar_por_projeto(visiveis):
            aberto = bool(busca) or projeto not in self._recolhidos  # a busca mostra tudo o que achou
            cabecalho = QListWidgetItem(f"{'▾' if aberto else '▸'}  {projeto}")
            cabecalho.setData(_GRUPO, projeto)
            cabecalho.setFlags(Qt.ItemFlag.ItemIsEnabled)
            fonte = self.lista.font()
            fonte.setBold(True)
            cabecalho.setFont(fonte)
            self.lista.addItem(cabecalho)
            if not aberto:
                continue
            for resumo in conversas:
                titulo = " ".join(resumo.titulo.split())
                item = QListWidgetItem(f"{titulo}\n{quando(resumo.atualizado, hoje)}")
                item.setData(_ARQUIVO, str(resumo.arquivo))
                item.setToolTip(titulo)
                self.lista.addItem(item)
                if atual is not None and resumo.arquivo == atual:
                    self.lista.setCurrentItem(item)
        self.lista.verticalScrollBar().setValue(rolagem)

    def _resumo_do_item(self, item: QListWidgetItem | None) -> ResumoConversa | None:
        return self._resumos.get(item.data(_ARQUIVO)) if item is not None else None

    # ------------------------------------------------------------------ ações
    def _ao_clicar(self, item: QListWidgetItem) -> None:
        projeto = item.data(_GRUPO)
        if projeto is not None:
            self._recolhidos ^= {projeto}
            QTimer.singleShot(0, self._preencher)  # refaz depois que o clique terminar
            return
        resumo = self._resumo_do_item(item)
        if resumo is not None:
            self.escolhida.emit(resumo)

    def _abrir_menu(self, ponto) -> None:
        resumo = self._resumo_do_item(self.lista.itemAt(ponto))
        if resumo is None:
            return
        menu = QMenu(self)
        menu.addAction(
            "Copiar conversa", lambda: acoes.copiar(self._historico.exportar_markdown(resumo.arquivo))
        )
        menu.addAction("Exportar como texto…", lambda: self._exportar(resumo))
        menu.addAction("Abrir pasta das conversas", lambda: acoes.abrir(str(self._historico.pasta)))
        menu.exec(self.lista.viewport().mapToGlobal(ponto))

    def _exportar(self, resumo: ResumoConversa) -> None:
        documentos = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        sugestao = os.path.join(documentos, f"Conversa {resumo.projeto} {resumo.inicio:%Y-%m-%d %H-%M}.md")
        destino, _ = QFileDialog.getSaveFileName(self, "Exportar conversa", sugestao, "Markdown (*.md);;Texto (*.txt)")
        if destino:
            Path(destino).write_text(self._historico.exportar_markdown(resumo.arquivo), encoding="utf-8")
            acoes.mostrar_na_pasta(destino)
