"""Pedidos de música não esperam o projeto ocupado; e o app conhece os projetos que você já usou."""

import asyncio
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from assistente_local import config, diagnostico  # noqa: E402
from assistente_local import eventos as ev  # noqa: E402
from assistente_local.midia import eh_pedido_de_musica  # noqa: E402


@pytest.fixture(autouse=True)
def _sem_diagnostico():
    diagnostico.desligar()
    yield
    diagnostico.desligar()


def _rodar(cenario):
    asyncio.run(cenario())


@pytest.mark.parametrize(
    "frase",
    [
        "coloca uma música no Spotify",
        "Hércules coloca uma música no Spotify.",
        "Toque a música CLT.",
        "Toque novinha igual mosquito.",
        "toca Legião Urbana",
        "toca uma do Djavan",
        "põe uma playlist de rock",
        "bota um som no youtube music",
        "quero ouvir Djavan",
        "coloca Djavan no Spotify",
        "escuta a banda Queen",
    ],
)
def test_frases_que_pedem_musica(frase):
    assert eh_pedido_de_musica(frase.replace("Hércules ", ""))


@pytest.mark.parametrize(
    "frase",
    [
        "coloca o botão na tela",
        "toca esse arquivo",
        "arruma o login",
        "coloque o teste na pasta",
        "qual a música do filme?",
        "abre o arquivo de config",
        "explica o código da função toca",
        "coloca um erro no log",
        "conecte o Spotify",
        "",
        "toca " + "palavra " * 20,  # frase enorme: não é um pedido de música
    ],
)
def test_frases_que_nao_pedem_musica(frase):
    assert not eh_pedido_de_musica(frase)


async def _foco_ocupado(controlador, fabrica):
    """O projeto em foco começa um trabalho longo."""
    await preparar(controlador)
    await controlador._preparar_projeto(projeto(controlador, "kreux"), anunciar=False)
    kreux = controlador._foco
    fabrica.pontes["kreux"].roteiros.append(Roteiro(atraso=2.0, acao="Edit", fala="Terminei o kreux."))
    controlador._mandar_para_o_claude("faz o ajuste grande", linha=kreux)
    await esperar(lambda: kreux.pensando and fabrica.pontes["kreux"].ocupado)
    return kreux


def test_musica_por_voz_nao_espera_o_projeto_ocupado(tmp_path, monkeypatch):
    controlador, eventos, fabrica, falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        kreux = await _foco_ocupado(controlador, fabrica)
        controlador._rascunho = ["coloca uma música no Spotify"]
        controlador._enviar_rascunho()
        await esperar(lambda: fabrica.pontes.get("Música") and fabrica.pontes["Música"].recebidos, limite=1.5)
        assert fabrica.pontes["Música"].recebidos == ["coloca uma música no Spotify"]
        assert kreux.pensando and not kreux.pendentes  # o projeto segue trabalhando e nada entrou na fila dele
        assert controlador._foco is kreux  # o foco não mudou
        assert any(isinstance(e, ev.Aviso) and "música" in e.mensagem.lower() for e in eventos)
        await esperar(lambda: any("Pronto." in f for f in falas), limite=3.0)  # a resposta da música é falada
        assert [f for f in falas if "Pronto." in f] == ["Pronto."]  # sem "No Música:" na frente
        assert kreux.pensando  # e o kreux ainda trabalha

    _rodar(cenario)


