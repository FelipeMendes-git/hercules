#!/usr/bin/env bash
# Abre o Hércules (Linux), solto do terminal.
raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$raiz" || exit 1
if [[ ! -x ".venv/bin/hercules" ]]; then
    echo "O ambiente ainda não foi instalado. Rode:  bash scripts/instalar.sh"
    exit 1
fi
nohup ".venv/bin/hercules" "$@" >/dev/null 2>&1 &
disown
