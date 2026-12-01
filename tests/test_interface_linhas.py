"""A interface das linhas de trabalho: indicador na barra lateral, menu e a aba de configurações."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from assistente_local import config  # noqa: E402
from assistente_local import eventos as ev  # noqa: E402
from assistente_local.historico import Historico  # noqa: E402
from assistente_local.interface.barra_lateral import BarraLateral, chave_do_caminho, indicador_da_linha  # noqa: E402
from assistente_local.interface.configuracoes import DialogoConfiguracoes  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _linha(estado="ociosa", **campos):
    return ev.LinhaMudou("c:\\x", "x", "C:\\x", estado, **campos)


def test_indicador_mostra_estado_fila_e_resposta_nova():
    assert indicador_da_linha(None) == ("", "", "")
    texto, _cor, dica = indicador_da_linha(_linha("pensando", fila=2, resposta_nova=True, contexto_pct=41.0))
    assert "2" in texto and "✉" in texto
    assert "Trabalhando" in dica and "contexto 41%" in dica and "2 na fila" in dica
    assert indicador_da_linha(_linha("descansando"))[0] == "○"


def test_indicador_mostra_o_contexto_so_quando_a_conversa_ja_esta_grande():
    pouco = indicador_da_linha(_linha(contexto_pct=20.0, tokens=40000))
    assert "%" not in pouco[0] and "contexto 20%" in pouco[2] and "40.000 tokens" in pouco[2]
    meio, cor_meio, _ = indicador_da_linha(_linha(contexto_pct=60.0))
    cheio, cor_cheio, _ = indicador_da_linha(_linha(contexto_pct=80.0))
    assert "60%" in meio and "80%" in cheio and cor_meio != cor_cheio


def test_barra_lateral_mostra_o_indicador_do_projeto_e_o_menu_da_linha(app, tmp_path):
    pasta = tmp_path / "projeto"
    pasta.mkdir()
    barra = BarraLateral(Historico(tmp_path / "conversas"), "Área livre")
    barra.definir_projetos([("projeto", str(pasta))])
    chave = chave_do_caminho(str(pasta))
    barra.definir_linha(ev.LinhaMudou(chave, "projeto", str(pasta), "pensando", fila=1))
    barra.atualizar()
    quadros = [barra.lista.itemWidget(barra.lista.item(i)) for i in range(barra.lista.count())]
    rotulos = [
        r.text() for q in quadros if q is not None for r in q.findChildren(QLabel) if r.objectName() == "indicadorLinha"
    ]
    assert rotulos and "1" in rotulos[0]
    pedidos = []
    barra.pedido_na_linha.connect(lambda acao, c: pedidos.append((acao, c)))
    menu = barra._menu_do_projeto((chave, "projeto", str(pasta)))
    acoes = {a.text(): a for a in menu.actions() if a.text()}
    assert acoes["Parar este projeto"].isEnabled() and acoes["Falar com este projeto"].isEnabled()
    assert not acoes["Renovar o contexto agora"].isEnabled()  # trabalhando: espera terminar
    assert not acoes["Liberar memória (fechar o Claude Code dele)"].isEnabled()  # trabalhando: não descansa
    acoes["Parar este projeto"].trigger()
    assert pedidos == [("parar", chave)]
    barra.tirar_linha(chave)
    assert chave not in barra._linhas


def test_tabela_de_nomes_edita_grafias_e_esquece_as_aprendidas(app, tmp_path):
    (tmp_path / "kreux").mkdir()
    (tmp_path / "site").mkdir()
    cfg = config.Config()
    cfg.projetos.pastas_raiz = [str(tmp_path)]
    kreux = str(tmp_path / "kreux")
    dialogo = DialogoConfiguracoes(cfg, None, {kreux: ["creus", "kreus"]})
    nomes = [dialogo._tabela.item(i, 0).text() for i in range(dialogo._tabela.rowCount())]
    linha = nomes.index("kreux")
    assert dialogo._tabela.item(linha, 2).text() == "creus, kreus"  # o que o app aprendeu aparece
    dialogo._tabela.item(linha, 1).setText("a loja, loja do zé")
    dialogo._rotear_assunto.setChecked(False)
    dialogo._sem_pista.setCurrentIndex(dialogo._sem_pista.findData("geral"))
    dialogo._similaridade_nome.setValue(0.8)
    dialogo._tabela.setCurrentCell(linha, 0)
    dialogo._esquecer_do_selecionado()
    assert sorted(dialogo.grafias_a_esquecer) == [(kreux, "creus"), (kreux, "kreus")]
    assert dialogo._tabela.item(linha, 2).text() == ""
    novo = dialogo.resultado()
    assert [p.apelidos for p in novo.projetos.lista if p.nome == "kreux"] == [["a loja", "loja do zé"]]
    assert novo.linhas.rotear_por_assunto is False and novo.linhas.sem_pista == "geral"
    assert novo.linhas.similaridade_nome_minima == 0.8
    assert not any(p.nome == "site" for p in novo.projetos.lista)  # só quem ganhou apelido entra na lista


def test_configuracoes_das_linhas_voltam_para_a_config(app):
    cfg = config.Config()
    dialogo = DialogoConfiguracoes(cfg)
    dialogo._max_linhas.setValue(2)
    dialogo._fundo_ao_terminar.setCurrentIndex(dialogo._fundo_ao_terminar.findData("avisar"))
    dialogo._falar_nome_projeto.setChecked(False)
    novo = dialogo.resultado()
    assert novo.linhas.max_paralelas == 2
    assert novo.linhas.fundo_ao_terminar == "avisar" and novo.linhas.falar_nome_do_projeto is False
    assert cfg.linhas.max_paralelas == 3  # a config original não muda

def test_aba_da_memoria_externa_volta_para_a_config_e_verifica_a_skill(app, tmp_path, monkeypatch):
    from assistente_local.interface import configuracoes

    cfg = config.Config()
    assert cfg.memoria_externa.ligada is False  # desligada por padrão
    dialogo = DialogoConfiguracoes(cfg)
    assert not dialogo._mem_ligada.isChecked() and dialogo._mem_renovar.isChecked() and dialogo._mem_fechar.isChecked()
    assert not dialogo._mem_parada.isChecked()
    dialogo._mem_ligada.setChecked(True)
    dialogo._mem_skill.setText("segundo-cerebro")
    dialogo._mem_parada.setChecked(True)
    dialogo._mem_fechar.setChecked(False)
    dialogo._mem_pasta.setText("C:/cofre")
    dialogo._mem_instrucao.setPlainText("Registra {projeto}")
    dialogo._mem_espera.setValue(90)
    novo = dialogo.resultado()
    m = novo.memoria_externa
    assert (m.ligada, m.skill, m.pasta_extra, m.instrucao, m.espera_max_s) == (True, "segundo-cerebro", "C:/cofre", "Registra {projeto}", 90.0)
    assert m.quando == ["renovar", "linha_inativa"]

    monkeypatch.setattr(configuracoes, "achar_skills", lambda _projetos: {"segundo-cerebro": tmp_path / "SKILL.md"})
    dialogo._verificar_skill()
    assert "Achei a skill" in dialogo._mem_verificacao.text()
    dialogo._mem_skill.setText("segundo")
    dialogo._verificar_skill()
    assert "Não achei" in dialogo._mem_verificacao.text() and "segundo-cerebro" in dialogo._mem_verificacao.text()
    dialogo._mem_skill.setText("")
    dialogo._verificar_skill()
    assert "Escreva o nome" in dialogo._mem_verificacao.text()


def test_menu_do_projeto_so_oferece_registrar_com_a_memoria_externa_ligada(app, tmp_path):
    pasta = tmp_path / "projeto"
    pasta.mkdir()
    barra = BarraLateral(Historico(tmp_path / "conversas"), "Área livre")
    chave = chave_do_caminho(str(pasta))
    barra.definir_linha(ev.LinhaMudou(chave, "projeto", str(pasta), "ociosa"))
    textos = lambda: [a.text() for a in barra._menu_do_projeto((chave, "projeto", str(pasta))).actions()]  # noqa: E731
    assert "Registrar na memória externa agora" not in textos()
    barra.memoria_externa_ligada = True
    assert "Registrar na memória externa agora" in textos()
