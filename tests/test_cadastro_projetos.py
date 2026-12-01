"""Salvar projetos, pastas de projetos e o jeito de falar o nome: vale no Windows e no Linux (requisito zero)."""

import asyncio
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from ajudas_linhas import criar_controlador, esperar, preparar  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assistente_local import config  # noqa: E402
from assistente_local import eventos as ev  # noqa: E402
from assistente_local.controlador import _FerramentasDoApp  # noqa: E402
from assistente_local.estado import Estado  # noqa: E402


def _rodar(cenario):
    asyncio.run(cenario())


def _como(monkeypatch, sistema):
    monkeypatch.setattr(config, "sistema_atual", lambda: sistema)


# ---------------------------------------------------------------------- caminhos dos dois sistemas
@pytest.mark.parametrize(
    "caminho, windows, linux",
    [
        ("C:\\projetos", True, False),
        ("c:/projetos/kreux", True, False),
        ("\\\\servidor\\pasta", True, False),
        ("/home/ana/projetos", False, True),
        ("~/projetos", True, True),
        ("$HOME/dev", True, True),
        ("%USERPROFILE%\\dev", True, True),
        ("", False, False),
    ],
)
def test_cada_caminho_vale_no_seu_sistema(monkeypatch, caminho, windows, linux):
    _como(monkeypatch, "windows")
    assert config.caminho_e_deste_sistema(caminho) is windows
    _como(monkeypatch, "linux")
    assert config.caminho_e_deste_sistema(caminho) is linux


def test_as_pastas_do_outro_sistema_ficam_guardadas_e_sem_uso(tmp_path, monkeypatch):
    (tmp_path / "casa" / "projetos" / "kreux").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "casa"))
    cfg = config.Config()
    cfg.projetos.pastas_raiz = ["C:\\projetos", "/mnt/dados/projetos", "~/projetos"]
    cfg.projetos.lista = [
        config.Projeto("so-no-windows", "C:\\dev\\x"),
        config.Projeto("so-no-linux", "/srv/y"),
        config.Projeto("em-qualquer", "~/projetos/kreux", ["creus"]),
    ]
    for sistema, esperado in (("windows", ["em-qualquer"]), ("linux", ["em-qualquer"])):
        _como(monkeypatch, sistema)
        nomes = [p.nome for p in config.projetos_disponiveis(cfg)]
        assert esperado[0] in nomes
        assert ("so-no-windows" in nomes) is (sistema == "windows") or not os.path.isdir("C:\\dev\\x")
        assert "so-no-linux" not in nomes or sistema == "linux"
    achado = next(p for p in config.projetos_disponiveis(cfg) if p.nome == "em-qualquer")
    assert achado.caminho == str(tmp_path / "casa" / "projetos" / "kreux") and achado.apelidos == ["creus"]  # "~" expandido


def test_salvar_do_windows_nao_apaga_as_pastas_do_linux_e_vice_versa(monkeypatch):
    guardadas = ["C:\\projetos", "~/dev", "/home/ana/projetos"]
    _como(monkeypatch, "linux")  # no Linux o usuário edita a lista que vê (só as deste sistema) e salva
    assert config.mesclar_do_sistema(guardadas, ["~/dev", "/mnt/x"]) == ["~/dev", "/mnt/x", "C:\\projetos"]
    _como(monkeypatch, "windows")  # e no Windows, o contrário
    assert config.mesclar_do_sistema(guardadas, ["C:\\dev"]) == ["C:\\dev", "/home/ana/projetos"]
    _como(monkeypatch, "linux")  # sem nada deste sistema na lista, o do outro continua
    assert config.mesclar_do_sistema(["C:\\projetos"], []) == ["C:\\projetos"]