def test_musica_digitada_na_janela_tambem_vai_para_a_conversa_propria(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        kreux = await _foco_ocupado(controlador, fabrica)
        await controlador._comando("toque a música CLT", origem="teclado")
        await esperar(lambda: fabrica.pontes.get("Música") and fabrica.pontes["Música"].recebidos, limite=1.5)
        assert not kreux.pendentes and kreux.pensando

    _rodar(cenario)


def test_citar_o_projeto_manda_para_ele_mesmo_sendo_pedido_de_tocar(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        controlador._rascunho = ["no projeto kreux toca a música de abertura do jogo"]
        controlador._enviar_rascunho()
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert fabrica.pontes.get("Música") is None

    _rodar(cenario)


def test_com_a_opcao_desligada_volta_a_esperar_na_fila_do_projeto(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.linha_de_musica = False
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        kreux = await _foco_ocupado(controlador, fabrica)
        controlador._rascunho = ["coloca uma música no Spotify"]
        controlador._enviar_rascunho()
        assert [t for _i, t in kreux.pendentes] == ["coloca uma música no Spotify"]
        assert fabrica.pontes.get("Música") is None

    _rodar(cenario)


def test_musica_fala_mesmo_no_modo_silencio_e_usa_modelo_leve(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.fundo_ao_terminar = "silencio"
    controlador, _e, fabrica, falas = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        await _foco_ocupado(controlador, fabrica)
        controlador._rascunho = ["toca Djavan"]
        controlador._enviar_rascunho()
        await esperar(lambda: any("Pronto." in f for f in falas), limite=3.0)
        musica = controlador._linhas.obter(controlador._projeto_da_musica())
        assert not musica.resposta_nova
        opcoes = controlador._cfg_claude_da(musica)
        assert opcoes.modelo == "claude-haiku-5-5" and opcoes.esforco == "low"
        assert controlador._cfg_claude_da(controlador._foco).modelo == controlador.cfg.claude.modelo  # os projetos não mudam
        controlador.cfg.linhas.modelo_musica = ""
        assert controlador._cfg_claude_da(musica).modelo == controlador.cfg.claude.modelo

    _rodar(cenario)


def test_conversa_de_musica_nao_aparece_na_lista_de_projetos_nem_vira_foco(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await _foco_ocupado(controlador, fabrica)
        controlador._rascunho = ["toca Djavan"]
        controlador._enviar_rascunho()
        await esperar(lambda: fabrica.pontes.get("Música") and fabrica.pontes["Música"].recebidos)
        assert "Música" not in [p.nome for p in controlador.projetos()]
        await controlador._trocar_projeto(projeto(controlador, "site"), anunciar=False)
        assert controlador.projeto_atual.nome == "site"
        assert (tmp_path / "dados" / "musica").is_dir()

    _rodar(cenario)


def test_diagnostico_registra_o_pedido_de_musica_e_o_que_ficou_na_fila(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.diagnostico.ligado = True
    cfg.linhas.linha_de_musica = False  # como antes: música entra na fila, e o diagnóstico precisa mostrar isso
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        kreux = await _foco_ocupado(controlador, fabrica)
        controlador._rascunho = ["coloca uma música no Spotify"]
        controlador._enviar_rascunho()
        eventos = [json.loads(l) for l in diagnostico.arquivo_atual().read_text(encoding="utf-8").splitlines()]
        entrada = next(e for e in eventos if e["tipo"] == "fila_entrada")
        assert entrada["musica"] is True and entrada["motivo_espera"] == "pensando" and entrada["ocupada_ha_s"] >= 0
        texto = diagnostico.resumir([diagnostico.arquivo_atual()])
        assert "pedido(s) de música ficaram na fila" in texto
        assert kreux.pensando

    _rodar(cenario)


def test_diagnostico_conta_os_pedidos_de_musica_da_conversa_propria(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.diagnostico.ligado = True
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        await _foco_ocupado(controlador, fabrica)
        controlador._rascunho = ["toca Djavan"]
        controlador._enviar_rascunho()
        await esperar(lambda: fabrica.pontes.get("Música") and fabrica.pontes["Música"].recebidos)
        texto = diagnostico.resumir([diagnostico.arquivo_atual()])
        assert "pedidos de música (conversa própria, sem esperar o projeto): 1" in texto
        assert "ficaram na fila" not in texto

    _rodar(cenario)


# ---------------------------------------------------------------------- projetos que o app conhece
def test_o_app_conhece_os_projetos_do_historico_mesmo_sem_cadastro(tmp_path, monkeypatch):
    cfg = config.Config()  # nenhuma pasta raiz, nenhum projeto cadastrado
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg, projetos=())
    cfg.projetos.pastas_raiz = []
    legado = tmp_path / "fora" / "kreux"
    legado.mkdir(parents=True)
    controlador.historico.abrir("kreux", str(legado), None)
    controlador.historico.registrar({"tipo": "voce", "texto": "oi", "origem": "voz"})
    assert [p.nome for p in controlador.projetos()][1:] == ["kreux"]
    outro = tmp_path / "fora" / "outro"
    outro.mkdir()
    controlador.historico.abrir("outro", str(outro), None)
    controlador.historico.registrar({"tipo": "voce", "texto": "oi", "origem": "voz"})
    assert [p.nome for p in controlador.projetos()][1:] == ["kreux"]  # relê só de tempos em tempos (20 s)
    controlador._historico_lido_em = float("-inf")
    assert sorted(p.nome for p in controlador.projetos()[1:]) == ["kreux", "outro"]
    # e o roteador passa a achar pelo nome, mesmo falado errado
    decisao = controlador._decidir("no creus lista os arquivos")
    assert decisao.projeto.nome == "kreux" and decisao.motivo == "nome_dito" and decisao.texto == "lista os arquivos"


def test_projeto_arquivado_ou_removido_nao_volta_pelo_historico(tmp_path, monkeypatch):
    cfg = config.Config()
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg, projetos=())
    antigo = tmp_path / "fora" / "antigo"
    antigo.mkdir(parents=True)
    controlador.historico.abrir("antigo", str(antigo), None)
    controlador.historico.registrar({"tipo": "voce", "texto": "oi", "origem": "voz"})
    controlador._historico_lido_em = float("-inf")
    assert len(controlador.projetos()) == 2
    controlador.cfg.projetos.removidos.append(str(antigo))
    controlador._historico_lido_em = float("-inf")
    assert [p.nome for p in controlador.projetos()] == ["Área livre"]


def test_pasta_de_projetos_comum_no_windows_entra_no_primeiro_uso():
    assert "C:\\projetos" in config._RAIZES_COMUNS


def test_relatorio_avisa_quando_nao_ha_projeto_cadastrado(tmp_path):
    arquivo = tmp_path / "2026-12-01_10-00-00.jsonl"
    linhas = [
        {"t": "2026-12-01T10:00:00.000", "m": 0.0, "tipo": "inicio"},
        {"t": "2026-12-01T10:00:01.000", "m": 1.0, "tipo": "sessao", "projetos": 0},
    ]
    arquivo.write_text("\n".join(json.dumps(l) for l in linhas), encoding="utf-8")
    texto = diagnostico.resumir([arquivo])
    assert "O app não conhece nenhum projeto seu" in texto and "C:\\projetos" in texto


# ---------------------------------------------------------------------- interface
@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_opcoes_da_musica_nas_configuracoes(app):
    from assistente_local.interface.configuracoes import DialogoConfiguracoes

    dialogo = DialogoConfiguracoes(config.Config())
    assert dialogo._linha_musica.isChecked()
    assert dialogo._modelo_musica.currentData() == "claude-haiku-5-5"
    dialogo._linha_musica.setChecked(False)
    dialogo._modelo_musica.setCurrentIndex(dialogo._modelo_musica.findData(""))
    novo = dialogo.resultado()
    assert novo.linhas.linha_de_musica is False and novo.linhas.modelo_musica == ""


def test_resposta_da_musica_aparece_na_conversa_da_tela(app, tmp_path, monkeypatch):
    from assistente_local.interface.janela import JanelaPrincipal

    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch)
    janela = JanelaPrincipal(controlador.cfg, controlador)
    janela.tratar_evento(ev.ProjetoAtual("kreux", str(tmp_path / "dev" / "kreux"), False))
    antes = janela._lista._coluna.count()
    janela.tratar_evento(ev.FimResposta("Tocando CLT no Spotify.", 1.0, 0.0, linha="x", projeto="Música"))
    assert janela._lista._coluna.count() == antes + 1
    textos = [w.text() for w in janela._lista.findChildren(QLabel)]
    assert any("Tocando CLT no Spotify." in t for t in textos)
