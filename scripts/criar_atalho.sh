#!/usr/bin/env bash
# Cria o atalho do Hércules no menu de aplicativos (e na Área de Trabalho, se ela existir).
set -euo pipefail
raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exe="$raiz/.venv/bin/hercules"
if [[ ! -x "$exe" ]]; then
    echo "O ambiente ainda não foi instalado. Rode:  bash scripts/instalar.sh"
    exit 1
fi
icone="$raiz/recursos/icone.png"
if [[ ! -f "$icone" || "$raiz/scripts/gerar_icone.py" -nt "$icone" || "$raiz/src/assistente_local/interface/orbe.py" -nt "$icone" ]]; then
    "$raiz/.venv/bin/python" "$raiz/scripts/gerar_icone.py" >/dev/null || true
fi

# Ícone no tema hicolor: o desktop guarda em cache os ícones por caminho, mas atualiza os do tema.
tema="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"
if [[ -f "$icone" ]]; then
    install -Dm644 "$icone" "$tema/256x256/apps/hercules.png"
    touch "$tema"
    command -v gtk-update-icon-cache >/dev/null && { gtk-update-icon-cache -f -t "$tema" >/dev/null 2>&1 || true; }
fi

conteudo="[Desktop Entry]
Type=Application
Name=Hércules
Comment=Assistente de voz para o Claude Code
Exec=\"$exe\"
Path=$raiz
Icon=hercules
Terminal=false
Categories=Utility;Development;
StartupWMClass=hercules
"

aplicativos="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$aplicativos"
printf '%s' "$conteudo" > "$aplicativos/hercules.desktop"
chmod +x "$aplicativos/hercules.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database "$aplicativos" 2>/dev/null || true
echo "Atalho criado em $aplicativos"

area="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
if [[ -n "$area" && -d "$area" && "$area" != "$HOME" ]]; then
    printf '%s' "$conteudo" > "$area/hercules.desktop"
    chmod +x "$area/hercules.desktop"
    command -v gio >/dev/null && gio set "$area/hercules.desktop" metadata::trusted true 2>/dev/null || true
    echo "Atalho criado em $area"
fi