def test_pasta_dentro_da_casa_do_usuario_e_guardada_como_til(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    (casa / "dev" / "app").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("USERPROFILE", str(casa))
    assert config.escrever_portavel(str(casa / "dev" / "app")) == "~/dev/app"
    fora = str(tmp_path / "fora")
    assert config.escrever_portavel(fora) == os.path.normpath(fora)  # fora da casa: o caminho inteiro


def test_primeiro_uso_guarda_a_pasta_como_foi_escrita(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    (casa / "projetos").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("USERPROFILE", str(casa))
    cfg = config.padrao_primeira_vez()
    assert "~/projetos" in cfg.projetos.pastas_raiz  # serve nos dois sistemas, em vez do caminho já expandido


def test_o_mesmo_config_vai_e_volta_entre_os_sistemas(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.projetos.pastas_raiz = ["C:\\projetos", "~/projetos"]
    cfg.projetos.lista = [config.Projeto("kreux", "C:\\projetos\\kreux", ["creus"]), config.Projeto("kreux", "/home/a/kreux")]
    arquivo = tmp_path / "config.toml"
    config.salvar(cfg, arquivo)
    lida = config.carregar(arquivo)
    assert lida.projetos.pastas_raiz == ["C:\\projetos", "~/projetos"]
    assert [p.caminho for p in lida.projetos.lista] == ["C:\\projetos\\kreux", "/home/a/kreux"]


# ---------------------------------------------------------------------- janela de configurações
@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_janela_so_mostra_as_pastas_deste_sistema_e_devolve_as_do_outro(app, tmp_path, monkeypatch):
    from assistente_local.interface.configuracoes import DialogoConfiguracoes

    _como(monkeypatch, "linux")
    cfg = config.Config()
    cfg.projetos.pastas_raiz = ["C:\\projetos", "~/dev", "/srv/projetos"]
    dialogo = DialogoConfiguracoes(cfg)
    mostradas = [dialogo._raizes.item(i).text() for i in range(dialogo._raizes.count())]
    assert mostradas == ["~/dev", "/srv/projetos"]  # a do Windows não aparece no Linux
    dialogo._raizes.takeItem(0)
    dialogo._raizes.addItem("/mnt/novo")
    salvo = dialogo.resultado().projetos.pastas_raiz
    assert salvo == ["/srv/projetos", "/mnt/novo", "C:\\projetos"]  # a do Windows continua guardada


def test_adicionar_pasta_na_janela_usa_as_barras_do_sistema(app, tmp_path, monkeypatch):
    from assistente_local.interface import configuracoes
    from assistente_local.interface.configuracoes import DialogoConfiguracoes

    monkeypatch.setattr(configuracoes.QFileDialog, "getExistingDirectory", lambda *a, **k: (tmp_path / "projetos").as_posix())
    dialogo = DialogoConfiguracoes(config.Config())
    dialogo._adicionar_raiz()
    assert dialogo._raizes.item(dialogo._raizes.count() - 1).text() == os.path.normpath(tmp_path / "projetos")


# ---------------------------------------------------------------------- o jeito de falar vale nos dois sistemas
def test_grafia_aprendida_no_windows_serve_no_linux(tmp_path):
    arquivo = tmp_path / "estado.json"
    windows = Estado(arquivo)
    windows.aprender_apelido("C:\\projetos\\kreux", "Cruze")
    de_novo = Estado(arquivo)
    assert de_novo.apelidos_aprendidos("/home/ana/projetos/kreux") == ["Cruze"]  # mesmo nome de pasta
    assert de_novo.apelidos_aprendidos("/home/ana/projetos/enbala") == []
    de_novo.esquecer_apelido("/home/ana/projetos/kreux", "cruze")
    assert Estado(arquivo).apelidos_aprendidos("C:\\projetos\\kreux") == []


def test_estado_antigo_com_grafia_por_caminho_continua_valendo(tmp_path):
    arquivo = tmp_path / "estado.json"
    chave_antiga = os.path.normcase(os.path.abspath("C:/proj/kreux"))
    arquivo.write_text('{"apelidos": {%s: ["creus"]}}' % __import__("json").dumps(chave_antiga), encoding="utf-8")
    estado = Estado(arquivo)
    assert estado.apelidos_aprendidos("C:/proj/kreux") == ["creus"]
    estado.aprender_apelido("C:/proj/kreux", "kreus")
    assert Estado(arquivo).apelidos_aprendidos("C:/proj/kreux") == ["kreus", "creus"] or sorted(
        Estado(arquivo).apelidos_aprendidos("C:/proj/kreux")
    ) == ["creus", "kreus"]


# ---------------------------------------------------------------------- as ferramentas do Claude
def _pasta(tmp_path, nome="kreux", raiz="fora"):
    pasta = tmp_path / raiz / nome
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def test_cadastrar_projeto_salva_a_pasta_o_nome_e_os_jeitos_de_falar(tmp_path, monkeypatch):
    controlador, eventos, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=())
    pasta = _pasta(tmp_path)

    async def cenario():
        ferramentas = _FerramentasDoApp(controlador)
        texto, erro = await ferramentas.cadastrar_projeto(str(pasta), "Cruze, Cruse; K-R-E-U-X")
        assert not erro and "Guardei o projeto kreux" in texto and "Cruze, Cruse, K-R-E-U-X" in texto
        salvo = config.carregar()  # foi para o config.toml de verdade
        assert [(p.nome, p.caminho, p.apelidos) for p in salvo.projetos.lista] == [
            ("kreux", os.path.normpath(str(pasta)), ["Cruze", "Cruse", "K-R-E-U-X"])
        ]
        assert any(isinstance(e, ev.ConfigAlterada) for e in eventos)  # a janela atualiza a lista
        assert [p.nome for p in controlador.projetos()][1:] == ["kreux"]
        assert controlador._resolver_projeto("Cruze").nome == "kreux"  # e o app já acha pelo nome falado errado
        assert controlador._estado_salvo.apelidos_aprendidos(str(pasta)) == ["Cruze", "Cruse", "K-R-E-U-X"]
        # de novo: não duplica
        await ferramentas.cadastrar_projeto(str(pasta), "cruze")
        assert len(config.carregar().projetos.lista) == 1 and config.carregar().projetos.lista[0].apelidos.count("Cruze") == 1
        texto, erro = await ferramentas.cadastrar_projeto(str(tmp_path / "nao-existe"), "")
        assert erro and "não existe" in texto

    _rodar(cenario)


def test_cadastrar_projeto_que_estava_arquivado_ou_removido_volta_para_a_lista(tmp_path, monkeypatch):
    cfg = config.Config()
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg, projetos=())
    pasta = _pasta(tmp_path)
    controlador.cfg.projetos.removidos.append(str(pasta))
    controlador.cfg.projetos.arquivados.append(str(pasta))
    controlador.cfg.projetos.lista.append(config.Projeto("kreux", str(pasta)))
    assert [p.nome for p in controlador.projetos()][1:] == []  # removido: não aparece

    async def cenario():
        texto, erro = await _FerramentasDoApp(controlador).cadastrar_projeto(str(pasta), "")
        assert not erro
        salvo = config.carregar()
        assert salvo.projetos.removidos == [] and salvo.projetos.arquivados == []
        assert [p.nome for p in controlador.projetos()][1:] == ["kreux"]

    _rodar(cenario)


def test_nome_repetido_ganha_a_pasta_de_cima(tmp_path, monkeypatch):
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=())
    um = _pasta(tmp_path, "app", "a")
    outro = _pasta(tmp_path, "app", "b")

    async def cenario():
        ferramentas = _FerramentasDoApp(controlador)
        await ferramentas.cadastrar_projeto(str(um), "")
        await ferramentas.cadastrar_projeto(str(outro), "")
        assert sorted(p.nome for p in controlador.projetos()[1:]) == ["app", "app (b)"]

    _rodar(cenario)


