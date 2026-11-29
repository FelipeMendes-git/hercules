#!/usr/bin/env bash
# Instala o Hércules nesta pasta (Linux): pacotes do sistema, ambiente Python, dependências,
# pasta de dados e atalho no menu de aplicativos.
#
# Uso:  bash scripts/instalar.sh            (pergunta antes de usar o sudo)
#       bash scripts/instalar.sh --sem-sudo (pula os pacotes do sistema)
set -euo pipefail

raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$raiz"

sem_sudo=0
for arg in "$@"; do
    case "$arg" in
        --sem-sudo) sem_sudo=1 ;;
        *) echo "Opção desconhecida: $arg"; exit 2 ;;
    esac
done

titulo() { printf '\n\033[1m== %s\033[0m\n' "$1"; }
aviso() { printf '\033[33m! %s\033[0m\n' "$1"; }

# ---------------------------------------------------------------- pacotes do sistema
titulo "Pacotes do sistema"
# portaudio: microfone e alto-falante (sounddevice) | libxcb-cursor: janela do Qt no X11/XWayland
# espeak-ng: voz de reserva | playerctl: comandos de música | wl-clipboard/xclip: copiar pelo terminal
# x11-utils: print só da janela ativa (X11) | gnome-screenshot/grim: print da tela no Wayland
if command -v apt-get >/dev/null; then
    gerenciador="apt"
    pacotes=(python3 python3-venv python3-dev libportaudio2 libxcb-cursor0 libxkbcommon-x11-0 libegl1
             espeak-ng playerctl wl-clipboard xclip x11-utils)
    if [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
        case "${XDG_CURRENT_DESKTOP:-}" in
            *GNOME*|*Unity*|*ubuntu*) pacotes+=(gnome-screenshot) ;;
            *KDE*) pacotes+=(kde-spectacle) ;;
            *) pacotes+=(grim) ;;
        esac
    fi
    faltando=()
    for p in "${pacotes[@]}"; do
        dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || faltando+=("$p")
    done
    instalar_cmd=(sudo apt-get install -y)
elif command -v dnf >/dev/null; then
    gerenciador="dnf"
    faltando=(python3 python3-devel portaudio xcb-util-cursor libxkbcommon-x11 espeak-ng playerctl
              wl-clipboard xclip xorg-x11-utils)
    instalar_cmd=(sudo dnf install -y)
elif command -v pacman >/dev/null; then
    gerenciador="pacman"
    faltando=(python portaudio xcb-util-cursor libxkbcommon-x11 espeak-ng playerctl wl-clipboard xclip
              xorg-xprop xorg-xwininfo)
    instalar_cmd=(sudo pacman -S --needed --noconfirm)
else
    gerenciador=""
    faltando=()
    aviso "Não reconheci o gerenciador de pacotes. Instale à mão: portaudio, libxcb-cursor, espeak-ng, playerctl, xclip."
fi

if [[ ${#faltando[@]} -gt 0 && $sem_sudo -eq 0 ]]; then
    echo "Faltam (${gerenciador}): ${faltando[*]}"
    read -r -p "Instalar agora com sudo? [S/n] " resposta
    if [[ ! "$resposta" =~ ^[Nn] ]]; then
        [[ "$gerenciador" == "apt" ]] && sudo apt-get update -qq
        "${instalar_cmd[@]}" "${faltando[@]}" || aviso "Alguns pacotes não instalaram; o app tenta seguir sem eles."
    fi
elif [[ ${#faltando[@]} -gt 0 ]]; then
    aviso "Pulando pacotes do sistema. Faltam: ${faltando[*]}"
else
    echo "Tudo certo."
fi

# ---------------------------------------------------------------- Python
titulo "Python"
python=""
usar_uv=0
# 3.12 é a versão do autor; as bibliotecas de voz e o Qt ainda não têm pacotes para 3.14+.
for candidato in python3.12 python3.13 python3.11; do
    if command -v "$candidato" >/dev/null; then
        python="$(command -v "$candidato")"
        break
    fi
done
if [[ -z "$python" ]]; then
    if command -v uv >/dev/null || [[ -x "$HOME/.local/bin/uv" ]]; then
        export PATH="$HOME/.local/bin:$PATH"
        uv python install 3.12
        python="$(uv python find 3.12)"
        usar_uv=1
    else
        echo "Preciso do Python 3.11 a 3.13 (ex.: sudo apt install python3.12 python3.12-venv)"
        echo "ou do uv (https://docs.astral.sh/uv/), que baixa o Python 3.12 sozinho."
        exit 1
    fi
fi
echo "Usando $("$python" --version) em $python"

if [[ ! -x ".venv/bin/python" ]]; then
    echo "Criando o ambiente Python..."
    if [[ $usar_uv -eq 1 ]]; then
        uv venv --python 3.12 --seed .venv
    else
        "$python" -m venv .venv
    fi || {
        echo "Não consegui criar o ambiente. No Ubuntu/Debian: sudo apt install python3-venv"
        exit 1
    }
fi

titulo "Dependências (alguns minutos na primeira vez)"
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"

if command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then
    titulo "Placa NVIDIA encontrada: bibliotecas CUDA para o Whisper"
    nvidia-smi -L || true
    .venv/bin/python -m pip install -e ".[gpu]" || aviso "Não instalei as bibliotecas CUDA; o reconhecimento vai usar o processador."
else
    echo "Sem placa NVIDIA (ou sem driver): o reconhecimento vai usar o processador."
fi

# ---------------------------------------------------------------- dados e atalho
# Modo portátil: configuração, modelos e conversas ficam em ./dados
mkdir -p dados

titulo "Atalho no menu de aplicativos"
bash "$raiz/scripts/criar_atalho.sh" || aviso "Não consegui criar o atalho (o app funciona mesmo assim)."

# ---------------------------------------------------------------- Claude Code
titulo "Claude Code"
if command -v claude >/dev/null || [[ -x "$HOME/.local/bin/claude" ]]; then
    claude_bin="$(command -v claude || echo "$HOME/.local/bin/claude")"
    echo "Encontrado: $("$claude_bin" --version 2>/dev/null || echo "$claude_bin")"
    echo "Se ainda não entrou, rode:  $claude_bin auth login --claudeai"
else
    echo "O app usa o Claude Code que vem dentro do SDK. Para ter o seu (e atualizar sozinho):"
    echo "    curl -fsSL https://claude.ai/install.sh | bash"
    echo "Depois entre com:  claude auth login --claudeai"
fi

echo
echo "Pronto. Abra o Hércules pelo menu de aplicativos ou com:  bash scripts/iniciar.sh"
echo "- Para ver tudo no terminal:  .venv/bin/hercules-console"
echo "- Para testar cada peça:       .venv/bin/python scripts/diagnostico.py"
echo "- Os modelos de voz e reconhecimento são baixados na primeira vez que o app abrir."
