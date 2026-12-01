"""O servidor MCP do Spotify (Node): espera o Spotify abrir em vez de desistir. Roda os testes do próprio Node."""

import shutil
import subprocess
from pathlib import Path

import pytest

PASTA = Path(__file__).resolve().parents[1] / "integracoes" / "spotify"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node não está instalado")
@pytest.mark.skipif(not (PASTA / "node_modules").is_dir(), reason="falta instalar o servidor do Spotify (npm install)")
def test_testes_do_servidor_do_spotify_passam():
    resultado = subprocess.run(
        ["node", "--test"], cwd=PASTA, capture_output=True, text=True, encoding="utf-8", timeout=120
    )
    assert resultado.returncode == 0, resultado.stdout[-3000:] + resultado.stderr[-1000:]
    assert "fail 0" in resultado.stdout