def test_cadastrar_pasta_de_projetos_acha_todos_e_guarda_portavel(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    for nome in ("kreux", "enbala", "hercules"):
        (casa / "projetos" / nome).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("USERPROFILE", str(casa))
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=())
    controlador.cfg.projetos.pastas_raiz = ["C:\\projetos"] if os.name != "nt" else ["/mnt/outro"]  # do outro sistema

    async def cenario():
        await preparar(controlador)
        ferramentas = _FerramentasDoApp(controlador)
        texto, erro = await ferramentas.cadastrar_pasta_de_projetos(str(casa / "projetos"))
        assert not erro and "enbala, hercules, kreux" in texto
        salvo = config.carregar().projetos.pastas_raiz
        assert "~/projetos" in salvo  # dentro da casa: serve no Windows e no Linux
        assert any(c in salvo for c in ("C:\\projetos", "/mnt/outro"))  # a do outro sistema não se perdeu
        assert sorted(p.nome for p in controlador.projetos()[1:]) == ["enbala", "hercules", "kreux"]
        texto, erro = await ferramentas.cadastrar_pasta_de_projetos(str(casa / "projetos"))
        assert not erro and "já estava guardada" in texto
        assert config.carregar().projetos.pastas_raiz.count("~/projetos") == 1
        texto, erro = await ferramentas.cadastrar_pasta_de_projetos(str(tmp_path / "nao-existe"))
        assert erro

    _rodar(cenario)


