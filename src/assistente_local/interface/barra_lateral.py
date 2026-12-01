"""Barra lateral da janela: o projeto, "Nova conversa" e as conversas salvas, separadas por projeto."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QSize, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import eventos as ev
from ..historico import Historico, ResumoConversa
from . import acoes
from .componentes import Botao, CampoTexto, Seletor

LARGURA = 292
_ARQUIVO = Qt.ItemDataRole.UserRole
_GRUPO = Qt.ItemDataRole.UserRole + 1  # só nos títulos de projeto: (nome, caminho)
_ARQUIVADOS = "arquivados"  # o título da seção no fim da lista


def chave_do_caminho(caminho: str) -> str:
    return os.path.normcase(os.path.abspath(caminho))


def agrupar_por_projeto(resumos: list[ResumoConversa]) -> list[tuple[str, list[ResumoConversa]]]:
    """(chave, conversas) por pasta de projeto: as conversas da mais recente para a mais antiga, e primeiro o
    projeto usado por último. A chave é a pasta (ou o nome, nas conversas antigas sem pasta)."""
    grupos: dict[str, list[ResumoConversa]] = {}
    for resumo in sorted(resumos, key=lambda r: r.atualizado, reverse=True):
        chave = chave_do_caminho(resumo.caminho_projeto) if resumo.caminho_projeto else resumo.projeto
        grupos.setdefault(chave, []).append(resumo)
    return list(grupos.items())


def nome_do_projeto(caminho: str, usados: set[str]) -> str:
    """Nome para um projeto novo: o da pasta; se já houver um igual, junta a pasta de cima (ou um número)."""
    pasta = Path(caminho)
    nome = pasta.name or str(pasta)
    existentes = {u.casefold() for u in usados}
    candidato = nome
    if candidato.casefold() in existentes and pasta.parent.name:
        candidato = f"{nome} ({pasta.parent.name})"
    numero = 2
    while candidato.casefold() in existentes:
        candidato = f"{nome} {numero}"
        numero += 1
    return candidato


def quando(momento: datetime, hoje: date) -> str:
    """A hora, se a conversa é de hoje; senão, a data."""
    return momento.strftime("%H:%M" if momento.date() == hoje else "%d/%m/%Y")


def pode_continuar(resumo: ResumoConversa) -> bool:
    return bool(resumo.sessao and resumo.caminho_projeto and os.path.isdir(resumo.caminho_projeto))


# Como cada estado de uma linha aparece ao lado do nome do projeto: (símbolo, cor, texto da dica).
_ESTADOS_DA_LINHA = {
    "ociosa": ("●", "#3fb27f", "Pronto, esperando você"),
    "pensando": ("◉", "#e0a030", "Trabalhando agora"),
    "aprovacao": ("▲", "#e0602f", "Esperando a sua resposta"),
    "renovando": ("◌", "#8a8f98", "Renovando o contexto"),
    "aguardando_vaga": ("◌", "#8a8f98", "Esperando uma vaga: todas as linhas estão ocupadas"),
    "descansando": ("○", "#8a8f98", "Em repouso (o Claude Code fechou para liberar memória)"),
}


def indicador_da_linha(linha: ev.LinhaMudou | None) -> tuple[str, str, str]:
    """(texto, cor, dica) do indicador de um projeto. Sem linha, nada aparece."""
    if linha is None:
        return "", "", ""
    simbolo, cor, dica = _ESTADOS_DA_LINHA.get(linha.estado, ("●", "#8a8f98", ""))
    texto = simbolo
    if linha.fila:
        texto += f" {linha.fila}"
        dica += f" · {linha.fila} na fila"
    if linha.resposta_nova:
        texto += " ✉"
        dica += " · resposta nova"
    if linha.contexto_pct is not None:
        dica += f" · contexto {linha.contexto_pct:.0f}% usado"
        if linha.tokens:
            dica += f" ({linha.tokens:,} tokens)".replace(",", ".")
        if linha.contexto_pct >= 40:
            texto += f" {linha.contexto_pct:.0f}%"  # só aparece quando a conversa já está grande
            if linha.contexto_pct >= 75:
                cor = "#e0602f"
            elif linha.contexto_pct >= 55:
                cor = "#e0a030"
    if linha.custo_usd:
        dica += f" · US$ {linha.custo_usd:.2f}"
    return texto, cor, dica


class BarraLateral(QFrame):
    """``escolhida`` sai com o resumo da conversa clicada; ``novo_projeto``, quando pedem para escolher uma pasta."""

    escolhida = Signal(object)
    novo_projeto = Signal()
    pedido_no_projeto = Signal(str, str, str)  # ação ("arquivar", "restaurar" ou "remover"), nome e pasta
    pedido_na_linha = Signal(str, str)  # ação ("focar", "parar", "descansar") e a chave da linha (pasta do projeto)

    def __init__(self, historico: Historico, area_livre: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("lateral")
        self.setFixedWidth(LARGURA)
        self._historico = historico
        self._resumos: dict[str, ResumoConversa] = {}
        self._recolhidos: set[str] = set()  # projetos fechados com um clique no título
        self._area_livre = area_livre  # nome do "projeto" que não pode ser arquivado nem removido
        self._fixos: list[tuple[str, str]] = []  # projetos adicionados: aparecem mesmo sem conversas
        self._arquivados: dict[str, str] = {}  # chave → pasta
        self._removidos: set[str] = set()
        self._ver_arquivados = False
        self.memoria_externa_ligada = False  # mostra "Registrar na memória externa agora" no menu do projeto
        self._linhas: dict[str, ev.LinhaMudou] = {}  # estado ao vivo de cada projeto que tem uma linha de trabalho

        self.projeto = Seletor()
        self.projeto.setToolTip("Projeto: a pasta em que o Claude trabalha")
        self.botao_nova = Botao("Nova conversa", "primario", icone="mais")
        botao_projeto = Botao("Novo projeto", icone="pasta", dica="Escolher uma pasta do computador")
        botao_projeto.clicked.connect(lambda _=False: self.novo_projeto.emit())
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
        for widget in (self.projeto, self.botao_nova, botao_projeto, self._busca):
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

    def definir_projetos(
        self, fixos: list[tuple[str, str]], arquivados: list[str] = (), removidos: list[str] = ()
    ) -> None:
        self._fixos = list(fixos)
        self._arquivados = {chave_do_caminho(c): c for c in arquivados}
        self._removidos = {chave_do_caminho(c) for c in removidos}
        self._preencher()

    def atualizar(self) -> None:
        self._resumos = {str(r.arquivo): r for r in self._historico.listar()}
        self._preencher()

    def definir_linha(self, linha: ev.LinhaMudou) -> None:
        """O estado ao vivo de um projeto mudou (pensando, fila, resposta nova...)."""
        if self._linhas.get(linha.chave) != linha:
            self._linhas[linha.chave] = linha
            self.atualizar_depois()

    def tirar_linha(self, chave: str) -> None:
        if self._linhas.pop(chave, None) is not None:
            self.atualizar_depois()

    def _preencher(self) -> None:
        busca = self._busca.text().strip().casefold()
        rolagem = self.lista.verticalScrollBar().value()
        self.lista.clear()
        visiveis = [r for r in self._resumos.values() if busca in f"{r.titulo} {r.projeto}".casefold()]
        grupos = [
            (chave, conversas[0].projeto, conversas[0].caminho_projeto, conversas)
            for chave, conversas in agrupar_por_projeto(visiveis)
        ]
        presentes = {grupo[0] for grupo in grupos}
        sem_conversas = [*self._fixos, *((Path(c).name or c, c) for c in self._arquivados.values())]
        for nome, caminho in sem_conversas:
            chave = chave_do_caminho(caminho)
            if chave not in presentes and busca in nome.casefold():
                presentes.add(chave)
                grupos.append((chave, nome, caminho, []))
        grupos = [g for g in grupos if g[0] not in self._removidos]
        for chave, nome, caminho, conversas in grupos:
            if chave not in self._arquivados:
                self._adicionar_projeto(chave, nome, caminho, conversas, bool(busca))
        arquivados = [g for g in grupos if g[0] in self._arquivados]
        if arquivados:
            aberta = bool(busca) or self._ver_arquivados
            item = QListWidgetItem(f"{'▾' if aberta else '▸'}  Arquivados ({len(arquivados)})")
            item.setData(_GRUPO, _ARQUIVADOS)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.lista.addItem(item)
            if aberta:
                for chave, nome, caminho, conversas in arquivados:
                    self._adicionar_projeto(chave, nome, caminho, conversas, bool(busca))
        self.lista.verticalScrollBar().setValue(rolagem)

    def _adicionar_projeto(
        self, chave: str, nome: str, caminho: str, conversas: list[ResumoConversa], buscando: bool
    ) -> None:
        arquivado = chave in self._arquivados
        # os arquivados começam fechados; os outros, abertos. O clique no título inverte
        aberto = buscando or ((chave in self._recolhidos) == arquivado)
        cabecalho = QListWidgetItem()
        cabecalho.setData(_GRUPO, (chave, nome, caminho))
        cabecalho.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.lista.addItem(cabecalho)
        quadro = QWidget()
        linha = QHBoxLayout(quadro)
        linha.setContentsMargins(0, 0, 0, 0)
        titulo = QLabel(f"{'▾' if aberto else '▸'}  {nome}")
        titulo.setObjectName("tituloProjeto")
        titulo.setToolTip(caminho)
        titulo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        titulo.setMinimumWidth(1)  # um nome comprido é cortado, sem empurrar o botão
        opcoes = QToolButton()
        opcoes.setObjectName("opcoesProjeto")
        opcoes.setText("⋯")
        opcoes.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        opcoes.setToolTip("Opções do projeto")
        opcoes.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        opcoes.clicked.connect(
            lambda _=False, b=opcoes, d=(chave, nome, caminho): self._menu_do_projeto(d).popup(
                b.mapToGlobal(b.rect().bottomLeft())
            )
        )
        linha.addWidget(titulo, 1)
        texto_estado, cor_estado, dica_estado = indicador_da_linha(self._linhas.get(chave))
        if texto_estado:
            indicador = QLabel(texto_estado)
            indicador.setObjectName("indicadorLinha")
            indicador.setStyleSheet(f"color: {cor_estado}; font-weight: 600;")
            indicador.setToolTip(dica_estado)
            indicador.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            linha.addWidget(indicador)
        linha.addWidget(opcoes)
        cabecalho.setSizeHint(QSize(0, 42))  # conta o respiro que o estilo põe em cada item
        self.lista.setItemWidget(cabecalho, quadro)
        if not aberto:
            return
        hoje = datetime.now().date()
        atual = self._historico.arquivo_atual
        for resumo in conversas:
            texto = " ".join(resumo.titulo.split())
            item = QListWidgetItem(f"{texto}\n{quando(resumo.atualizado, hoje)}")
            item.setData(_ARQUIVO, str(resumo.arquivo))
            item.setToolTip(texto)
            self.lista.addItem(item)
            if atual is not None and resumo.arquivo == atual:
                self.lista.setCurrentItem(item)

    def _resumo_do_item(self, item: QListWidgetItem | None) -> ResumoConversa | None:
        return self._resumos.get(item.data(_ARQUIVO)) if item is not None else None

    # ------------------------------------------------------------------ ações
    def _ao_clicar(self, item: QListWidgetItem) -> None:
        grupo = item.data(_GRUPO)
        if grupo is not None:
            if grupo == _ARQUIVADOS:
                self._ver_arquivados = not self._ver_arquivados
            else:
                self._recolhidos ^= {grupo[0]}
            QTimer.singleShot(0, self._preencher)  # refaz depois que o clique terminar
            return
        resumo = self._resumo_do_item(item)
        if resumo is not None:
            self.escolhida.emit(resumo)

    def _menu_do_projeto(self, grupo) -> QMenu:
        chave, nome, caminho = grupo
        menu = QMenu(self)
        if nome != self._area_livre and caminho:
            if chave in self._arquivados:
                menu.addAction("Restaurar", lambda: self.pedido_no_projeto.emit("restaurar", nome, caminho))
            else:
                menu.addAction("Arquivar", lambda: self.pedido_no_projeto.emit("arquivar", nome, caminho))
            menu.addAction("Remover do app…", lambda: self.pedido_no_projeto.emit("remover", nome, caminho))
        linha = self._linhas.get(chave)
        if linha is not None:
            menu.addSeparator()
            focar = menu.addAction("Falar com este projeto", lambda: self.pedido_na_linha.emit("focar", chave))
            focar.setEnabled(not linha.foco)
            ouvir = menu.addAction("Ouvir a última resposta", lambda: self.pedido_na_linha.emit("ouvir", chave))
            ouvir.setEnabled(linha.resposta_nova)
            parar = menu.addAction("Parar este projeto", lambda: self.pedido_na_linha.emit("parar", chave))
            parar.setEnabled(linha.estado in ("pensando", "aprovacao", "aguardando_vaga"))
            descansar = menu.addAction(
                "Liberar memória (fechar o Claude Code dele)", lambda: self.pedido_na_linha.emit("descansar", chave)
            )
            descansar.setEnabled(linha.estado == "ociosa")
            renovar = menu.addAction("Renovar o contexto agora", lambda: self.pedido_na_linha.emit("renovar", chave))
            renovar.setEnabled(linha.estado in ("ociosa", "descansando"))
            if self.memoria_externa_ligada:
                registrar = menu.addAction(
                    "Registrar na memória externa agora", lambda: self.pedido_na_linha.emit("registrar", chave)
                )
                registrar.setEnabled(linha.estado == "ociosa")
            menu.addSeparator()
        abrir = menu.addAction("Abrir pasta", lambda: acoes.abrir(caminho))
        abrir.setEnabled(os.path.isdir(caminho))
        return menu

    def _abrir_menu(self, ponto) -> None:
        item = self.lista.itemAt(ponto)
        grupo = item.data(_GRUPO) if item is not None else None
        if grupo is not None:
            if grupo != _ARQUIVADOS:
                self._menu_do_projeto(grupo).exec(self.lista.viewport().mapToGlobal(ponto))
            return
        resumo = self._resumo_do_item(item)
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
