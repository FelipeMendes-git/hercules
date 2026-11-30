"""Integração com o Spotify: instala, registra e conecta o servidor MCP de ``integracoes/spotify``.

O servidor (Node) é quem fala com a Web API do Spotify; o Claude o enxerga como ferramentas ``mcp__spotify__*``.
Aqui ficam só os passos de configuração, usados pela aba Spotify das configurações. Detalhes no README.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from .caminhos import raiz_app

NOME_SERVIDOR = "spotify"
REDIRECT_URI = "http://127.0.0.1:8888/callback"
PAINEL_URL = "https://developer.spotify.com/dashboard"
PASTA_TOKENS = Path.home() / ".hercules-spotify"  # fora do repositório: Client ID e tokens
_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def pasta_servidor() -> Path:
    return raiz_app() / "integracoes" / "spotify"


def ler_client_id() -> str:
    try:
        return str(json.loads((PASTA_TOKENS / "config.json").read_text(encoding="utf-8")).get("clientId", ""))
    except (OSError, ValueError):
        return ""


def gravar_client_id(client_id: str) -> None:
    PASTA_TOKENS.mkdir(parents=True, exist_ok=True)
    (PASTA_TOKENS / "config.json").write_text(json.dumps({"clientId": client_id.strip()}), encoding="utf-8")


def _rodar(comando: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        comando, capture_output=True, text=True, encoding="utf-8", timeout=timeout, creationflags=_SEM_JANELA
    )


def _node() -> str:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js não encontrado. Instale em https://nodejs.org e tente de novo.")
    return node


def status() -> str:
    """``conectado``, ``desconectado``, ``sem-client-id`` ou ``sem-node``."""
    try:
        node = _node()
    except RuntimeError:
        return "sem-node"
    if not (pasta_servidor() / "node_modules").is_dir():
        return "sem-client-id" if not ler_client_id() else "desconectado"
    saida = _rodar([node, str(pasta_servidor() / "server.mjs"), "status"], 20)
    return saida.stdout.strip() or "desconectado"


def conectar(cli: str | None) -> str:
    """Instala as dependências, registra o servidor no Claude Code e abre o login. Devolve uma mensagem."""
    node = _node()
    pasta = pasta_servidor()
    if not (pasta / "node_modules").is_dir():
        npm = shutil.which("npm")
        if not npm:
            raise RuntimeError("npm não encontrado (vem com o Node.js).")
        saida = _rodar([npm, "install", "--prefix", str(pasta)], 300)
        if saida.returncode:
            raise RuntimeError(f"npm install falhou: {saida.stderr.strip()[-300:]}")
    claude = cli if cli and cli != "auto" else shutil.which("claude")
    if not claude:
        raise RuntimeError("Claude Code não encontrado para registrar o servidor.")
    _rodar([claude, "mcp", "remove", "--scope", "user", NOME_SERVIDOR], 60)  # refaz o registro (caminho pode ter mudado)
    registro = _rodar([claude, "mcp", "add", "--scope", "user", NOME_SERVIDOR, "--", node, str(pasta / "server.mjs")], 60)
    if registro.returncode:
        raise RuntimeError(f"Não consegui registrar no Claude Code: {registro.stderr.strip()[-300:]}")
    login = _rodar([node, str(pasta / "server.mjs"), "login"], 180)  # abre o navegador; espera você aceitar
    if login.returncode:
        raise RuntimeError(login.stderr.strip() or "O login não foi concluído.")
    return "Spotify conectado. Vale a partir da próxima conversa (ou depois de reiniciar o Hércules)."


def desconectar() -> None:
    _rodar([_node(), str(pasta_servidor() / "server.mjs"), "logout"], 20)