def test_aprender_nome_de_projeto(tmp_path, monkeypatch):
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=("kreux",))

    async def cenario():
        ferramentas = _FerramentasDoApp(controlador)
        texto, erro = await ferramentas.aprender_nome_de_projeto("kreux", "Cruze")
        assert not erro and "Guardei" in texto
        assert controlador._resolver_projeto("o cruze").nome == "kreux"
        texto, erro = await ferramentas.aprender_nome_de_projeto("kreux", "Cruze")
        assert not erro and "Já sabia" in texto
        texto, erro = await ferramentas.aprender_nome_de_projeto("kreux", "kreux")
        assert not erro and "nada para aprender" in texto
        texto, erro = await ferramentas.aprender_nome_de_projeto("banana", "x")
        assert erro

    _rodar(cenario)


def test_o_caso_da_conversa_nome_nao_achado_e_depois_a_pasta(tmp_path, monkeypatch):
    """"Vamos voltar para o Cruze" → não achou → o usuário diz onde fica → o app guarda a pasta e o jeito de falar."""
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=())
    pasta = _pasta(tmp_path)

    async def cenario():
        await preparar(controlador)
        ferramentas = _FerramentasDoApp(controlador, controlador._foco)
        texto, erro = await ferramentas.trocar_projeto("Cruze", "")
        assert erro  # não conhecia
        texto, erro = await ferramentas.trocar_projeto("Kreux", "")
        assert erro  # o Claude tentou outra grafia, também sem sucesso
        texto, erro = await ferramentas.trocar_projeto(str(pasta), "")  # agora pela pasta
        assert not erro
        await esperar(lambda: controlador.projeto_atual and controlador.projeto_atual.nome == "kreux")
        salvo = config.carregar()
        assert [p.caminho for p in salvo.projetos.lista] == [os.path.normpath(str(pasta))]  # a pasta ficou guardada
        assert controlador._estado_salvo.apelidos_aprendidos(str(pasta)) == ["Cruze"]  # e como ele fala o nome
        assert controlador._resolver_projeto("Cruze").nome == "kreux"  # da próxima vez, achou

    _rodar(cenario)


def test_nome_sem_nenhuma_semelhanca_nao_e_aprendido_por_engano(tmp_path, monkeypatch):
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=())
    pasta = _pasta(tmp_path)

    async def cenario():
        await preparar(controlador)
        ferramentas = _FerramentasDoApp(controlador, controlador._foco)
        await ferramentas.trocar_projeto("geladeira nova", "")  # uma busca que não tem nada a ver
        await ferramentas.trocar_projeto(str(pasta), "")
        await asyncio.sleep(0.1)  # deixa a troca de foco acontecer
        assert controlador._estado_salvo.apelidos_aprendidos(str(pasta)) == []
        assert [p.nome for p in config.carregar().projetos.lista] == ["kreux"]  # a pasta, sim, foi guardada

    _rodar(cenario)


def test_nome_procurado_ha_muito_tempo_nao_conta(tmp_path, monkeypatch):
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, projetos=())
    pasta = _pasta(tmp_path)
    controlador._lembrar_nome_nao_achado("Cruze")
    antigo, quando = controlador._nomes_nao_achados[0]
    controlador._nomes_nao_achados[0] = (antigo, quando - 600)  # há 10 minutos
    controlador._projeto_achado_pelo_caminho(config.Projeto("kreux", str(pasta)))
    assert controlador._estado_salvo.apelidos_aprendidos(str(pasta)) == []


def test_o_claude_foi_instruido_a_salvar():
    from assistente_local.ponte_claude import INSTRUCOES_VOZ

    assert "cadastrar_projeto" in INSTRUCOES_VOZ and "aprender_nome_de_projeto" in INSTRUCOES_VOZ
    assert "Só trocar_projeto não guarda nada" in INSTRUCOES_VOZ
