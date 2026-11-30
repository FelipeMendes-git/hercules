"""Captura da tela no Linux (a parte Windows fica em ``tela.py``).

- X11: ``mss`` (rápido, sem programa externo); a janela ativa vem do ``xprop``/``xwininfo``.
- Wayland: o compositor não deixa um app ler a tela direto, então usa a ferramenta do desktop
  que estiver instalada: ``grim`` (Sway, Hyprland...), ``gnome-screenshot`` (GNOME),
  ``spectacle`` (KDE). Em Wayland não dá para escolher só a janela ativa: vai o monitor.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import plataforma


class _Erro(RuntimeError):
    pass


def _rodar(*argumentos: str, timeout: float = 10) -> str:
    resultado = subprocess.run(list(argumentos), capture_output=True, text=True, timeout=timeout)
    if resultado.returncode != 0:
        raise _Erro(f"{argumentos[0]} falhou: {resultado.stderr.strip() or resultado.returncode}")
    return resultado.stdout


def _reduzir(imagem, largura: int, altura: int) -> np.ndarray:
    from PIL import Image

    if imagem.size != (largura, altura):
        imagem = imagem.resize((largura, altura), Image.LANCZOS)
    return np.asarray(imagem.convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------------- X11
def _monitores_x11() -> list[tuple[int, int, int, int]]:
    """(x, y, largura, altura) de cada monitor, com o principal primeiro."""
    import mss

    with mss.mss() as sct:
        lista = [(m["left"], m["top"], m["width"], m["height"]) for m in sct.monitors[1:]]
    principal = None
    if shutil.which("xrandr"):
        try:
            for linha in _rodar("xrandr", "--listmonitors").splitlines():
                casamento = re.search(r"\*\S*\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
                if casamento:
                    w, h, x, y = map(int, casamento.groups())
                    principal = (x, y, w, h)
                    break
        except Exception:
            pass
    lista.sort(key=lambda r: (r != principal, r[0], r[1]))
    return lista


def _propriedade(janela: str, nome: str) -> str:
    try:
        saida = _rodar("xprop", "-id", janela, nome, timeout=3)
    except Exception:
        return ""
    return "" if "not found" in saida or "no such atom" in saida else saida


def _janela_ativa_x11() -> tuple[tuple[int, int, int, int], str]:
    """A janela de cima que não é do próprio app (quem fala com o Hércules costuma deixar ele na frente)."""
    if not (shutil.which("xprop") and shutil.which("xwininfo")):
        raise _Erro("para ver só a janela ativa, instale o x11-utils (xprop e xwininfo)")
    pilha = _rodar("xprop", "-root", "_NET_CLIENT_LIST_STACKING")
    janelas = re.findall(r"0x[0-9a-fA-F]+", pilha)
    meu_pid = os.getpid()
    for janela in reversed(janelas):  # a lista vem de baixo para cima
        pid = re.search(r"=\s*(\d+)", _propriedade(janela, "_NET_WM_PID"))
        if pid and int(pid.group(1)) == meu_pid:
            continue
        estado = _propriedade(janela, "_NET_WM_STATE")
        if "_NET_WM_STATE_HIDDEN" in estado:
            continue
        tipo = _propriedade(janela, "_NET_WM_WINDOW_TYPE")
        if tipo and "NORMAL" not in tipo and "DIALOG" not in tipo:
            continue  # painéis, área de trabalho, docks
        info = _rodar("xwininfo", "-id", janela)
        valores = {}
        for chave, rotulo in (("x", "Absolute upper-left X"), ("y", "Absolute upper-left Y"),
                              ("w", "Width"), ("h", "Height")):
            casamento = re.search(rf"{rotulo}:\s+(-?\d+)", info)
            if casamento:
                valores[chave] = int(casamento.group(1))
        if len(valores) < 4 or valores["w"] <= 0 or valores["h"] <= 0:
            continue
        titulo = re.search(r'=\s*"(.*)"', _propriedade(janela, "_NET_WM_NAME") or _propriedade(janela, "WM_NAME"))
        return (valores["x"], valores["y"], valores["w"], valores["h"]), titulo.group(1) if titulo else ""
    raise _Erro("não há janela ativa")


def _copiar_x11(area: tuple[int, int, int, int]):
    import mss
    from PIL import Image

    x, y, w, h = area
    with mss.mss() as sct:
        bruto = sct.grab({"left": x, "top": y, "width": w, "height": h})
    return Image.frombytes("RGB", bruto.size, bruto.bgra, "raw", "BGRX")


# ---------------------------------------------------------------------- Wayland
def _print_wayland():
    """Print da tela inteira pela ferramenta do desktop."""
    from PIL import Image

    with tempfile.TemporaryDirectory(prefix="hercules-") as pasta:
        arquivo = Path(pasta) / "tela.png"
        tentativas: list[list[str]] = []
        if shutil.which("grim"):
            tentativas.append(["grim", str(arquivo)])
        if shutil.which("gnome-screenshot"):
            tentativas.append(["gnome-screenshot", "-f", str(arquivo)])
        if shutil.which("spectacle"):
            tentativas.append(["spectacle", "-b", "-n", "-f", "-o", str(arquivo)])
        if not tentativas:
            raise _Erro("em Wayland é preciso o grim, o gnome-screenshot ou o spectacle para ver a tela")
        erros = []
        for comando in tentativas:
            try:
                _rodar(*comando, timeout=20)
                if arquivo.is_file() and arquivo.stat().st_size:
                    with Image.open(arquivo) as imagem:
                        return imagem.convert("RGB"), comando[0]
            except Exception as erro:
                erros.append(str(erro))
        raise _Erro("; ".join(erros) or "nenhuma ferramenta de print funcionou")


def _monitores_qt() -> list[tuple[int, int, int, int]]:
    """Geometria lógica dos monitores segundo o Qt (quando a interface está aberta)."""
    try:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
        if app is None:
            return []
        principal = QGuiApplication.primaryScreen()
        telas = sorted(QGuiApplication.screens(), key=lambda t: (t is not principal, t.geometry().x()))
        return [(t.geometry().x(), t.geometry().y(), t.geometry().width(), t.geometry().height()) for t in telas]
    except Exception:
        return []


# ---------------------------------------------------------------------- entrada
def capturar(alvo: str, monitor: int, tamanho_reduzido, codificar_png, Captura, ErroCaptura):
    try:
        if not plataforma.wayland() and os.environ.get("DISPLAY"):
            return _capturar_x11(alvo, monitor, tamanho_reduzido, codificar_png, Captura, ErroCaptura)
        if plataforma.wayland():
            return _capturar_wayland(alvo, monitor, tamanho_reduzido, codificar_png, Captura, ErroCaptura)
    except ErroCaptura:
        raise
    except Exception as erro:
        raise ErroCaptura(str(erro)) from erro
    raise ErroCaptura("Não há tela gráfica (nem DISPLAY nem WAYLAND_DISPLAY).")


def _capturar_x11(alvo, monitor, tamanho_reduzido, codificar_png, Captura, ErroCaptura):
    lista = _monitores_x11()
    if not lista:
        raise ErroCaptura("Não achei nenhum monitor.")
    if alvo == "janela":
        area, titulo = _janela_ativa_x11()
        descricao = f"janela ativa: {titulo or 'sem título'}"
    elif alvo == "todos":
        esquerda, topo = min(r[0] for r in lista), min(r[1] for r in lista)
        direita = max(r[0] + r[2] for r in lista)
        baixo = max(r[1] + r[3] for r in lista)
        area = (esquerda, topo, direita - esquerda, baixo - topo)
        descricao = f"todos os {len(lista)} monitores" if len(lista) > 1 else "a tela inteira"
    else:
        if not 1 <= monitor <= len(lista):
            raise ErroCaptura(f"O monitor {monitor} não existe; há {len(lista)} monitor(es).")
        area = lista[monitor - 1]
        descricao = "monitor principal" if monitor == 1 else f"monitor {monitor}"
    if area[2] <= 0 or area[3] <= 0:
        raise ErroCaptura("A área a capturar está vazia (janela minimizada?).")
    largura, altura = tamanho_reduzido(area[2], area[3])
    pixels = _reduzir(_copiar_x11(area), largura, altura)
    descricao += f" ({area[2]}x{area[3]}, {len(lista)} monitor(es) no PC)"
    return Captura(codificar_png(pixels), largura, altura, descricao)


def _capturar_wayland(alvo, monitor, tamanho_reduzido, codificar_png, Captura, ErroCaptura):
    imagem, ferramenta = _print_wayland()
    lista = _monitores_qt()
    descricao = "a tela inteira"
    if alvo == "janela":
        descricao = "a tela inteira (em Wayland não dá para pegar só a janela ativa)"
    elif alvo == "monitor" and len(lista) > 1:
        if not 1 <= monitor <= len(lista):
            raise ErroCaptura(f"O monitor {monitor} não existe; há {len(lista)} monitor(es).")
        esquerda, topo = min(r[0] for r in lista), min(r[1] for r in lista)
        direita = max(r[0] + r[2] for r in lista)
        baixo = max(r[1] + r[3] for r in lista)
        escala_x = imagem.width / max(1, direita - esquerda)
        escala_y = imagem.height / max(1, baixo - topo)
        x, y, w, h = lista[monitor - 1]
        caixa = (
            round((x - esquerda) * escala_x), round((y - topo) * escala_y),
            round((x - esquerda + w) * escala_x), round((y - topo + h) * escala_y),
        )
        imagem = imagem.crop(caixa)
        descricao = "monitor principal" if monitor == 1 else f"monitor {monitor}"
    elif alvo == "todos" and len(lista) > 1:
        descricao = f"todos os {len(lista)} monitores"
    largura_real, altura_real = imagem.size
    largura, altura = tamanho_reduzido(largura_real, altura_real)
    pixels = _reduzir(imagem, largura, altura)
    descricao += f" ({largura_real}x{altura_real}, por {ferramenta})"
    return Captura(codificar_png(pixels), largura, altura, descricao)
