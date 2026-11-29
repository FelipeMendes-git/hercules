import os
import sys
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
    assert t["acao"][0] == "Claude: Lendo app.py" and not any(v[2] for v in t.values())
    janela.tratar_evento(ev.EstadoMudou(ev.Estado.ESPERA, ""))
    assert janela._status_menu["acao"].isVisible() is False
