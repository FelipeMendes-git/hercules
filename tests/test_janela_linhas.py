"""A janela principal com várias linhas: só a conversa em foco aparece no chat; as outras vão à barra lateral."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from ajudas_linhas import criar_controlador  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from assistente_local import eventos as ev  # noqa: E402
from assistente_local.interface.barra_lateral import chave_do_caminho  # noqa: E402
from assistente_local.interface.janela import JanelaPrincipal  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _itens(janela):
    return janela._lista._coluna.count()


def test_chat_so_mostra_a_linha_em_foco(app, tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    janela = JanelaPrincipal(controlador.cfg, controlador)
    site = chave_do_caminho(str(tmp_path / "dev" / "site"))
    educai = chave_do_caminho(str(tmp_path / "dev" / "educai"))
    janela.tratar_evento(ev.ProjetoAtual("site", str(tmp_path / "dev" / "site"), False))
    antes = _itens(janela)

    janela.tratar_evento(ev.FalaUsuario("pedido do site", "voz", linha=site))
    assert _itens(janela) == antes + 1  # da linha em foco: aparece
    janela.tratar_evento(ev.FalaUsuario("pedido do educai", "voz", linha=educai))
    janela.tratar_evento(ev.InicioResposta(linha=educai))
    janela.tratar_evento(ev.TextoClaude("resposta do educai", linha=educai))
    janela.tratar_evento(ev.FimResposta("fala", 1.0, 0.0, linha=educai, projeto="educai"))
    assert _itens(janela) == antes + 1  # de outra linha: não suja o chat
    assert janela._bloco is None

    janela.tratar_evento(ev.LinhaMudou(educai, "educai", str(tmp_path / "dev" / "educai"), "pensando", resposta_nova=True))
    assert educai in janela._lateral._linhas
    janela.tratar_evento(ev.LinhaFechada(educai))
    assert educai not in janela._lateral._linhas


def test_aprovacao_de_outra_linha_vai_para_a_caixa_e_nao_para_a_conversa(app, tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    janela = JanelaPrincipal(controlador.cfg, controlador)
    janela.tratar_evento(ev.ProjetoAtual("site", str(tmp_path / "dev" / "site"), False))
    educai = chave_do_caminho(str(tmp_path / "dev" / "educai"))
    antes = _itens(janela)
    pedido = ev.PedidoAprovacao("a1", "Posso rodar npm test?", "npm test", "Bash", "k", linha=educai, projeto="educai")
    janela.tratar_evento(pedido)
    assert _itens(janela) == antes and "a1" not in janela._cartoes  # a conversa da tela não muda
    assert not janela._caixa_aprovacoes.isHidden()  # mas a caixa de permissões avisa, com botões
    janela.tratar_evento(ev.AprovacaoDaVez("a1"))
    textos = [w.text() for w in janela._caixa_aprovacoes.findChildren(QLabel)]
    assert any("educai" in t and "perguntando por voz" in t for t in textos)
    janela.tratar_evento(ev.AprovacaoResolvida("a1", True, "voz", linha=educai))
    assert janela._caixa_aprovacoes.isHidden() and not janela._abertos


def test_aprovacao_do_foco_fica_na_conversa_e_muda_de_lugar_com_o_foco(app, tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    janela = JanelaPrincipal(controlador.cfg, controlador)
    site = chave_do_caminho(str(tmp_path / "dev" / "site"))
    educai = chave_do_caminho(str(tmp_path / "dev" / "educai"))
    janela.tratar_evento(ev.ProjetoAtual("site", str(tmp_path / "dev" / "site"), False))
    janela.tratar_evento(ev.PedidoAprovacao("a1", "Posso rodar npm test?", "npm test", "Bash", "k", linha=site, projeto="site"))
    assert "a1" in janela._cartoes and janela._caixa_aprovacoes.isHidden()  # do foco: cartão na conversa
    janela.tratar_evento(ev.ConversaCarregada("educai", [], linha=educai))  # o foco passa para o educai
    janela.tratar_evento(ev.ProjetoAtual("educai", str(tmp_path / "dev" / "educai"), False))
    assert not janela._caixa_aprovacoes.isHidden() and "a1" not in janela._cartoes  # agora é de outro projeto
    janela.tratar_evento(ev.ConversaCarregada("site", [], linha=site))  # e volta
    assert "a1" in janela._cartoes and janela._caixa_aprovacoes.isHidden()
