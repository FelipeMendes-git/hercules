"""YouTube Music: buscar músicas, ver as playlists do usuário e tocar no navegador.

O YouTube Music não tem API oficial; a busca e a biblioteca vêm da ``ytmusicapi`` (não oficial). Para a
biblioteca (playlists, curtidas), a ``ytmusicapi`` usa os cabeçalhos de uma requisição do navegador logado,
guardados em ``dados/youtube_music.json``. Tocar é abrir o link no navegador padrão (onde o usuário já está
logado); pausar, pular e volume continuam no ``midia.py``.

O Claude enxerga isto como as ferramentas ``mcp__youtube_music__*``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

from claude_agent_sdk import SdkMcpTool, tool

from . import midia
from .caminhos import pasta_dados

log = logging.getLogger(__name__)

NOME_SERVIDOR = "youtube_music"
PREFIXO = f"mcp__{NOME_SERVIDOR}__"
BASE = "https://music.youtube.com"
_TIPOS = {"musica": "songs", "playlist": "playlists", "album": "albums", "artista": "artists", "video": "videos"}

COMO_CONECTAR = (
    "Para acessar a biblioteca do usuário: no navegador logado, abrir music.youtube.com, apertar F12, aba Rede "
    "(Network), filtrar por 'browse', clicar numa requisição POST para music.youtube.com, e em Cabeçalhos da "
    "requisição (Request Headers) copiar tudo (no Chrome, ativar 'Bruto'/'Raw' antes; no Firefox, clicar com o "
    "direito > Copiar cabeçalhos da requisição). Depois chamar a ferramenta conectar, que lê da área de transferência."
)


def arquivo_login() -> Path:
    return pasta_dados() / "youtube_music.json"


def conectado() -> bool:
    return arquivo_login().is_file()


def _cliente(com_login: bool = False):
    from ytmusicapi import YTMusic

    if com_login:
        if not conectado():
            raise RuntimeError("A conta do YouTube Music ainda não foi conectada. " + COMO_CONECTAR)
        return YTMusic(str(arquivo_login()))
    return YTMusic(str(arquivo_login()) if conectado() else None)


def _ler_area_de_transferencia() -> str:
    if sys.platform == "win32":
        import win32clipboard

        win32clipboard.OpenClipboard()
        try:
            return str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT))
        finally:
            win32clipboard.CloseClipboard()
    for comando in (["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
        if shutil.which(comando[0]):
            return subprocess.run(comando, capture_output=True, text=True, timeout=5).stdout
    raise RuntimeError("não consegui ler a área de transferência")


# ---------------------------------------------------------------------- operações (síncronas)
def normalizar_cabecalhos(texto: str) -> str:
    """Deixa os cabeçalhos no formato "nome: valor", um por linha, sem ``\\r``.

    Aceita também o que o Chrome copia sem ativar "Raw": nome numa linha e valor na seguinte
    (com blocos extras, como o "Decoded:" do x-client-data, que são ignorados)."""
    linhas = [linha.strip() for linha in texto.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    linhas = [linha for linha in linhas if linha]
    if any(re.match(r"^cookie\s*:", linha, re.IGNORECASE) for linha in linhas):
        return "\n".join(linhas)
    pares, i = [], 0
    while i < len(linhas) - 1:
        if re.fullmatch(r":?[a-z0-9-]+", linhas[i]):
            pares.append(f"{linhas[i]}: {linhas[i + 1]}")
            i += 2
        else:
            i += 1
    return "\n".join(pares)


def conectar(cabecalhos: str) -> str:
    from ytmusicapi import setup

    texto = normalizar_cabecalhos(cabecalhos)
    if "cookie" not in texto.lower():
        raise RuntimeError("O texto copiado não tem os cabeçalhos com o cookie de login. " + COMO_CONECTAR)
    arquivo_login().parent.mkdir(parents=True, exist_ok=True)
    setup(filepath=str(arquivo_login()), headers_raw=texto)
    try:
        playlists = _cliente(True).get_library_playlists(limit=5)
    except Exception as erro:
        arquivo_login().unlink(missing_ok=True)
        raise RuntimeError(f"Os cabeçalhos não funcionaram ({erro}). " + COMO_CONECTAR) from erro
    return f"YouTube Music conectado ({len(playlists)}+ playlists encontradas)."


def desconectar() -> None:
    arquivo_login().unlink(missing_ok=True)


def _artistas(item: dict) -> str:
    nomes = [a.get("name", "") for a in item.get("artists") or [] if a.get("id")]
    return ", ".join(n for n in nomes if n)


def buscar(consulta: str, tipo: str = "musica", na_biblioteca: bool = False, limite: int = 6) -> list[dict[str, str]]:
    filtro = _TIPOS.get(tipo, "songs")
    escopo = "library" if na_biblioteca else None
    resultados = _cliente(na_biblioteca).search(consulta, filter=filtro, scope=escopo, limit=limite)
    itens = []
    for r in resultados[:limite]:
        if filtro in ("songs", "videos") and r.get("videoId"):
            itens.append({"tipo": tipo, "id": r["videoId"], "titulo": r.get("title", ""), "artista": _artistas(r),
                          "album": (r.get("album") or {}).get("name", "")})
        elif filtro == "playlists" and r.get("browseId"):
            itens.append({"tipo": "playlist", "id": r["browseId"].removeprefix("VL"), "titulo": r.get("title", ""),
                          "autor": r.get("author", "")})
        elif filtro == "albums" and r.get("browseId"):
            itens.append({"tipo": "album", "id": r["browseId"], "titulo": r.get("title", ""), "artista": _artistas(r),
                          "ano": str(r.get("year") or "")})
        elif filtro == "artists" and r.get("browseId"):
            itens.append({"tipo": "artista", "id": r["browseId"], "titulo": r.get("artist", "")})
    return itens


def minhas_playlists() -> list[dict[str, str]]:
    itens = [{"tipo": "playlist", "id": "LM", "titulo": "Músicas curtidas"}]
    for p in _cliente(True).get_library_playlists(limit=None):
        pid = str(p.get("playlistId", ""))
        if pid and pid != "LM":
            itens.append({"tipo": "playlist", "id": pid, "titulo": p.get("title", ""), "musicas": str(p.get("count", ""))})
    return itens


def url_para_tocar(tipo: str, id_: str) -> str:
    if tipo in ("musica", "video"):
        return f"{BASE}/watch?v={id_}"
    if tipo == "album":
        id_ = _cliente().get_album(id_).get("audioPlaylistId") or id_
        tipo = "playlist"
    elif tipo == "artista":
        artista = _cliente().get_artist(id_)
        lista = artista.get("shuffleId") or artista.get("radioId") or ""  # as músicas do artista, embaralhadas
        if not lista:
            return f"{BASE}/channel/{id_}"
        id_ = lista
        tipo = "playlist"
    if tipo == "playlist":
        return f"{BASE}/watch?list={id_.removeprefix('VL')}"
    raise ValueError(f"tipo desconhecido: {tipo}")


def tocar(tipo: str, id_: str) -> str:
    url = url_para_tocar(tipo, id_)
    if not webbrowser.open(url):
        raise RuntimeError(f"não consegui abrir o navegador em {url}")
    return url


# ---------------------------------------------------------------------- ferramentas do Claude
def _resultado(texto: str, erro: bool = False) -> dict[str, Any]:
    resposta: dict[str, Any] = {"content": [{"type": "text", "text": texto}]}
    if erro:
        resposta["is_error"] = True
    return resposta


def _linhas(itens: list[dict[str, str]]) -> str:
    if not itens:
        return "Nada encontrado."
    return "\n".join(" | ".join(f"{k}: {v}" for k, v in item.items() if v) for item in itens)


async def _executar(funcao, *args) -> dict[str, Any]:
    try:
        return _resultado(await asyncio.to_thread(funcao, *args))
    except Exception as erro:
        log.warning("YouTube Music: %s", erro)
        return _resultado(f"Erro no YouTube Music: {erro}", True)


def criar_ferramentas() -> list[SdkMcpTool]:
    @tool(
        "buscar",
        "Busca no YouTube Music. tipo: musica (padrão), playlist, album, artista ou video. Com na_biblioteca, busca só "
        "na biblioteca do usuário (precisa da conta conectada). Devolve itens com id para usar em tocar.",
        {
            "type": "object",
            "properties": {
                "consulta": {"type": "string"},
                "tipo": {"type": "string", "enum": list(_TIPOS)},
                "na_biblioteca": {"type": "boolean"},
            },
            "required": ["consulta"],
        },
    )
    async def ferramenta_buscar(args):
        return await _executar(
            lambda: _linhas(buscar(str(args["consulta"]), str(args.get("tipo") or "musica"), bool(args.get("na_biblioteca"))))
        )

    @tool(
        "minhas_playlists",
        "Lista as playlists da biblioteca do usuário no YouTube Music (inclui 'Músicas curtidas', id LM), com id para "
        "usar em tocar. Escolha pelo nome aproximado que ele falou.",
        {},
    )
    async def ferramenta_playlists(_args):
        return await _executar(lambda: _linhas(minhas_playlists()))

    @tool(
        "tocar",
        "Toca no YouTube Music, abrindo no navegador do usuário (onde ele está logado). Uma música já emenda num rádio "
        "com músicas parecidas. Use o tipo e o id que vieram de buscar ou minhas_playlists. "
        "Pausar, pular e volume o próprio app resolve.",
        {
            "type": "object",
            "properties": {
                "tipo": {"type": "string", "enum": list(_TIPOS)},
                "id": {"type": "string"},
            },
            "required": ["tipo", "id"],
        },
    )
    async def ferramenta_tocar(args):
        # Cada pedido abre uma aba nova: pausa o que já toca para as duas músicas não tocarem juntas.
        await midia.pausar_o_que_toca()
        return await _executar(
            lambda: "Tocando: " + tocar(str(args["tipo"]), str(args["id"]))
        )

    @tool(
        "conectar",
        "Conecta a conta do YouTube Music do usuário lendo os cabeçalhos de requisição que ele copiou do navegador "
        "(está na área de transferência). Se ele ainda não copiou, explique o passo a passo antes. " + COMO_CONECTAR,
        {},
    )
    async def ferramenta_conectar(_args):
        return await _executar(lambda: conectar(_ler_area_de_transferencia()))

    return [ferramenta_buscar, ferramenta_playlists, ferramenta_tocar, ferramenta_conectar]
