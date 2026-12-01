"""Janela de configurações."""

from __future__ import annotations

import copy
import logging
import os
import threading

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config as cfgmod
from .. import inicializacao, modelos, pronuncia, spotify, voz
from ..audio import dispositivos
from . import acoes
from ..marca import NOME_APP, NOME_ATIVACAO_PADRAO
from ..memoria_externa import achar_skills
from ..plataforma import NOME_SISTEMA

ROTULO_VOZ_SISTEMA = "Voz do Windows" if NOME_SISTEMA == "Windows" else "Voz do sistema (eSpeak)"
from ..saudacao import ESTILOS, OCASIOES

log = logging.getLogger(__name__)

_LISTAS_FRASES = [
    ("aberturas", "Aberturas"),
    ("frases_chamado", "Depois da abertura, quando eu só chamo"),
    ("frases_pedido", "Depois da abertura, quando já peço junto"),
    *[(chave, f"Abertura especial: {rotulo}") for chave, rotulo in OCASIOES.items()],
]
_OUVIR = "Ouvir uma saudação"

_MODOS_ATIVACAO = [
    ("nome", "Chamar pelo nome antes de pedir"),
    ("continuo", "Contínuo: tudo o que eu falar vai para o Claude"),
]
_MODOS_PERMISSAO = [
    ("auto", "Automático: só pergunta o que for arriscado (como no Claude Code)"),
    ("acceptEdits", "Edita arquivos sem perguntar; pergunta antes de comandos"),
    ("default", "Pergunta antes de editar arquivos e de rodar comandos"),
    ("plan", "Só planeja, sem alterar nada"),
]
_MODELOS = [
    ("claude-opus-5-5", "Opus 5.5 (o mais capaz)"),
    ("claude-sonnet-5-5", "Sonnet 5.5 (mais rápido)"),
    ("claude-haiku-5-5", "Haiku 5.5 (o mais rápido)"),
    ("", "Padrão do Claude Code"),
]
_ESFORCOS = [
    ("", "Padrão do Claude Code"),
    ("low", "Baixo (mais rápido e econômico)"),
    ("medium", "Médio (equilíbrio)"),
    ("high", "Alto (pensa com cuidado)"),
    ("xhigh", "Muito alto"),
    ("max", "Máximo"),
]


def _combo(opcoes: list[tuple[str, str]], atual: str) -> QComboBox:
    caixa = QComboBox()
    for valor, texto in opcoes:
        caixa.addItem(texto, valor)
    indice = caixa.findData(atual)
    if indice < 0 and atual:
        caixa.addItem(atual, atual)
        indice = caixa.count() - 1
    caixa.setCurrentIndex(max(0, indice))
    return caixa


def _juntar(valores: list[str]) -> str:
    return ", ".join(valores)


def _separar(texto: str) -> list[str]:
    return [parte.strip() for parte in texto.replace(";", ",").split(",") if parte.strip()]


def _dica(texto: str) -> QLabel:
    rotulo = QLabel(texto)
    rotulo.setObjectName("suave")
    rotulo.setWordWrap(True)
    return rotulo


def _numero(minimo: float, maximo: float, valor: float, passo: float = 1.0, casas: int = 0, sufixo: str = ""):
    caixa = QDoubleSpinBox() if casas else QSpinBox()
    caixa.setRange(minimo, maximo)
    caixa.setSingleStep(passo)
    if casas:
        caixa.setDecimals(casas)
    if sufixo:
        caixa.setSuffix(sufixo)
    caixa.setValue(valor)
    return caixa


