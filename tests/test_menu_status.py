import copy
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from assistente_local import config as cfgmod
from assistente_local import eventos as ev
from assistente_local.texto_fala import uma_linha


def test_uma_linha_corta_e_tira_quebras():
    assert uma_linha("a\n  b\tc") == "a b c"
    longo = uma_linha("x" * 200, 70)
    assert len(longo) == 70 and longo.endswith("…")
    assert uma_linha("") == ""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="as linhas só existem no Linux")
def test_menu_da_bandeja_mostra_o_status(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from assistente_local.interface.janela import JanelaPrincipal

    QApplication.instance() or QApplication([])
    janela = JanelaPrincipal(cfgmod.Config(), MagicMock())
    textos = lambda: {c: (a.text(), a.isVisible(), a.isEnabled()) for c, a in janela._status_menu.items()}  # noqa: E731
    assert janela._status_menu["estado"].text().startswith("Estado: ")
    janela.tratar_evento(ev.FalaUsuario("abre o   projeto\nagora " + "x" * 100))
    janela.tratar_evento(ev.InicioResposta())
    janela.tratar_evento(ev.TextoClaude("Certo, "))
    janela.tratar_evento(ev.TextoClaude("já abri."))
    janela.tratar_evento(ev.AcaoClaude("Lendo app.py", "Read"))
    t = textos()
    assert t["voce"][0].startswith("Você: abre o projeto agora") and len(t["voce"][0]) <= 70
    assert t["resposta"][0].endswith("Certo, já abri.")
    assert t["acao"][0] == "Claude: Lendo app.py" and not t["acao"][2] and not t["estado"][2]
    assert t["voce"][2] and t["resposta"][2]  # clicáveis
    janela.tratar_evento(ev.EstadoMudou(ev.Estado.ESPERA, ""))
    assert janela._status_menu["acao"].isVisible() is False


def _janela(monkeypatch, linux=True):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from assistente_local.interface import janela as modulo

    monkeypatch.setattr(modulo, "LINUX", linux)
    QApplication.instance() or QApplication([])
    controlador = MagicMock()
    controlador.projetos.return_value = [
        SimpleNamespace(nome="Livre", caminho="/tmp/livre"),
        SimpleNamespace(nome="Outro", caminho="/tmp/outro"),
    ]
    controlador.projeto_atual = SimpleNamespace(nome="Livre", caminho="/tmp/livre")
    return modulo.JanelaPrincipal(cfgmod.Config(), controlador), controlador


def _acoes(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def test_menu_linux_tem_submenus_e_parar(monkeypatch):
    janela, ctrl = _janela(monkeypatch, linux=True)
    itens = _acoes(janela._menu)
    for nome in ("Parar", "Mostrar janela", "Recolher para a bolinha", "Claude", "Projeto", "Sair"):
        assert nome in itens
    assert not itens["Parar"].isEnabled()
    janela.tratar_evento(ev.EstadoMudou(ev.Estado.PENSANDO, ""))
    assert itens["Parar"].isEnabled()
    janela.tratar_evento(ev.EstadoMudou(ev.Estado.ESPERA, ""))
    assert not itens["Parar"].isEnabled()
    itens["Parar"].trigger()  # desabilitada não dispara; habilita e confere
    janela.tratar_evento(ev.EstadoMudou(ev.Estado.FALANDO, ""))
    itens["Parar"].trigger()
    ctrl.interromper.assert_called_once()

    sub = itens["Projeto"].menu()  # já preenchido, sem aboutToShow
    assert sub.actions()
    projetos = _acoes(sub)
    assert projetos["Livre"].isChecked() and not projetos["Outro"].isChecked()
    projetos["Outro"].trigger()
    ctrl.trocar_projeto.assert_called_once_with("/tmp/outro")
    janela.tratar_evento(ev.ProjetoAtual("Outro", "/tmp/outro", False))  # a marca acompanha o evento
    projetos = _acoes(itens["Projeto"].menu())
    assert projetos["Outro"].isChecked() and not projetos["Livre"].isChecked()

    sub = itens["Claude"].menu()
    assert sub.actions()
    titulos = [a.text() for a in sub.actions() if a.text()]
    assert "Modelo" in titulos and "Esforço" in titulos and "Permissões" in titulos
    marcadas = [a for a in sub.actions() if a.isChecked()]
    assert len(marcadas) == 3
    outra = next(a for a in sub.actions() if a.isCheckable() and not a.isChecked() and a.text().startswith("Sonnet"))
    outra.trigger()
    ctrl.mudar_claude.assert_called_once()
    novo = copy.deepcopy(janela.cfg)
    novo.claude.modelo = "claude-sonnet-5-5"
    janela.tratar_evento(ev.ConfigAlterada(novo))  # a marca acompanha a configuração
    sub = itens["Claude"].menu()
    assert next(a for a in sub.actions() if a.text().startswith("Sonnet")).isChecked()
    assert not janela._acao_recolher.isVisible() or janela.cfg.interface.janela_compacta
    assert "modelo" in ctrl.mudar_claude.call_args.kwargs


def test_menu_fora_do_linux_fica_como_antes(monkeypatch):
    janela, _ = _janela(monkeypatch, linux=False)
    textos = [a.text() for a in janela._menu.actions() if a.text() and a.isVisible()]
    assert textos == [
        "Mostrar janela", "Microfone ligado", "Nova conversa", "Conversas salvas…",
        "Configurações…", "Sempre em primeiro plano", "Sair",
    ]
    assert janela._status_menu == {}
