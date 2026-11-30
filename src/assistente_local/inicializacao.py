"""Iniciar com o sistema.

- Windows: um valor na chave Run do usuário (aparece no Gerenciador de Tarefas, em
  "Aplicativos de inicialização", onde também dá para desligar).
- Linux: um arquivo ``.desktop`` em ``~/.config/autostart`` (o padrão do freedesktop, que o
  GNOME, o KDE, o XFCE e os outros desktops seguem; aparece em "Aplicativos de inicialização").
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from .marca import ID_APP, NOME_APP

_CHAVE_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def comando() -> str:
    """Comando que o sistema roda ao entrar: o app escondido na bandeja."""
    if sys.platform != "win32":
        executavel = Path(sys.prefix) / "bin" / "hercules"
        if executavel.is_file():
            return f"{shlex.quote(str(executavel))} --bandeja"
        return f"{shlex.quote(sys.executable)} -m assistente_local --bandeja"
    scripts = Path(sys.prefix) / "Scripts"
    executavel = scripts / "hercules.exe"
    if executavel.is_file():
        return f'"{executavel}" --bandeja'
    pythonw = scripts / "pythonw.exe"
    if not pythonw.is_file():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" -m assistente_local --bandeja'


# ---------------------------------------------------------------------- Linux
def _arquivo_autostart() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / f"{ID_APP}.desktop"


def _conteudo_desktop() -> str:
    from .caminhos import raiz_app

    icone = raiz_app() / "recursos" / "icone.png"
    linhas = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={NOME_APP}",
        "Comment=Assistente de voz para o Claude Code",
        f"Exec={comando()}",
        f"Path={raiz_app()}",
        "Terminal=false",
        "X-GNOME-Autostart-enabled=true",
        "X-GNOME-Autostart-Delay=5",
    ]
    if icone.is_file():
        linhas.append(f"Icon={icone}")
    return "\n".join(linhas) + "\n"


# ---------------------------------------------------------------------- API
def ativo() -> bool:
    if sys.platform != "win32":
        arquivo = _arquivo_autostart()
        if not arquivo.is_file():
            return False
        texto = arquivo.read_text(encoding="utf-8", errors="replace")
        return "Hidden=true" not in texto and "X-GNOME-Autostart-enabled=false" not in texto
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CHAVE_RUN) as chave:
            valor, _tipo = winreg.QueryValueEx(chave, ID_APP)
            return bool(valor)
    except OSError:
        return False


def definir(ativar: bool) -> None:
    """Liga ou desliga a inicialização com o sistema (só para o seu usuário)."""
    if sys.platform != "win32":
        arquivo = _arquivo_autostart()
        if ativar:
            arquivo.parent.mkdir(parents=True, exist_ok=True)
            arquivo.write_text(_conteudo_desktop(), encoding="utf-8")
        else:
            arquivo.unlink(missing_ok=True)
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CHAVE_RUN, 0, winreg.KEY_SET_VALUE) as chave:
        if ativar:
            winreg.SetValueEx(chave, ID_APP, 0, winreg.REG_SZ, comando())
        else:
            try:
                winreg.DeleteValue(chave, ID_APP)
            except FileNotFoundError:
                pass
