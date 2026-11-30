from assistente_local import spotify


def test_client_id_grava_e_le(tmp_path, monkeypatch):
    monkeypatch.setattr(spotify, "PASTA_TOKENS", tmp_path / ".hercules-spotify")
    assert spotify.ler_client_id() == ""
    spotify.gravar_client_id("  abc123 ")
    assert spotify.ler_client_id() == "abc123"


def test_servidor_existe():
    assert (spotify.pasta_servidor() / "server.mjs").is_file()
