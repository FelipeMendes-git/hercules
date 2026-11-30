import pytest

from assistente_local import texto_fala, youtube_music


def test_url_de_musica_e_playlist():
    assert youtube_music.url_para_tocar("musica", "abc") == "https://music.youtube.com/watch?v=abc"
    assert youtube_music.url_para_tocar("playlist", "VLPL123") == "https://music.youtube.com/watch?list=PL123"
    assert youtube_music.url_para_tocar("playlist", "LM") == "https://music.youtube.com/watch?list=LM"


def test_conectar_recusa_texto_sem_cookie():
    with pytest.raises(RuntimeError, match="cookie"):
        youtube_music.conectar("user-agent: qualquer coisa")


def test_ferramentas_existem_e_nao_sao_narradas():
    nomes = {f.name for f in youtube_music.criar_ferramentas()}
    assert nomes == {"buscar", "minhas_playlists", "tocar", "conectar"}
    fala, detalhe = texto_fala.descrever_ferramenta(youtube_music.PREFIXO + "tocar", {})
    assert fala == "" and "YouTube Music" in detalhe


def test_normalizar_aceita_raw_com_crlf():
    texto = "accept: */*\r\ncookie: A=1; B=2\r\nx-goog-authuser: 0\r\n"
    assert youtube_music.normalizar_cabecalhos(texto) == "accept: */*\ncookie: A=1; B=2\nx-goog-authuser: 0"


def test_normalizar_aceita_formato_sem_raw_do_chrome():
    texto = (
        ":authority\r\nmusic.youtube.com\r\ncookie\r\nA=1; B=2\r\nx-client-data\r\nCKmd\r\nDecoded:\r\n"
        "message ClientVariations {\r\n  repeated int32 variation_id = [1];\r\n}\r\nx-goog-authuser\r\n0\r\n"
    )
    assert youtube_music.normalizar_cabecalhos(texto) == (
        ":authority: music.youtube.com\ncookie: A=1; B=2\nx-client-data: CKmd\nx-goog-authuser: 0"
    )


def test_tocar_pausa_o_que_ja_toca_antes_de_abrir(monkeypatch):
    import asyncio

    ordem = []

    async def pausar():
        ordem.append("pausar")
        return 1

    monkeypatch.setattr(youtube_music.midia, "pausar_o_que_toca", pausar)
    monkeypatch.setattr(youtube_music, "tocar", lambda tipo, id_: ordem.append("abrir") or "url")
    ferramenta = next(f for f in youtube_music.criar_ferramentas() if f.name == "tocar")
    resultado = asyncio.run(ferramenta.handler({"tipo": "musica", "id": "abc"}))
    assert ordem == ["pausar", "abrir"]
    assert resultado["content"][0]["text"] == "Tocando: url"