class DialogoConfiguracoes(QDialog):
    _voz_testada = Signal(str)
    _saudacao_testada = Signal(str)
    _spotify_atualizado = Signal(str, str)  # (estado, mensagem de erro)

    def __init__(self, cfg: cfgmod.Config, pai=None, aprendidas: dict[str, list[str]] | None = None) -> None:
        super().__init__(pai)
        self.setWindowTitle("Configurações")
        self.setMinimumWidth(780)
        self._cfg = copy.deepcopy(cfg)
        self._aprendidas = {caminho: list(lista) for caminho, lista in (aprendidas or {}).items()}
        self.grafias_a_esquecer: list[tuple[str, str]] = []  # (pasta do projeto, grafia) que o usuário apagou
        abas = QTabWidget()
        abas.addTab(self._aba_ativacao(), "Ativação")
        abas.addTab(self._aba_saudacao(), "Saudação")
        abas.addTab(self._aba_audio(), "Áudio")
        abas.addTab(self._aba_voz(), "Voz")
        abas.addTab(self._aba_reconhecimento(), "Reconhecimento")
        abas.addTab(self._aba_desempenho(), "Desempenho")
        abas.addTab(self._aba_claude(), "Claude")
        abas.addTab(self._aba_projetos(), "Projetos")
        abas.addTab(self._aba_linhas(), "Linhas")
        abas.addTab(self._aba_memoria_externa(), "Memória externa")
        abas.addTab(self._aba_diagnostico(), "Diagnóstico")
        abas.addTab(self._aba_spotify(), "Spotify")
        abas.addTab(self._aba_janela(), "Janela")
        botoes = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        botoes.button(QDialogButtonBox.StandardButton.Save).setText("Salvar")
        botoes.button(QDialogButtonBox.StandardButton.Save).setObjectName("primario")
        botoes.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        botoes.accepted.connect(self.accept)
        botoes.rejected.connect(self.reject)
        coluna = QVBoxLayout(self)
        coluna.addWidget(abas)
        coluna.addWidget(botoes)
        self._voz_testada.connect(self._fim_teste_voz)
        self._saudacao_testada.connect(self._fim_teste_saudacao)
        self._spotify_atualizado.connect(self._mostrar_spotify)
        self._rodar_spotify(spotify.status)

    # ------------------------------------------------------------------ abas
    def _aba_ativacao(self) -> QWidget:
        a = self._cfg.ativacao
        aba = QWidget()
        form = QFormLayout(aba)
        self._modo = _combo(_MODOS_ATIVACAO, a.modo)
        self._nome = QLineEdit(a.nome)
        self._apelidos = QLineEdit(_juntar(a.apelidos))
        self._apelidos.setPlaceholderText("outras grafias, separadas por vírgula")
        self._janela = _numero(0, 120, a.janela_conversa_s, 1, 0, " s")
        self._similaridade = _numero(0.5, 1.0, a.similaridade_minima, 0.02, 2)
        self._responder = QCheckBox("Responder “Pode falar.” quando eu só chamar o nome (sem saudação)")
        self._responder.setChecked(a.responder_ao_chamado)
        self._so_acordar = QCheckBox("O nome só acorda: depois disso, tudo o que eu falar é com ele")
        self._so_acordar.setChecked(a.nome_so_para_acordar)
        self._so_acordar.toggled.connect(lambda ligado: self._janela.setEnabled(not ligado))
        self._palavra_parar = QLineEdit(a.palavra_parar)
        self._palavra_enviar = QLineEdit(a.palavra_enviar)
        self._espera_envio = _numero(0, 30, a.espera_envio_s, 0.5, 1, " s")
        self._juntar = _numero(0, 60, a.juntar_pedido_s, 1, 0, " s")
        form.addRow("Como chamar", self._modo)
        form.addRow("Nome do assistente", self._nome)
        form.addRow("Outras grafias", self._apelidos)
        form.addRow("", self._so_acordar)
        form.addRow("Palavra para parar", self._palavra_parar)
        form.addRow("Palavra para mandar", self._palavra_enviar)
        form.addRow("Mandar depois de um silêncio de", self._espera_envio)
        form.addRow("Juntar com o pedido anterior até", self._juntar)
        form.addRow("Continuar sem o nome por", self._janela)
        form.addRow("Exigência ao reconhecer o nome", self._similaridade)
        form.addRow("", self._responder)
        self._janela.setEnabled(not a.nome_so_para_acordar)
        form.addRow(
            _dica(
                "O nome é o que você fala para chamar o assistente. Escolha um nome que não apareça muito nas suas "
                "conversas. Se o reconhecimento escrever o nome de outro jeito, ponha essa grafia em “Outras grafias”. "
                "Com “O nome só acorda” marcado, depois de chamar, tudo o que você fala vai para ele, até a palavra "
                "para parar (ou até ele cochilar sozinho, sem uso, como em ⚙ → Desempenho); aí o nome volta a ser "
                "preciso. A palavra para parar interrompe o Claude e a fala na hora, mesmo sem o nome; por isso deve "
                "ser incomum. Em “Continuar sem o nome” (quando o nome vale para todo pedido), 0 desliga a janela. "
                "O pedido falado só vai para o Claude depois do silêncio escolhido (0 = assim que você para), ou "
                "na hora, se você terminar com a palavra para mandar. Se você completar o pedido logo depois de "
                "mandar, e o Claude ainda não tiver mexido em nada, ele recebe tudo junto; senão, vai para a fila."
            )
        )
        return aba

    def _aba_saudacao(self) -> QWidget:
        s = self._cfg.saudacao
        aba = QWidget()
        form = QFormLayout(aba)
        self._quando_saudar = _combo(
            [
                ("acordar", "Na primeira chamada depois de um tempo parado"),
                ("sempre", "Toda vez que eu chamar"),
                ("nunca", "Nunca"),
            ],
            s.quando,
        )
        self._tratamento = QLineEdit(s.tratamento)
        self._tratamento.setPlaceholderText("como o assistente chama você (ex.: mestre)")
        self._tratamento.setToolTip("Usado só na saudação de abertura.")
        # Uma caixa só para as frases; o seletor escolhe qual lista está sendo editada.
        self._lista_frases = _combo(_LISTAS_FRASES, "aberturas")
        self._frases_por_lista = {campo: "\n".join(getattr(s, campo)) for campo, _ in _LISTAS_FRASES}
        self._lista_editada = "aberturas"
        self._editor_frases = QPlainTextEdit(self._frases_por_lista["aberturas"])
        self._editor_frases.setFixedHeight(165)
        self._lista_frases.currentIndexChanged.connect(self._trocar_lista_frases)
        self._musica = QLineEdit(s.musica)
        self._musica.setPlaceholderText("vazio = vinheta do app")
        escolher = QPushButton("Escolher…")
        escolher.clicked.connect(self._escolher_musica)
        vinheta = QPushButton("Usar a vinheta")
        vinheta.clicked.connect(lambda: self._musica.setText(""))
        linha_musica = QHBoxLayout()
        linha_musica.addWidget(self._musica, 1)
        linha_musica.addWidget(escolher)
        linha_musica.addWidget(vinheta)
        self._estilo = _combo(list(ESTILOS.items()), s.estilo)
        self._estilo.setEnabled(not s.musica.strip())
        self._musica.textChanged.connect(lambda texto: self._estilo.setEnabled(not texto.strip()))
        self._volume_musica = _numero(0.0, 1.0, s.volume_musica, 0.05, 2)
        self._botao_ouvir = QPushButton(_OUVIR)
        self._botao_ouvir.setToolTip("Toca uma saudação sorteada da lista que está aberta acima.")
        self._botao_ouvir.clicked.connect(self._testar_saudacao)
        form.addRow("Quando cumprimentar", self._quando_saudar)
        form.addRow("Como chamar você", self._tratamento)
        form.addRow("Frases", self._lista_frases)
        form.addRow("", self._editor_frases)
        form.addRow("Vinheta", self._estilo)
        form.addRow("Música de fundo", linha_musica)
        form.addRow("Volume da música", self._volume_musica)
        form.addRow("", self._botao_ouvir)
        form.addRow(
            _dica(
                "A saudação é fixa e não passa pelo Claude: uma abertura e uma frase, uma por linha, sorteadas sem "
                "repetir as últimas. {periodo} vira “Bom dia”, “Boa tarde” ou “Boa noite” e {tratamento} vira como "
                "chamar você (o Claude também passa a chamar você assim). Nas ocasiões especiais, metade das vezes a "
                "abertura é a da ocasião. Quando você já fala o pedido junto, a saudação toca enquanto o Claude "
                "trabalha, sem atrasar nada. As frases são gravadas uma vez com a voz escolhida e depois tocam na hora."
            )
        )
        return aba

    def _trocar_lista_frases(self) -> None:
        self._frases_por_lista[self._lista_editada] = self._editor_frases.toPlainText()
        self._lista_editada = self._lista_frases.currentData()
        self._editor_frases.setPlainText(self._frases_por_lista[self._lista_editada])

    def _escolher_musica(self) -> None:
        arquivo, _ = QFileDialog.getOpenFileName(
            self, "Escolha a música de fundo", "", "Áudio (*.mp3 *.wav *.ogg *.flac *.m4a *.aac *.opus)"
        )
        if arquivo:
            self._musica.setText(arquivo.replace("/", "\\"))

    def _ler_saudacao(self) -> cfgmod.Saudacao:
        self._frases_por_lista[self._lista_editada] = self._editor_frases.toPlainText()

        def linhas(campo: str) -> list[str]:
            return [linha.strip() for linha in self._frases_por_lista[campo].splitlines() if linha.strip()]

        return cfgmod.Saudacao(
            quando=self._quando_saudar.currentData(),
            tratamento=self._tratamento.text().strip(),
            musica=self._musica.text().strip(),
            estilo=self._estilo.currentData(),
            volume_musica=float(self._volume_musica.value()),
            **{campo: linhas(campo) for campo, _ in _LISTAS_FRASES},
        )

    def _testar_saudacao(self) -> None:
        cfg_saudacao, cfg_voz = self._ler_saudacao(), self._ler_voz()
        lista = self._lista_editada  # toca uma saudação da lista aberta (a da ocasião, se for uma)
        com_pedido = lista == "frases_pedido"
        ocasiao_forcada = lista if lista in OCASIOES else None
        self._botao_ouvir.setEnabled(False)
        self._botao_ouvir.setText("Preparando…")

        def trabalho() -> None:
            erro = ""
            try:
                import sounddevice as sd

                from ..saudacao import TAXA, Saudacoes

                saudacoes = Saudacoes(cfg_saudacao, cfg_voz)
                montado = saudacoes.montar(
                    com_pedido=com_pedido, ocasiao_forcada=ocasiao_forcada, criar_voz=lambda: voz.criar(cfg_voz)
                )
                if montado is None:
                    raise RuntimeError("não consegui montar a saudação")
                sd.play(montado[0], TAXA)
                sd.wait()
            except Exception as falha:
                log.exception("Falha ao testar a saudação")
                erro = str(falha)
            self._saudacao_testada.emit(erro)

        threading.Thread(target=trabalho, daemon=True).start()

    def _fim_teste_saudacao(self, erro: str) -> None:
        self._botao_ouvir.setEnabled(True)
        self._botao_ouvir.setText(_OUVIR if not erro else "Falhou; ouvir de novo")

    def _aba_audio(self) -> QWidget:
        a = self._cfg.audio
        aba = QWidget()
        form = QFormLayout(aba)
        self._microfone = _combo([("", f"Padrão do {NOME_SISTEMA}")] + [(n, n) for _, n in dispositivos.listar(True)], a.microfone)
        self._saida = _combo([("", f"Padrão do {NOME_SISTEMA}")] + [(n, n) for _, n in dispositivos.listar(False)], a.saida)
        self._limiar = _numero(0.2, 0.95, a.limiar_vad, 0.05, 2)
        self._silencio = _numero(300, 3000, a.silencio_fim_ms, 50, 0, " ms")
        self._volume = _numero(0.1, 2.0, a.volume, 0.1, 1)
        self._sons = QCheckBox("Tocar sons curtos de aviso")
        self._sons.setChecked(a.sons)
        form.addRow("Microfone", self._microfone)
        form.addRow("Saída de som", self._saida)
        form.addRow("Sensibilidade da detecção de voz", self._limiar)
        form.addRow("Silêncio que encerra a fala", self._silencio)
        form.addRow("Volume da voz", self._volume)
        form.addRow("", self._sons)
        form.addRow(
            _dica(
                "Na sensibilidade, valores maiores pedem mais certeza de que é voz (bom em lugar barulhento). "
                "Se o app cortar você no meio da frase, aumente o silêncio que encerra a fala. "
                "Trocar de microfone ou de saída vale depois de reiniciar o app."
            )
        )
        return aba

    def _aba_voz(self) -> QWidget:
        v = self._cfg.voz
        aba = QWidget()
        form = QFormLayout(aba)
        self._motor = _combo([("kokoro", "Kokoro (natural, roda no PC)"), ("sapi", ROTULO_VOZ_SISTEMA)], v.motor)
        self._voz_kokoro = _combo(list(voz.VOZES_KOKORO.items()), v.voz)
        vozes_windows = voz.vozes_windows()
        # A config pode guardar só parte do nome ("Daniel"): seleciona a voz completa que contém esse nome.
        atual_windows = next((n for n in vozes_windows if v.voz_sapi and v.voz_sapi.lower() in n.lower()), v.voz_sapi)
        self._voz_windows = _combo([(n, n) for n in vozes_windows] or [(v.voz_sapi, v.voz_sapi)], atual_windows)
        self._voz_kokoro.currentIndexChanged.connect(self._sugerir_reserva)
        self._velocidade = _numero(0.6, 1.6, v.velocidade, 0.05, 2)
        self._botao_testar = QPushButton("Testar voz")
        self._botao_testar.clicked.connect(self._testar_voz)
        self._botao_pronuncia = QPushButton("Abrir dicionário de pronúncia")
        self._botao_pronuncia.setToolTip("Como a voz fala termos em inglês e siglas (vale na hora, sem reiniciar)")
        self._botao_pronuncia.clicked.connect(self._abrir_pronuncia)
        form.addRow("Motor", self._motor)
        form.addRow("Voz do Kokoro", self._voz_kokoro)
        form.addRow(ROTULO_VOZ_SISTEMA, self._voz_windows)
        form.addRow("Velocidade", self._velocidade)
        form.addRow("", self._botao_testar)
        form.addRow("", self._botao_pronuncia)
        form.addRow(
            _dica(
                f"A mesma voz faz a saudação e lê as respostas do Claude. A {voz.NOME_VOZ_SISTEMA} é a reserva: o app usa "
                "ela sozinho se o Kokoro não carregar e, ao trocar a voz do Kokoro, ela muda junto para uma do "
                "mesmo gênero. O dicionário de pronúncia diz como falar termos em inglês e siglas (“deploy” "
                "vira “diplói”); o app já vem com os mais comuns de TI e você completa ou corrige."
            )
        )
        return aba

    def _abrir_pronuncia(self) -> None:
        from . import acoes

        caminho = str(pronuncia.garantir_arquivo())
        if not acoes.abrir(caminho):  # .toml sem programa associado: abre no Bloco de Notas
            from .. import plataforma

            plataforma.abrir_editor_de_texto(caminho)

    def _sugerir_reserva(self) -> None:
        """Ao trocar a voz do Kokoro, deixa a reserva do Windows com o mesmo gênero (se existir no PC)."""
        nome = voz.RESERVA_WINDOWS.get(self._voz_kokoro.currentData() or "", "").lower()
        if not nome:
            return
        for i in range(self._voz_windows.count()):
            if nome in str(self._voz_windows.itemData(i)).lower():
                self._voz_windows.setCurrentIndex(i)
                return

    def _aba_reconhecimento(self) -> QWidget:
        r = self._cfg.reconhecimento
        aba = QWidget()
        form = QFormLayout(aba)
        self._modelo_rec = _combo(
            [(nome, f"{nome}  (~{megas} MB)") for nome, (_, megas) in modelos.WHISPER.items()], r.modelo
        )
        self._dispositivo_rec = _combo(
            [("auto", "Automático (placa de vídeo se der)"), ("cuda", "Só placa de vídeo"), ("cpu", "Só processador")],
            r.dispositivo,
        )
        self._pastas_cuda = QLineEdit(_juntar(r.pastas_cuda))
        self._pastas_cuda.setPlaceholderText("vazio = procurar sozinho")
        form.addRow("Modelo", self._modelo_rec)
        form.addRow("Onde rodar", self._dispositivo_rec)
        form.addRow("Pastas com CUDA", self._pastas_cuda)
        form.addRow(
            _dica(
                "O large-v3-turbo é o mais preciso que ainda é rápido. Sem placa de vídeo, o small é mais leve. "
                "O app reaproveita o CUDA que já existe no PC (VoiceStudio, CUDA Toolkit ou pacotes pip). "
                "Mudanças aqui valem depois de reiniciar o app; um modelo novo é baixado na primeira vez."
            )
        )
        return aba

    def _aba_desempenho(self) -> QWidget:
        e, r, i = self._cfg.espera, self._cfg.reconhecimento, self._cfg.interface
        aba = QWidget()
        form = QFormLayout(aba)
        self._comecar_em_espera = QCheckBox("Abrir em espera (gastando o mínimo até eu chamar)")
        self._comecar_em_espera.setChecked(e.comecar_em_espera)
        self._voltar_espera = _numero(0, 240, e.voltar_apos_min, 5, 0, " min")
        self._voltar_espera.setSpecialValueText("nunca")
        self._modelo_leve = _combo(
            [
                ("tiny", "tiny, no processador (recomendado)"),
                ("base", "base, no processador (um pouco mais preciso)"),
                ("", "nenhum: usar o modelo principal para tudo (sem modo em espera)"),
            ],
            r.modelo_ativacao,
        )
        self._prioridade = QCheckBox("Prioridade baixa (jogos e outros programas ganham na disputa)")
        self._prioridade.setChecked(i.prioridade_baixa)
        form.addRow("", self._comecar_em_espera)
        form.addRow("Voltar para a espera depois de", self._voltar_espera)
        form.addRow("Ouvir o nome com", self._modelo_leve)
        form.addRow("", self._prioridade)
        form.addRow(
            _dica(
                "Em espera ficam carregados só a detecção de voz e um modelo leve no processador, que procura o nome "
                "no que o microfone ouve: cerca de 0,2 GB de memória e nada na placa de vídeo. Quando você chama, o "
                "reconhecimento preciso (placa de vídeo), a voz e o Claude Code carregam em paralelo, uns 2 a 3 s a "
                "mais nessa vez. Sem ser chamado pelo tempo escolhido, ele volta para a espera (sobram ~0,17 GB na "
                "placa de vídeo até fechar o app); a conversa continua salva. Ouvir o nome e a prioridade valem "
                "depois de reiniciar o app."
            )
        )
        return aba

    def _aba_claude(self) -> QWidget:
        c = self._cfg.claude
        aba = QWidget()
        form = QFormLayout(aba)
        self._modo_permissao = _combo(_MODOS_PERMISSAO, c.modo_permissao)
        self._modelo_claude = _combo(_MODELOS, c.modelo)
        self._esforco = _combo(_ESFORCOS, c.esforco)
        self._esforco.setToolTip(
            "Quanto o Claude pensa antes de responder. Menos esforço responde mais rápido e gasta menos, "
            f"mas erra mais em pedidos difíceis. Também dá para pedir falando: \"{NOME_APP}, usa esforço médio\"."
        )
        self._nova_ao_abrir = QCheckBox("Abrir o app sempre numa conversa nova")
        self._nova_ao_abrir.setToolTip("As conversas anteriores continuam em Conversas salvas.")
        self._nova_ao_abrir.setChecked(c.conversa_nova_ao_abrir)
        self._retomar = QCheckBox("Ao entrar num projeto, continuar a conversa anterior dele")
        self._retomar.setChecked(c.retomar_conversa)
        self._narrar = QCheckBox("Contar em voz alta o que ele está fazendo em tarefas longas")
        self._narrar.setChecked(c.narrar_progresso)
        self._resumir = QCheckBox(f"Respostas resumidas (só no {NOME_APP})")
        self._resumir.setToolTip("Abrir o projeto no Claude Code ou no Claude Desktop continua do jeito de sempre.")
        self._resumir.setChecked(c.respostas_resumidas)
        self._tempo_aprovacao = _numero(10, 900, c.tempo_aprovacao_s, 10, 0, " s")
        self._extras = QPlainTextEdit(c.instrucoes_extras)
        self._extras.setPlaceholderText("Instruções extras para o Claude (opcional)")
        self._extras.setFixedHeight(90)
        form.addRow("Permissões", self._modo_permissao)
        form.addRow("Modelo", self._modelo_claude)
        form.addRow("Esforço", self._esforco)
        form.addRow("Tempo para responder a uma permissão", self._tempo_aprovacao)
        form.addRow("", self._nova_ao_abrir)
        form.addRow("", self._retomar)
        form.addRow("", self._resumir)
        form.addRow("", self._narrar)
        form.addRow("Instruções extras", self._extras)
        form.addRow(
            _dica(
                "O Claude Code usa o seu login (o mesmo do terminal e do Claude Desktop). Mudanças aqui reabrem o "
                f"Claude Code e valem a partir da próxima resposta. As instruções do {NOME_APP} (respostas resumidas, "
                "como chamar você e as extras) vão só nas conversas pelo app: nada é gravado no projeto."
            )
        )
        return aba

    def _aba_linhas(self) -> QWidget:
        """Várias conversas ao mesmo tempo: uma "linha" de trabalho por projeto."""
        n = self._cfg.linhas
        aba = QWidget()
        form = QFormLayout(aba)
        form.addRow(
            _dica(
                f"O {NOME_APP} pode conversar sobre vários projetos ao mesmo tempo: cada projeto tem a sua própria "
                "conversa com o Claude (uma \"linha\"), que trabalha sozinha enquanto você fala de outra coisa."
            )
        )
        self._max_linhas = _numero(1, 8, n.max_paralelas, 1, 0, " linhas")
        self._max_linhas.setToolTip(
            "Quantos projetos podem ter o Claude Code aberto ao mesmo tempo (cada um é um processo e usa memória). "
            "Com 1, ao abrir outro projeto o anterior descansa, como antes."
        )
        self._memoria_minima = _numero(0, 8, n.memoria_minima_gib, 0.5, 1, " GiB")
        self._memoria_minima.setToolTip(
            "Se a memória livre do computador ficar abaixo disso, o app não abre outra linha: fecha a mais parada."
        )
        self._descansar_linha = _numero(0, 240, n.descansar_inativa_min, 5, 0, " min")
        self._descansar_linha.setToolTip(
            "Um projeto parado há tanto tempo fecha o processo do Claude Code dele (a conversa continua e volta "
            "quando você falar dele). 0 = nunca."
        )
        self._fundo_ao_terminar = _combo(
            [
                ("falar", "Falar na hora, dizendo de qual projeto é"),
                ("avisar", "Só avisar (\"o Kreux respondeu\") e eu pergunto depois"),
                ("silencio", "Silêncio: só um som e a marca de resposta nova"),
            ],
            n.fundo_ao_terminar,
        )
        self._falar_nome_projeto = QCheckBox("Dizer o nome do projeto antes da resposta de um projeto em segundo plano")
        self._falar_nome_projeto.setChecked(n.falar_nome_do_projeto)
        self._fila_aprovacao = _numero(0, 120, n.aprovacao_fila_max_min, 1, 0, " min")
        self._fila_aprovacao.setToolTip(
            "Quando vários projetos pedem permissão ao mesmo tempo, as perguntas esperam a vez. Uma que fique esperando "
            "tanto tempo na fila sem resposta é recusada. 0 = espera sem limite."
        )
        self._resumir_a_partir = _numero(0, 10, n.resumir_a_partir_de, 1, 0, " respostas")
        self._resumir_a_partir.setToolTip(
            "Com tantas respostas de projetos em segundo plano esperando para falar, em vez de ler uma por uma "
            "o app diz quais terminaram e pergunta se você quer ouvir. 0 = ler todas."
        )
        form.addRow("Projetos ao mesmo tempo", self._max_linhas)
        form.addRow("Memória livre mínima", self._memoria_minima)
        form.addRow("Descansar um projeto parado após", self._descansar_linha)
        form.addRow("Quando um projeto em segundo plano termina", self._fundo_ao_terminar)
        form.addRow("", self._falar_nome_projeto)
        form.addRow("Resumir quando acumular", self._resumir_a_partir)
        form.addRow("Permissão esperando na fila", self._fila_aprovacao)

        # Contexto: a conversa de cada projeto é renovada antes de encher (e custar caro)
        self._renovar_pct = _numero(0, 95, n.renovar_acima_pct, 5, 0, " %")
        self._renovar_pct.setToolTip(
            "Quando a conversa de um projeto usa tanto do contexto, o app pede um resumo, fecha a sessão e abre outra "
            "só com o resumo. Conversa cheia custa mais a cada resposta. 0 = nunca renovar por tamanho."
        )
        self._renovar_inativa = _numero(0, 600, n.renovar_inativa_min, 5, 0, " min")
        self._renovar_inativa.setToolTip(
            "Um projeto parado tanto tempo e com a conversa grande não retoma a conversa antiga (o cache já expirou e "
            "retomar custaria o preço cheio): começa uma nova, com o resumo. 0 = sempre retomar."
        )
        self._renovar_min_tokens = _numero(0, 500000, n.renovar_min_tokens, 5000, 0, " tokens")
        self._renovar_min_tokens.setToolTip("Conversas menores que isso nunca são renovadas: retomar sai barato.")
        self._modelo_geral = _combo(
            [("", "O mesmo do app")] + [(valor, texto) for valor, texto in _MODELOS if valor], n.modelo_linha_geral
        )
        self._modelo_geral.setToolTip("O modelo da conversa geral (Área livre), onde ficam as perguntas soltas.")
        self._subagentes = QCheckBox("Pedir ao Claude que use subagentes para ler muita coisa (mantém a conversa curta)")
        self._subagentes.setChecked(n.subagentes_para_leitura)
        form.addRow(_dica("Contexto das conversas"))
        form.addRow("Renovar ao usar", self._renovar_pct)
        form.addRow("Renovar se ficar parado", self._renovar_inativa)
        form.addRow("Só renovar acima de", self._renovar_min_tokens)
        form.addRow("Modelo da conversa geral", self._modelo_geral)
        form.addRow("", self._subagentes)

        self._linha_musica = QCheckBox("Pedidos para tocar música vão para uma conversa própria (não esperam o projeto)")
        self._linha_musica.setChecked(n.linha_de_musica)
        self._linha_musica.setToolTip(
            "\"Toque a música X\" ou \"coloca uma música no Spotify\" não esperam o projeto em que você está trabalhando "
            "e não gastam o contexto dele. Pausar, pular e volume continuam resolvidos pelo app, na hora."
        )
        self._modelo_musica = _combo(
            [("", "O mesmo do app")] + [(valor, texto) for valor, texto in _MODELOS if valor], n.modelo_musica
        )
        self._modelo_musica.setToolTip("O modelo da conversa de música: um mais leve responde mais rápido e gasta menos.")
        form.addRow("", self._linha_musica)
        form.addRow("Modelo da conversa de música", self._modelo_musica)

        # Para onde vai cada pedido
        self._rotear_assunto = QCheckBox("Adivinhar o projeto pelo assunto, quando eu não disser o nome")
        self._rotear_assunto.setChecked(n.rotear_por_assunto)
        self._perguntar_duvida = QCheckBox("Perguntar (\"é o Kreux?\") quando não tiver certeza do projeto")
        self._perguntar_duvida.setChecked(n.perguntar_quando_duvida)
        self._sem_pista = _combo(
            [("foco", "Vai para o projeto em que eu estava falando"), ("geral", "Vai para a conversa geral (Área livre)")],
            n.sem_pista,
        )
        self._similaridade_nome = _numero(0.5, 0.95, n.similaridade_nome_minima, 0.02, 2)
        self._similaridade_nome.setToolTip(
            "Quanto o nome que eu falei precisa soar parecido com o do projeto. Menor aceita mais variações "
            "(\"Creus\" para Kreux), mas erra mais."
        )
        self._aprender_grafias = QCheckBox("Aprender sozinho como eu falo o nome de um projeto (quando eu confirmo)")
        self._aprender_grafias.setChecked(n.aprender_grafias)
        form.addRow(_dica("Para onde vai o que eu falo"))
        form.addRow("", self._rotear_assunto)
        form.addRow("", self._perguntar_duvida)
        form.addRow("Pedido sem pista de projeto", self._sem_pista)
        form.addRow("Semelhança mínima do nome", self._similaridade_nome)
        form.addRow("", self._aprender_grafias)
        form.addRow(self._tabela_de_nomes())
        return aba

    def _aba_memoria_externa(self) -> QWidget:
        """Opcional: o agente de cada projeto chama uma skill sua para guardar o contexto (ex.: o segundo cérebro)."""
        m = self._cfg.memoria_externa
        aba = QWidget()
        form = QFormLayout(aba)
        form.addRow(
            _dica(
                "Guarda o contexto das conversas numa memória fora do app, usando uma skill que você já tem "
                "(por exemplo, a do segundo cérebro). Quem registra é o próprio Claude de cada projeto, chamando a "
                "skill; o app só diz de qual projeto é e por quê. Onde guardar é decisão da skill. Cada registro "
                "gasta uma resposta curta do Claude."
            )
        )
        self._mem_ligada = QCheckBox("Ligar a memória externa")
        self._mem_ligada.setChecked(m.ligada)
        self._mem_skill = QLineEdit(m.skill)
        self._mem_skill.setPlaceholderText("nome da skill, como aparece no Claude Code (ex.: segundo-cerebro)")
        verificar = QPushButton("Verificar")
        verificar.clicked.connect(self._verificar_skill)
        self._mem_verificacao = _dica("")
        linha_skill = QHBoxLayout()
        linha_skill.addWidget(self._mem_skill, 1)
        linha_skill.addWidget(verificar)
        self._mem_renovar = QCheckBox("Quando a conversa de um projeto for renovada (ficou grande ou parada)")
        self._mem_renovar.setChecked("renovar" in m.quando)
        self._mem_fechar = QCheckBox("Ao fechar o app")
        self._mem_fechar.setChecked("fechar_app" in m.quando)
        self._mem_parada = QCheckBox("Quando um projeto ficar parado (antes de fechar o Claude Code dele)")
        self._mem_parada.setChecked("linha_inativa" in m.quando)
        self._mem_pasta = QLineEdit(m.pasta_extra)
        self._mem_pasta.setPlaceholderText("a pasta onde a skill guarda as notas (por exemplo, o cofre do Obsidian)")
        self._mem_pasta.setToolTip(
            "O Claude pode ler e escrever nesta pasta, só durante o registro, sem perguntar. Comandos de terminal "
            "(como git) continuam pedindo a sua permissão."
        )
        escolher = QPushButton("Escolher…")
        escolher.clicked.connect(self._escolher_pasta_memoria)
        linha_pasta = QHBoxLayout()
        linha_pasta.addWidget(self._mem_pasta, 1)
        linha_pasta.addWidget(escolher)
        self._mem_instrucao = QPlainTextEdit(m.instrucao)
        self._mem_instrucao.setPlaceholderText("vazio = o texto padrão (pede à skill para registrar e responder em uma linha)")
        self._mem_instrucao.setFixedHeight(80)
        self._mem_instrucao.setToolTip("Dá para usar {skill}, {projeto}, {caminho} e {motivo} no texto.")
        self._mem_espera = _numero(20, 900, m.espera_max_s, 10, 0, " s")
        self._mem_espera.setToolTip("O registro nunca passa disso: depois o app segue (e fecha) sem esperar.")
        form.addRow("", self._mem_ligada)
        form.addRow("Skill", linha_skill)
        form.addRow("", self._mem_verificacao)
        form.addRow("Quando registrar", self._mem_renovar)
        form.addRow("", self._mem_fechar)
        form.addRow("", self._mem_parada)
        form.addRow("Pasta das notas", linha_pasta)
        form.addRow("Tempo máximo por registro", self._mem_espera)
        form.addRow("Instrução (avançado)", self._mem_instrucao)
        return aba

    def _aba_diagnostico(self) -> QWidget:
        """Modo diagnóstico: grava tempos e acontecimentos para achar gargalos e ver o que ficou bom."""
        d = self._cfg.diagnostico
        aba = QWidget()
        coluna = QVBoxLayout(aba)
        coluna.addWidget(
            _dica(
                "Ligado, o app grava (em dados\\diagnostico) quanto demora cada etapa: reconhecimento de voz, escolha "
                "do projeto, abrir cada conversa, o Claude responder, a voz falar, permissões, memória e travadas do "
                "app. Use por um período e depois gere o relatório: ele mostra o que foi bem e o que precisa melhorar. "
                "Nada sai do computador."
            )
        )
        self._diag_ligado = QCheckBox("Ligar o modo diagnóstico")
        self._diag_ligado.setChecked(d.ligado)
        self._diag_textos = QCheckBox("Gravar também o começo do que foi falado e pedido (por padrão só entram os tempos)")
        self._diag_textos.setChecked(d.gravar_textos)
        coluna.addWidget(self._diag_ligado)
        coluna.addWidget(self._diag_textos)
        form = QFormLayout()
        self._diag_intervalo = _numero(2, 120, d.intervalo_amostra_s, 1, 0, " s")
        self._diag_intervalo.setToolTip("De quanto em quanto tempo o app mede memória, processos e travadas.")
        form.addRow("Medir os recursos a cada", self._diag_intervalo)
        coluna.addLayout(form)
        coluna.addWidget(
            _dica(
                "Durante o teste: diga \"marca isso\" (ou \"anota um problema: ...\"), use Ctrl+Shift+M ou o menu da "
                "bolinha para marcar um momento ruim ou bom. O relatório mostra o que aconteceu em volta de cada marca."
            )
        )
        botoes = QHBoxLayout()
        relatorio = QPushButton("Gerar relatório do último período")
        relatorio_tudo = QPushButton("Relatório de tudo")
        pasta = QPushButton("Abrir a pasta dos registros")
        apagar = QPushButton("Apagar os registros")
        relatorio.clicked.connect(lambda: self._gerar_relatorio(False))
        relatorio_tudo.clicked.connect(lambda: self._gerar_relatorio(True))
        pasta.clicked.connect(self._abrir_pasta_diagnostico)
        apagar.clicked.connect(self._apagar_registros)
        for botao in (relatorio, relatorio_tudo, pasta, apagar):
            botoes.addWidget(botao)
        botoes.addStretch(1)
        coluna.addLayout(botoes)
        self._diag_situacao = _dica("")
        coluna.addWidget(self._diag_situacao)
        coluna.addStretch(1)
        return aba

    def _gerar_relatorio(self, tudo: bool) -> None:
        from .. import diagnostico

        texto, destino = diagnostico.gerar_relatorio(tudo)
        if destino is None:
            self._diag_situacao.setText("Ainda não há registros. Ligue o modo diagnóstico, salve e use o app por um tempo.")
            return
        self._diag_situacao.setText(f"Relatório salvo em {destino}")
        acoes.abrir(str(destino))

    def _abrir_pasta_diagnostico(self) -> None:
        from .. import diagnostico

        pasta = diagnostico.pasta_registros()
        pasta.mkdir(parents=True, exist_ok=True)
        acoes.abrir(str(pasta))

    def _apagar_registros(self) -> None:
        from .. import diagnostico

        arquivos = diagnostico.arquivos_de_registro()
        if not arquivos:
            self._diag_situacao.setText("Não há registros para apagar.")
            return
        resposta = QMessageBox.question(
            self, "Apagar registros", f"Apagar {len(arquivos)} arquivo(s) de diagnóstico? Isso não dá para desfazer."
        )
        if resposta != QMessageBox.StandardButton.Yes:
            return
        atual = diagnostico.arquivo_atual()
        for arquivo in [*arquivos, *diagnostico.pasta_registros().glob("relatorio-*.md")]:
            if atual is not None and arquivo == atual:
                continue  # o que está sendo gravado agora fica
            try:
                arquivo.unlink()
            except OSError:
                pass
        self._diag_situacao.setText("Registros apagados.")

    def _verificar_skill(self) -> None:
        """Confere se o nome é de uma skill que o Claude Code enxerga neste PC (não bloqueia se não achar)."""
        nome = self._mem_skill.text().strip()
        if not nome:
            self._mem_verificacao.setText("Escreva o nome da skill.")
            return
        achadas = achar_skills([p.caminho for p in cfgmod.projetos_disponiveis(self._cfg)])
        if nome in achadas:
            self._mem_verificacao.setText(f"Achei a skill \"{nome}\": {achadas[nome]}")
        else:
            semelhantes = [n for n in achadas if nome.lower() in n.lower() or n.lower() in nome.lower()][:5]
            dica = " Parecidas: " + ", ".join(semelhantes) + "." if semelhantes else ""
            self._mem_verificacao.setText(
                f"Não achei \"{nome}\" nas pastas de skills deste PC.{dica} Pode ser uma skill de plugin com outro "
                "caminho: se for, é só deixar assim."
            )

    def _escolher_pasta_memoria(self) -> None:
        pasta = QFileDialog.getExistingDirectory(self, "Pasta onde a skill guarda as notas")
        if pasta:
            self._mem_pasta.setText(pasta.replace("/", "\\") if NOME_SISTEMA == "Windows" else pasta)

    def _tabela_de_nomes(self) -> QWidget:
        """Como cada projeto é falado: grafias extras (editável) e as que o app aprendeu (só leitura, dá para apagar)."""
        quadro = QWidget()
        coluna = QVBoxLayout(quadro)
        coluna.setContentsMargins(0, 8, 0, 0)
        coluna.addWidget(
            _dica(
                "Como eu falo o nome de cada projeto. Em \"Outras grafias\", escreva do jeito que o reconhecimento "
                "costuma entender, separado por vírgula. As aprendidas vêm das vezes em que você confirmou."
            )
        )
        projetos = [p for p in cfgmod.projetos_disponiveis(self._cfg)]
        self._projetos_tabela = projetos
        self._tabela = QTableWidget(len(projetos), 3)
        self._tabela.setHorizontalHeaderLabels(["Projeto", "Outras grafias", "Aprendidas"])
        self._tabela.verticalHeader().setVisible(False)
        self._tabela.horizontalHeader().setStretchLastSection(True)
        self._tabela.setMinimumHeight(150)
        for i, projeto in enumerate(projetos):
            nome = QTableWidgetItem(projeto.nome)
            nome.setFlags(Qt.ItemFlag.ItemIsEnabled)
            nome.setToolTip(projeto.caminho)
            self._tabela.setItem(i, 0, nome)
            self._tabela.setItem(i, 1, QTableWidgetItem(_juntar(projeto.apelidos)))
            aprendidas = QTableWidgetItem(self._texto_aprendidas(projeto.caminho))
            aprendidas.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self._tabela.setItem(i, 2, aprendidas)
        self._tabela.resizeColumnToContents(0)
        coluna.addWidget(self._tabela)
        esquecer = QPushButton("Esquecer as grafias aprendidas do projeto selecionado")
        esquecer.clicked.connect(self._esquecer_do_selecionado)
        coluna.addWidget(esquecer)
        return quadro

    def _texto_aprendidas(self, caminho: str) -> str:
        chave = cfgmod._chave(caminho)
        for original, lista in self._aprendidas.items():
            if cfgmod._chave(original) == chave:
                return _juntar(lista)
        return ""

    def _esquecer_do_selecionado(self) -> None:
        linha = self._tabela.currentRow()
        if linha < 0:
            return
        projeto = self._projetos_tabela[linha]
        chave = cfgmod._chave(projeto.caminho)
        for original in list(self._aprendidas):
            if cfgmod._chave(original) == chave:
                for grafia in self._aprendidas.pop(original):
                    self.grafias_a_esquecer.append((original, grafia))
        self._tabela.item(linha, 2).setText("")

    def _aba_projetos(self) -> QWidget:
        p = self._cfg.projetos
        aba = QWidget()
        coluna = QVBoxLayout(aba)
        coluna.addWidget(_dica("Cada subpasta destas pastas vira um projeto que dá para escolher por voz ou na lista."))
        self._raizes = QListWidget()
        self._raizes_guardadas = list(p.pastas_raiz)  # inclui as do outro sistema: voltam intactas ao salvar
        self._raizes.addItems(cfgmod.do_sistema(p.pastas_raiz))
        coluna.addWidget(self._raizes)
        botoes = QHBoxLayout()
        adicionar = QPushButton("Adicionar pasta…")
        remover = QPushButton("Remover")
        adicionar.clicked.connect(self._adicionar_raiz)
        remover.clicked.connect(lambda: [self._raizes.takeItem(self._raizes.row(i)) for i in self._raizes.selectedItems()])
        botoes.addWidget(adicionar)
        botoes.addWidget(remover)
        botoes.addStretch(1)
        coluna.addLayout(botoes)
        form = QFormLayout()
        self._ignorar = QLineEdit(_juntar(p.ignorar))
        self._ignorar.setPlaceholderText("nomes de subpastas para esconder, separados por vírgula")
        form.addRow("Esconder", self._ignorar)
        self._sem_projeto = QCheckBox("Abrir sempre sem projeto (só entra num projeto quando você pedir)")
        self._sem_projeto.setChecked(p.comecar_sem_projeto)
        self._sem_projeto.setToolTip("Desligado, o app abre no último projeto usado.")
        form.addRow("", self._sem_projeto)
        self._projeto_inicial = QLineEdit(p.projeto_inicial)
        self._projeto_inicial.setPlaceholderText("nome ou caminho; vazio = como acima")
        self._projeto_inicial.setToolTip("O app sempre abre neste projeto, numa conversa nova.")
        form.addRow("Abrir sempre em", self._projeto_inicial)
        coluna.addLayout(form)
        return aba

    def _aba_spotify(self) -> QWidget:
        aba = QWidget()
        form = QFormLayout(aba)
        self._spotify_id = QLineEdit(spotify.ler_client_id())
        self._spotify_id.setPlaceholderText("Client ID do seu app no Spotify for Developers")
        self._spotify_estado = QLabel("Verificando…")
        painel = QPushButton("Abrir painel do Spotify")
        painel.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(spotify.PAINEL_URL)))
        uri = QPushButton("Copiar Redirect URI")
        uri.clicked.connect(lambda: acoes.copiar(spotify.REDIRECT_URI))
        self._botao_spotify_conectar = QPushButton("Conectar")
        self._botao_spotify_conectar.setObjectName("primario")
        self._botao_spotify_conectar.clicked.connect(self._conectar_spotify)
        desconectar = QPushButton("Desconectar")
        desconectar.clicked.connect(lambda: self._rodar_spotify(spotify.desconectar, depois=spotify.status))
        acoes_linha = QHBoxLayout()
        for botao in (self._botao_spotify_conectar, desconectar):
            acoes_linha.addWidget(botao)
        acoes_linha.addStretch()
        passos = QHBoxLayout()
        for botao in (painel, uri):
            passos.addWidget(botao)
        passos.addStretch()
        form.addRow("Estado", self._spotify_estado)
        form.addRow("Client ID", self._spotify_id)
        form.addRow("", acoes_linha)
        form.addRow("Primeira vez", passos)
        form.addRow(
            _dica(
                f"Com o Spotify conectado, você pede por voz: \"{NOME_APP}, toca fulano\", \"pausa\", \"próxima\", "
                "\"põe na fila…\". Precisa de conta Premium e do Spotify aberto no PC. Primeira vez: no painel, "
                f"crie um app com Redirect URI {spotify.REDIRECT_URI} e a Web API marcada; cole aqui o Client ID e "
                "clique em Conectar (o navegador abre para você aceitar). O Client ID é público; nenhuma senha é "
                "guardada, só o token do Spotify em ~/.hercules-spotify (fora do projeto)."
            )
        )
        return aba

    def _rodar_spotify(self, tarefa, depois=None) -> None:
        """Roda ``tarefa`` fora da tela e mostra o estado; ``depois`` (se houver) é quem diz o estado final."""

        def trabalho() -> None:
            try:
                resultado = tarefa()
                if depois is not None:
                    resultado = depois()
                self._spotify_atualizado.emit(resultado if isinstance(resultado, str) else "", "")
            except Exception as falha:
                log.exception("Falha na integração com o Spotify")
                self._spotify_atualizado.emit("", str(falha))

        threading.Thread(target=trabalho, daemon=True).start()

    def _conectar_spotify(self) -> None:
        client_id = self._spotify_id.text().strip()
        if not client_id:
            QMessageBox.information(self, "Spotify", "Cole primeiro o Client ID do seu app (o botão abre o painel).")
            return
        from ..ponte_claude import resolver_cli

        spotify.gravar_client_id(client_id)
        self._botao_spotify_conectar.setEnabled(False)
        self._spotify_estado.setText("Conectando… aceite no navegador que abriu.")
        cli = resolver_cli(self._cfg.claude.cli)[0]
        self._rodar_spotify(lambda: spotify.conectar(cli), depois=spotify.status)

    def _mostrar_spotify(self, estado: str, erro: str) -> None:
        self._botao_spotify_conectar.setEnabled(True)
        if erro:
            self._spotify_estado.setText(f"Erro: {erro}")
            return
        self._spotify_estado.setText(
            {
                "conectado": "Conectado",
                "desconectado": "Não conectado",
                "sem-client-id": "Falta o Client ID",
                "sem-node": "Node.js não encontrado (instale em nodejs.org)",
            }.get(estado, estado or "—")
        )

    def _aba_janela(self) -> QWidget:
        i = self._cfg.interface
        aba = QWidget()
        form = QFormLayout(aba)
        self._tema = _combo([("sistema", "Igual ao sistema"), ("claro", "Claro"), ("escuro", "Escuro")], i.tema)
        form.addRow("Tema", self._tema)
        self._minimizado = QCheckBox("Abrir escondido na bandeja (perto do relógio)")
        self._minimizado.setChecked(i.iniciar_minimizado)
        self._bandeja = QCheckBox("Fechar a janela deixa o assistente ouvindo na bandeja")
        self._bandeja.setChecked(i.fechar_para_bandeja)
        self._no_topo = QCheckBox("Janela sempre por cima das outras")
        self._no_topo.setChecked(i.sempre_no_topo)
        self._compacta = QCheckBox("Com a janela fechada, mostrar o assistente como uma bolinha flutuante")
        self._compacta.setChecked(i.janela_compacta)
        self._iniciar_compacto = QCheckBox("Abrir só a bolinha (a janela completa abre com um clique nela)")
        self._iniciar_compacto.setChecked(i.iniciar_compacto)
        self._bolinha_no_topo = QCheckBox("Bolinha sempre em primeiro plano (por cima de todas as janelas)")
        self._bolinha_no_topo.setChecked(i.bolinha_no_topo)
        self._bolinha_no_topo.setToolTip("Desligado, a bolinha vira uma janela comum, que pode ficar atrás das outras.")
        self._com_windows = QCheckBox(f"Iniciar junto com o {NOME_SISTEMA} (abre escondido na bandeja, já ouvindo)")
        self._com_windows_antes = inicializacao.ativo()
        self._com_windows.setChecked(self._com_windows_antes)
        for caixa in (
            self._com_windows,
            self._compacta,
            self._iniciar_compacto,
            self._bolinha_no_topo,
            self._minimizado,
            self._bandeja,
            self._no_topo,
        ):
            form.addRow("", caixa)
        return aba

    def accept(self) -> None:
        if self._com_windows.isChecked() != self._com_windows_antes:
            try:
                inicializacao.definir(self._com_windows.isChecked())
            except OSError as erro:
                QMessageBox.warning(self, f"Iniciar com o {NOME_SISTEMA}", f"Não consegui mudar essa opção: {erro}")
        super().accept()

    # ------------------------------------------------------------------ ações
    def _adicionar_raiz(self) -> None:
        pasta = QFileDialog.getExistingDirectory(self, "Escolha uma pasta de projetos")
        if pasta:
            self._raizes.addItem(os.path.normpath(pasta))  # as barras do próprio sistema (no Linux não vira "\")

    def _ler_voz(self) -> cfgmod.Voz:
        return cfgmod.Voz(
            motor=self._motor.currentData(),
            voz=self._voz_kokoro.currentData(),
            velocidade=float(self._velocidade.value()),
            voz_sapi=self._voz_windows.currentData() or "",
        )

    def _testar_voz(self) -> None:
        cfg_voz = self._ler_voz()
        self._botao_testar.setEnabled(False)
        self._botao_testar.setText("Gerando…")

        def trabalho() -> None:
            erro = ""
            try:
                import sounddevice as sd

                motor = voz.criar(cfg_voz)
                audio = motor.sintetizar("Olá! É assim que eu vou falar com você.")
                sd.play(audio, motor.taxa)
                sd.wait()
            except Exception as falha:
                log.exception("Falha ao testar a voz")
                erro = str(falha)
            self._voz_testada.emit(erro)

        threading.Thread(target=trabalho, daemon=True).start()

    def _fim_teste_voz(self, erro: str) -> None:
        self._botao_testar.setEnabled(True)
        self._botao_testar.setText("Testar voz" if not erro else "Falhou; testar de novo")

    def resultado(self) -> cfgmod.Config:
        c = self._cfg
        c.ativacao.modo = self._modo.currentData()
        c.ativacao.nome = self._nome.text().strip() or NOME_ATIVACAO_PADRAO
        c.ativacao.apelidos = _separar(self._apelidos.text())
        c.ativacao.janela_conversa_s = float(self._janela.value())
        c.ativacao.similaridade_minima = float(self._similaridade.value())
        c.ativacao.responder_ao_chamado = self._responder.isChecked()
        c.ativacao.nome_so_para_acordar = self._so_acordar.isChecked()
        c.ativacao.palavra_parar = self._palavra_parar.text().strip() or "jabuticabal"
        c.ativacao.palavra_enviar = self._palavra_enviar.text().strip() or "câmbio"
        c.ativacao.espera_envio_s = float(self._espera_envio.value())
        c.ativacao.juntar_pedido_s = float(self._juntar.value())
        c.saudacao = self._ler_saudacao()
        c.audio.microfone = self._microfone.currentData() or ""
        c.audio.saida = self._saida.currentData() or ""
        c.audio.limiar_vad = float(self._limiar.value())
        c.audio.silencio_fim_ms = int(self._silencio.value())
        c.audio.volume = float(self._volume.value())
        c.audio.sons = self._sons.isChecked()
        c.voz = self._ler_voz()
        c.reconhecimento.modelo = self._modelo_rec.currentData()
        c.reconhecimento.dispositivo = self._dispositivo_rec.currentData()
        c.reconhecimento.pastas_cuda = _separar(self._pastas_cuda.text())
        c.reconhecimento.modelo_ativacao = self._modelo_leve.currentData() or ""
        c.espera.comecar_em_espera = self._comecar_em_espera.isChecked()
        c.espera.voltar_apos_min = float(self._voltar_espera.value())
        c.claude.modo_permissao = self._modo_permissao.currentData()
        c.claude.modelo = self._modelo_claude.currentData() or ""
        c.claude.esforco = self._esforco.currentData()
        c.claude.conversa_nova_ao_abrir = self._nova_ao_abrir.isChecked()
        c.claude.retomar_conversa = self._retomar.isChecked()
        c.claude.narrar_progresso = self._narrar.isChecked()
        c.claude.respostas_resumidas = self._resumir.isChecked()
        c.claude.tempo_aprovacao_s = float(self._tempo_aprovacao.value())
        c.claude.instrucoes_extras = self._extras.toPlainText().strip()
        c.projetos.pastas_raiz = cfgmod.mesclar_do_sistema(
            self._raizes_guardadas, [self._raizes.item(i).text() for i in range(self._raizes.count())]
        )
        c.projetos.ignorar = _separar(self._ignorar.text())
        c.projetos.comecar_sem_projeto = self._sem_projeto.isChecked()
        c.projetos.projeto_inicial = self._projeto_inicial.text().strip()
        c.diagnostico.ligado = self._diag_ligado.isChecked()
        c.diagnostico.gravar_textos = self._diag_textos.isChecked()
        c.diagnostico.intervalo_amostra_s = float(self._diag_intervalo.value())
        c.memoria_externa.ligada = self._mem_ligada.isChecked()
        c.memoria_externa.skill = self._mem_skill.text().strip()
        c.memoria_externa.quando = [
            nome
            for nome, caixa in (("renovar", self._mem_renovar), ("fechar_app", self._mem_fechar), ("linha_inativa", self._mem_parada))
            if caixa.isChecked()
        ]
        c.memoria_externa.pasta_extra = self._mem_pasta.text().strip()
        c.memoria_externa.instrucao = self._mem_instrucao.toPlainText().strip()
        c.memoria_externa.espera_max_s = float(self._mem_espera.value())
        c.linhas.max_paralelas = int(self._max_linhas.value())
        c.linhas.memoria_minima_gib = float(self._memoria_minima.value())
        c.linhas.descansar_inativa_min = float(self._descansar_linha.value())
        c.linhas.fundo_ao_terminar = self._fundo_ao_terminar.currentData()
        c.linhas.falar_nome_do_projeto = self._falar_nome_projeto.isChecked()
        c.linhas.resumir_a_partir_de = int(self._resumir_a_partir.value())
        c.linhas.aprovacao_fila_max_min = float(self._fila_aprovacao.value())
        c.linhas.renovar_acima_pct = float(self._renovar_pct.value())
        c.linhas.renovar_inativa_min = float(self._renovar_inativa.value())
        c.linhas.renovar_min_tokens = int(self._renovar_min_tokens.value())
        c.linhas.modelo_linha_geral = self._modelo_geral.currentData() or ""
        c.linhas.subagentes_para_leitura = self._subagentes.isChecked()
        c.linhas.linha_de_musica = self._linha_musica.isChecked()
        c.linhas.modelo_musica = self._modelo_musica.currentData() or ""
        c.linhas.rotear_por_assunto = self._rotear_assunto.isChecked()
        c.linhas.perguntar_quando_duvida = self._perguntar_duvida.isChecked()
        c.linhas.sem_pista = self._sem_pista.currentData()
        c.linhas.similaridade_nome_minima = float(self._similaridade_nome.value())
        c.linhas.aprender_grafias = self._aprender_grafias.isChecked()
        for i, projeto in enumerate(self._projetos_tabela):
            apelidos = _separar(self._tabela.item(i, 1).text())
            existente = next(
                (
                    p for p in c.projetos.lista
                    if cfgmod.caminho_e_deste_sistema(p.caminho)
                    and cfgmod._chave(cfgmod.expandir_caminho(p.caminho)) == cfgmod._chave(projeto.caminho)
                ),
                None,
            )
            if existente is not None:
                existente.apelidos = apelidos
            elif apelidos:
                c.projetos.lista.append(cfgmod.Projeto(projeto.nome, projeto.caminho, apelidos))
        c.interface.tema = self._tema.currentData()
        c.interface.iniciar_minimizado = self._minimizado.isChecked()
        c.interface.fechar_para_bandeja = self._bandeja.isChecked()
        c.interface.sempre_no_topo = self._no_topo.isChecked()
        c.interface.janela_compacta = self._compacta.isChecked()
        c.interface.iniciar_compacto = self._iniciar_compacto.isChecked()
        c.interface.bolinha_no_topo = self._bolinha_no_topo.isChecked()
        c.interface.prioridade_baixa = self._prioridade.isChecked()
        return c
