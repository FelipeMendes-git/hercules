"""Memória externa: o agente de uma linha chama uma skill do usuário (ex.: "segundo-cerebro") para registrar o contexto.

O app não sabe como o cofre de notas é organizado: só diz à skill de qual projeto é a conversa e por que o registro
está acontecendo. Onde guardar (o hub do projeto, o registro global...) é decisão da própria skill.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

INSTRUCAO_PADRAO = (
    '(Pedido do app, não do usuário.) Use a skill "{skill}" para registrar o contexto desta conversa do projeto '
    '"{projeto}" ({caminho}). Motivo: {motivo}. Siga as regras da própria skill para decidir onde guardar (por '
    "exemplo, projeto com documentação própria ou registro global). Registre só o que for durável e ainda não "
    "estiver registrado. Não faça mais nada além do registro. Responda em uma linha: \"registrado: <destino>\" ou "
    '"nada a registrar".'
)

_MOTIVOS = {
    "tamanho": "a conversa ficou grande e vai ser renovada",
    "inativa": "o projeto ficou parado e a conversa vai ser renovada",
    "manual": "o usuário pediu para registrar agora",
    "fechar_app": "o app está sendo fechado",
    "linha_inativa": "o projeto ficou parado há um tempo",
}

# Que valores de `memoria_externa.quando` liberam cada motivo.
_PORTA = {"tamanho": "renovar", "inativa": "renovar", "fechar_app": "fechar_app", "linha_inativa": "linha_inativa"}

# Ferramentas que o registro pode usar sem perguntar, desde que dentro do projeto ou da pasta extra do cofre.
FERRAMENTAS_DE_ARQUIVO = frozenset(
    {"Read", "Glob", "Grep", "LS", "Write", "Edit", "MultiEdit", "NotebookEdit", "NotebookRead"}
)
_CHAVES_DE_CAMINHO = ("file_path", "notebook_path", "path")


@dataclass
class ResultadoRegistro:
    ok: bool
    destino: str = ""
    nada: bool = False  # a skill achou que não havia nada novo
    erro: str = ""


def libera_o_motivo(quando: Iterable[str], motivo: str) -> bool:
    """Este momento está entre os que o usuário escolheu? O pedido manual sempre vale."""
    if motivo == "manual":
        return True
    return _PORTA.get(motivo, motivo) in set(quando)


def montar_instrucao(cfg: Any, projeto: str, caminho: str, motivo: str) -> str:
    modelo = (cfg.instrucao or "").strip() or INSTRUCAO_PADRAO
    valores = {
        "skill": cfg.skill.strip(),
        "projeto": projeto,
        "caminho": caminho,
        "motivo": _MOTIVOS.get(motivo, motivo),
    }
    try:
        return modelo.format(**valores)
    except (KeyError, IndexError, ValueError):  # texto personalizado com chaves soltas: usa como está
        return modelo


def interpretar_resposta(texto: str) -> ResultadoRegistro:
    """Lê a linha final da skill: "registrado: <destino>" ou "nada a registrar". Tolerante ao jeito de escrever."""
    linhas = [l.strip() for l in (texto or "").splitlines() if l.strip()]
    for linha in reversed(linhas):
        corpo = re.sub(r"^[\W_]+|[\W_]+$", "", linha.lower())
        if re.search(r"nada (?:novo |mais )?(?:a|para) registrar|nada (?:novo|a guardar)|sem novidades", corpo):
            return ResultadoRegistro(True, nada=True)
        achado = re.match(r"^\W*registrad[oa]s?\b[\s:\-—]*(?:em\b\s*)?(.*)$", linha, re.IGNORECASE)
        if achado:
            return ResultadoRegistro(True, destino=achado.group(1).strip(" .\"'`*_"))
    if not linhas:
        return ResultadoRegistro(False, erro="a skill não respondeu")
    return ResultadoRegistro(False, erro="resposta inesperada da skill")


def _nome_da_skill(arquivo: Path) -> str:
    try:
        with open(arquivo, encoding="utf-8", errors="ignore") as leitura:
            primeiras = [leitura.readline() for _ in range(15)]
    except OSError:
        return arquivo.parent.name
    if primeiras and primeiras[0].strip() == "---":
        for linha in primeiras[1:]:
            if linha.strip() == "---":
                break
            achado = re.match(r"^name:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", linha)
            if achado:
                return achado.group(1).strip()
    return arquivo.parent.name


def achar_skills(projetos: Iterable[str] = (), home: Path | None = None, limite: int = 600) -> dict[str, Path]:
    """As skills que o Claude Code enxerga: nome → SKILL.md. Procura nas pastas de sempre; nunca levanta erro."""
    home = home or Path.home()
    padroes: list[tuple[Path, str]] = [
        (home / ".claude" / "skills", "*/SKILL.md"),
        (home / ".claude" / "skills" / "synced", "*/*/SKILL.md"),
        (home / ".claude" / "plugins", "**/skills/*/SKILL.md"),
    ]
    padroes += [(Path(p) / ".claude" / "skills", "*/SKILL.md") for p in projetos if p]
    achadas: dict[str, Path] = {}
    for base, padrao in padroes:
        try:
            if not base.is_dir():
                continue
            for arquivo in base.glob(padrao):
                if len(achadas) >= limite:
                    return achadas
                achadas.setdefault(_nome_da_skill(arquivo), arquivo)
        except OSError:
            continue
    return achadas


def _dentro(caminho: str, raizes: Iterable[str]) -> bool:
    try:
        alvo = os.path.normcase(os.path.realpath(caminho))
        for raiz in raizes:
            base = os.path.normcase(os.path.realpath(raiz))
            if alvo == base or alvo.startswith(base.rstrip("/\\") + os.sep):
                return True
    except (OSError, ValueError):
        pass
    return False


def permitido_no_registro(ferramenta: str, entrada: dict, raizes: Iterable[str], skill: str) -> bool:
    """O registro pode usar esta ferramenta sem perguntar? Só arquivos dentro das pastas dadas e a própria skill.

    Nunca libera comandos de terminal nem acesso à internet: se a skill precisar (por exemplo, para dar commit
    no cofre), vira uma pergunta normal ao usuário.
    """
    raizes = [r for r in raizes if r]
    if ferramenta == "Skill":
        nome = skill.strip().lower()
        valores = [str(v).strip().lower() for v in (entrada or {}).values() if isinstance(v, str)]
        return bool(nome) and any(v == nome or v.endswith(":" + nome) for v in valores)
    if ferramenta not in FERRAMENTAS_DE_ARQUIVO or not raizes:
        return False
    caminhos = [str(entrada[c]) for c in _CHAVES_DE_CAMINHO if entrada.get(c)]
    if not caminhos:
        return ferramenta in {"Glob", "Grep", "LS"}  # sem pasta explícita: busca onde a sessão está (o projeto)
    return all(_dentro(c, raizes) for c in caminhos)


async def registrar(ponte: Any, cfg: Any, projeto: str, caminho: str, motivo: str, raizes: list[str]) -> ResultadoRegistro:
    """Manda o agente da linha usar a skill. Nunca levanta erro e nunca passa de `espera_max_s`."""
    texto = montar_instrucao(cfg, projeto, caminho, motivo)
    try:
        resposta, fim = await asyncio.wait_for(
            ponte.perguntar_interno(texto, pastas_permitidas=raizes, skill=cfg.skill, rotulo="memória externa"),
            float(cfg.espera_max_s),
        )
    except asyncio.TimeoutError:
        try:
            await ponte.interromper()
        except Exception:  # noqa: BLE001
            pass
        return ResultadoRegistro(False, erro=f"demorou mais de {int(cfg.espera_max_s)} s")
    except Exception as erro:  # noqa: BLE001
        log.warning("Falha ao registrar na memória externa: %s", erro)
        return ResultadoRegistro(False, erro=str(erro) or "falha no registro")
    if fim is not None and getattr(fim, "erro", ""):
        return ResultadoRegistro(False, erro=str(fim.erro))
    return interpretar_resposta(resposta)
