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


def memoria_livre_gib() -> float | None:
    """Memória física livre, em GiB; None se não deu para saber (quem chama não deve bloquear por isso)."""
    try:
        if WINDOWS:
            import ctypes

            class _Memoria(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            estado = _Memoria()
            estado.dwLength = ctypes.sizeof(_Memoria)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(estado)):
                return None
            return estado.ullAvailPhys / 2**30
        if LINUX:
            for linha in Path("/proc/meminfo").read_text().splitlines():
                if linha.startswith("MemAvailable:"):
                    return int(linha.split()[1]) / 2**20  # kB -> GiB
    except Exception as erro:  # noqa: BLE001
        log.debug("Não consegui medir a memória livre: %s", erro)
    return None


def processos_descendentes() -> list[tuple[str, float]]:
    """Os processos abertos por este app (o Claude Code e o que ele roda): [(nome, MB de memória)]. Vazio se não souber."""
    try:
        if WINDOWS:
            return _descendentes_windows()
        if LINUX:
            return _descendentes_linux()
    except Exception as erro:  # noqa: BLE001
        log.debug("Não consegui listar os processos filhos: %s", erro)
    return []


def memoria_do_app_mb() -> float | None:
    """Memória física que este processo está usando, em MB."""
    try:
        if WINDOWS:
            return _memoria_do_processo_windows(os.getpid())
        if LINUX:
            return _memoria_do_processo_linux(os.getpid())
    except Exception:  # noqa: BLE001
        pass
    return None


def _memoria_do_processo_windows(pid: int) -> float | None:
    import ctypes
    from ctypes import wintypes

    class _Contadores(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel32.OpenProcess.restype = wintypes.HANDLE
    manipulador = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
    if not manipulador:
        manipulador = kernel32.OpenProcess(0x0400 | 0x0010, False, pid)  # QUERY_INFORMATION | VM_READ
    if not manipulador:
        return None
    try:
        contadores = _Contadores()
        contadores.cb = ctypes.sizeof(_Contadores)
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Contadores), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(manipulador, ctypes.byref(contadores), contadores.cb):
            return None
        return contadores.WorkingSetSize / 2**20
    finally:
        kernel32.CloseHandle(manipulador)


def _descendentes_windows() -> list[tuple[str, float]]:
    import ctypes
    from ctypes import wintypes

    class _Entrada(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    foto = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if foto in (None, wintypes.HANDLE(-1).value, -1):
        return []
    todos: dict[int, tuple[int, str]] = {}
    try:
        entrada = _Entrada()
        entrada.dwSize = ctypes.sizeof(_Entrada)
        ok = kernel32.Process32FirstW(foto, ctypes.byref(entrada))
        while ok:
            todos[entrada.th32ProcessID] = (entrada.th32ParentProcessID, entrada.szExeFile)
            ok = kernel32.Process32NextW(foto, ctypes.byref(entrada))
    finally:
        kernel32.CloseHandle(foto)
    return _so_os_descendentes(todos, _memoria_do_processo_windows)


def _memoria_do_processo_linux(pid: int) -> float | None:
    with open(f"/proc/{pid}/statm", encoding="ascii") as leitura:
        paginas = int(leitura.read().split()[1])
    return paginas * os.sysconf("SC_PAGE_SIZE") / 2**20


def _descendentes_linux() -> list[tuple[str, float]]:
    todos: dict[int, tuple[int, str]] = {}
    for pasta in Path("/proc").iterdir():
        if not pasta.name.isdigit():
            continue
        try:
            conteudo = (pasta / "stat").read_text()
            nome = conteudo[conteudo.index("(") + 1 : conteudo.rindex(")")]
            resto = conteudo[conteudo.rindex(")") + 2 :].split()
            todos[int(pasta.name)] = (int(resto[1]), nome)
        except (OSError, ValueError, IndexError):
            continue
    return _so_os_descendentes(todos, _memoria_do_processo_linux)


def _so_os_descendentes(todos: dict[int, tuple[int, str]], memoria) -> list[tuple[str, float]]:
    """Dos processos do sistema (pid → (pai, nome)), os que descendem deste app, com a memória de cada um."""
    meus = {os.getpid()}
    mudou = True
    while mudou:
        mudou = False
        for pid, (pai, _nome) in todos.items():
            if pai in meus and pid not in meus:
                meus.add(pid)
                mudou = True
    meus.discard(os.getpid())
    achados = []
    for pid in meus:
        try:
            mb = memoria(pid)
        except OSError:
            mb = None
        achados.append((todos[pid][1], mb or 0.0))
    return achados


def pasta_runtime() -> Path:
    """Pasta para arquivos de trava e afins (some quando o usuário sai da sessão)."""
    valor = os.environ.get("XDG_RUNTIME_DIR")
    if valor and Path(valor).is_dir():
        return Path(valor)
    pasta = Path(os.environ.get("TMPDIR", "/tmp")) / f"assistente-local-{os.getuid()}"
    pasta.mkdir(mode=0o700, parents=True, exist_ok=True)
    return pasta
