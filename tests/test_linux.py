import asyncio
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="partes do Linux")


def test_pasta_de_dados_segue_o_xdg(monkeypatch, tmp_path):
    from assistente_local import caminhos

    monkeypatch.delenv(caminhos.VAR_DADOS, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(caminhos, "raiz_app", lambda: tmp_path / "sem-pasta-dados")
    assert caminhos.pasta_dados() == tmp_path / "assistenteLocal"


def test_iniciar_com_o_sistema_usa_o_autostart(monkeypatch, tmp_path):
    from assistente_local import inicializacao

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not inicializacao.ativo()
    inicializacao.definir(True)
    arquivo = tmp_path / "autostart" / "assistenteLocal.desktop"
    assert inicializacao.ativo() and "--bandeja" in arquivo.read_text()
    inicializacao.definir(False)
    assert not inicializacao.ativo() and not arquivo.exists()


def test_musica_vai_para_o_player_que_esta_tocando(monkeypatch):
    from assistente_local import midia

    chamadas = []

    def rodar(*argumentos):
        chamadas.append(argumentos)
        saida = ""
        if argumentos[1:] == ("-l",):
            saida = "vlc\nspotify\n"
        elif argumentos[-1] == "status":
            saida = "Playing" if argumentos[2] == "spotify" else "Paused"
        elif argumentos[-1] == "position":
            saida = "42.0"
        return subprocess.CompletedProcess(argumentos, 0, saida, "")

    monkeypatch.setattr(midia, "_rodar", rodar)
    monkeypatch.setattr(midia.shutil, "which", lambda nome: "/usr/bin/" + nome)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    assert asyncio.run(midia.executar(midia.ANTERIOR))
    # passou dos 3 s: o primeiro "voltar" só recomeçaria a música, então vão dois
    assert [c for c in chamadas if c[-1] == "previous"] == [("playerctl", "-p", "spotify", "previous")] * 2

    chamadas.clear()
    assert asyncio.run(midia.executar(midia.AUMENTAR, 5))
    assert chamadas == [("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+")]


def test_acha_caminhos_do_linux_no_texto(tmp_path):
    from assistente_local.texto_fala import encontrar_caminhos

    arquivo = tmp_path / "relatorio.pdf"
    arquivo.write_text("x")
    assert encontrar_caminhos(f"Pronto: [abrir](file://{arquivo})") == [str(arquivo)]
    assert encontrar_caminhos("isso e/ou aquilo, 1/2 xícara") == []
