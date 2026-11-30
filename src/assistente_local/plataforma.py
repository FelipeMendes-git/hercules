"""O que muda entre Windows e Linux: abrir arquivos, copiar texto, abrir um terminal...

No Windows o resto do app usa as APIs do próprio sistema; no Linux estas funções usam as
ferramentas padrão do desktop (xdg-open, wl-copy/xclip, o emulador de terminal instalado).
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger(__name__)

WINDOWS = sys.platform == "win32"
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"

NOME_SISTEMA = "Windows" if WINDOWS else "macOS" if MAC else "Linux"


def wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"


def primeiro(*programas: str) -> str | None:
    """O caminho do primeiro programa da lista que existe no PATH."""
    for programa in programas:
        caminho = shutil.which(programa)
        if caminho:
            return caminho
    return None


def _soltar(argumentos: list[str]) -> bool:
    """Abre um programa sem esperar por ele (e sem herdar a saída do app)."""
    try:
        subprocess.Popen(
            argumentos,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError as erro:
        log.warning("Não consegui abrir %s: %s", argumentos[0], erro)
        return False


# ---------------------------------------------------------------------- abrir
def abrir(caminho: str) -> bool:
    """Abre um arquivo ou pasta com o programa padrão do sistema."""
    if WINDOWS:
        os.startfile(caminho)  # noqa: S606
        return True
    programa = primeiro("xdg-open", "gio", "open")
    if not programa:
        return False
    if programa.endswith("gio"):
        return _soltar([programa, "open", caminho])
    return _soltar([programa, caminho])


def mostrar_na_pasta(caminho: str) -> bool:
    """Abre o gerenciador de arquivos com o arquivo selecionado (ou só a pasta, se não der)."""
    caminho = os.path.normpath(os.path.abspath(caminho))
    if os.path.isdir(caminho):
        return abrir(caminho)
    if WINDOWS:
        return _soltar(["explorer", f"/select,{caminho}"])
    # Nautilus, Dolphin, Nemo, Thunar... respondem pela interface padrão FileManager1 do D-Bus.
    uri = "file://" + quote(caminho)
    gdbus = primeiro("gdbus")
    if gdbus:
        try:
            resultado = subprocess.run(
                [
                    gdbus, "call", "--session",
                    "--dest", "org.freedesktop.FileManager1",
                    "--object-path", "/org/freedesktop/FileManager1",
                    "--method", "org.freedesktop.FileManager1.ShowItems",
                    f"['{uri}']", "",
                ],
                capture_output=True,
                timeout=5,
            )
            if resultado.returncode == 0:
                return True
        except Exception as erro:  # sem D-Bus de sessão, por exemplo
            log.debug("FileManager1 indisponível: %s", erro)
    return abrir(os.path.dirname(caminho))


def abrir_editor_de_texto(caminho: str) -> bool:
    """Abre um arquivo de texto num editor (para arquivos sem programa associado)."""
    if WINDOWS:
        return _soltar(["notepad.exe", caminho])
    editor = primeiro("gnome-text-editor", "gedit", "kate", "kwrite", "mousepad", "xed", "pluma", "code")
    if editor:
        return _soltar([editor, caminho])
    return abrir(caminho)


# ---------------------------------------------------------------------- área de transferência
def copiar(texto: str) -> bool:
    """Copia texto sem depender da interface (o modo terminal usa isto)."""
    if WINDOWS:
        import win32clipboard

        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(texto, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return True
    opcoes: list[list[str]] = []
    if wayland() and shutil.which("wl-copy"):
        opcoes.append(["wl-copy"])
    if shutil.which("xclip"):
        opcoes.append(["xclip", "-selection", "clipboard"])
    if shutil.which("xsel"):
        opcoes.append(["xsel", "--clipboard", "--input"])
    if shutil.which("wl-copy") and ["wl-copy"] not in opcoes:
        opcoes.append(["wl-copy"])
    for comando in opcoes:
        try:
            subprocess.run(comando, input=texto.encode("utf-8"), timeout=5, check=True)
            return True
        except Exception as erro:
            log.debug("%s falhou: %s", comando[0], erro)
    raise RuntimeError("instale o wl-clipboard (Wayland) ou o xclip (X11) para copiar pelo terminal")


# ---------------------------------------------------------------------- terminal
def abrir_terminal(titulo: str, comando: list[str]) -> bool:
    """Abre uma janela de terminal rodando ``comando`` (e que fica aberta no fim)."""
    if WINDOWS:
        subprocess.Popen(
            ["cmd.exe", "/c", "start", titulo, "cmd.exe", "/k", *comando],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    linha = shlex.join(comando) + '; echo; read -r -p "Pode fechar esta janela (Enter)." _'
    shell = ["bash", "-lc", linha]
    preferido = os.environ.get("TERMINAL")
    candidatos = [preferido] if preferido else []
    candidatos += [
        "x-terminal-emulator", "gnome-terminal", "kgx", "ptyxis", "konsole", "xfce4-terminal",
        "tilix", "mate-terminal", "lxterminal", "alacritty", "kitty", "wezterm", "foot", "xterm",
    ]
    for nome in candidatos:
        programa = shutil.which(nome) if nome else None
        if not programa:
            continue
        base = Path(programa).name
        if base in ("gnome-terminal", "ptyxis"):
            argumentos = [programa, f"--title={titulo}", "--", *shell]
        elif base == "kgx":
            argumentos = [programa, f"--title={titulo}", "-e", shlex.join(shell)]
        elif base in ("xfce4-terminal", "mate-terminal"):
            argumentos = [programa, f"--title={titulo}", "-x", *shell]
        elif base == "wezterm":
            argumentos = [programa, "start", "--", *shell]
        elif base in ("kitty", "foot"):
            argumentos = [programa, *shell]
        else:  # konsole, tilix, lxterminal, alacritty, xterm, x-terminal-emulator
            argumentos = [programa, "-e", *shell]
        if _soltar(argumentos):
            return True
    log.warning("Não achei um emulador de terminal para abrir: %s", shlex.join(comando))
    return False


# ---------------------------------------------------------------------- processo
def prioridade_baixa() -> None:
    """Deixa o processo com prioridade menor (os filhos, como o Claude Code, herdam)."""
    if WINDOWS:
        import win32api
        import win32process

        win32process.SetPriorityClass(win32api.GetCurrentProcess(), win32process.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        os.nice(5)


def devolver_memoria() -> None:
    """Devolve ao sistema a memória que sobrou depois de descarregar modelos."""
    if WINDOWS:
        import win32api
        import win32process

        win32process.SetProcessWorkingSetSize(win32api.GetCurrentProcess(), -1, -1)
    elif LINUX:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)


def pasta_runtime() -> Path:
    """Pasta para arquivos de trava e afins (some quando o usuário sai da sessão)."""
    valor = os.environ.get("XDG_RUNTIME_DIR")
    if valor and Path(valor).is_dir():
        return Path(valor)
    pasta = Path(os.environ.get("TMPDIR", "/tmp")) / f"assistente-local-{os.getuid()}"
    pasta.mkdir(mode=0o700, parents=True, exist_ok=True)
    return pasta
