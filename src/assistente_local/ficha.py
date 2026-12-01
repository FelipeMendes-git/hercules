"""A ficha de uma linha: o resumo do que importa, guardado pelo app, que sobrevive à conversa com o Claude.

A conversa dentro de uma linha é descartável: antes de encher (e custar caro), o app pede à própria sessão um
resumo, fecha a sessão e abre outra que começa só com a ficha. A ficha é atualizada de graça a cada turno (o
pedido, os arquivos mexidos, o começo da resposta) e, na renovação, ganha o resumo de qualidade do Claude.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

from . import caminhos

log = logging.getLogger(__name__)

MAX_ARQUIVOS = 25
MAX_RESPOSTA = 600
MAX_ITENS = 12

PROMPT_FICHA = (
    "(Pedido do app, não do usuário.) Esta conversa vai ser renovada para ficar mais leve. Escreva um resumo "
    "curto, em português, de até 200 palavras, com exatamente estas quatro seções, nesta ordem:\n"
    "## Objetivo\n(o que estamos tentando fazer neste projeto agora)\n"
    "## Decisões tomadas\n(lista com hífens: escolhas e o motivo, em uma linha cada)\n"
    "## Arquivos importantes\n(lista com hífens: caminhos e para que servem)\n"
    "## Pendências\n(lista com hífens: o que falta fazer ou perguntar)\n"
    "Não use ferramentas, não altere nada e não escreva a linha <falar>."
)


@dataclass
class Ficha:
    chave: str = ""
    projeto: str = ""
    caminho: str = ""
    objetivo: str = ""
    decisoes: list[str] = field(default_factory=list)
    arquivos: list[str] = field(default_factory=list)  # tocados, o mais recente primeiro
    pendencias: list[str] = field(default_factory=list)
    ultimo_pedido: str = ""
    ultima_resposta: str = ""
    geracao: int = 0  # quantas renovações a linha já teve
    atualizada: str = ""
    registrada_ate: str = ""  # até quando a memória externa (Fase 6) já guardou o que há nesta ficha
    alterada: bool = False  # houve trabalho que mexe em arquivos desde o último registro


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _nome_de_arquivo(chave: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", re.split(r"[/\\]", chave.rstrip("/\\"))[-1] or "linha")[:40]
    return f"{base}-{hashlib.sha1(chave.encode('utf-8')).hexdigest()[:10]}.json"  # hash() muda a cada execução


class RepositorioDeFichas:
    """Uma ficha por linha em ``dados/fichas/``, gravada sem risco de ficar pela metade."""

    def __init__(self, pasta: Path | None = None) -> None:
        self.pasta = pasta or (caminhos.pasta_dados() / "fichas")

    def _arquivo(self, chave: str) -> Path:
        return self.pasta / _nome_de_arquivo(chave)

    def ler(self, chave: str, projeto: str = "", caminho: str = "") -> Ficha:
        try:
            arquivo = self._arquivo(chave)
            if arquivo.is_file():
                dados = json.loads(arquivo.read_text(encoding="utf-8"))
                if isinstance(dados, dict):
                    nomes = {f.name for f in fields(Ficha)}
                    ficha = Ficha(**{k: v for k, v in dados.items() if k in nomes})
                    ficha.chave = chave
                    return ficha
        except (OSError, ValueError, TypeError) as erro:
            log.warning("Não consegui ler a ficha de %s: %s", chave, erro)
        return Ficha(chave=chave, projeto=projeto, caminho=caminho)

    def salvar(self, ficha: Ficha) -> None:
        try:
            self.pasta.mkdir(parents=True, exist_ok=True)
            arquivo = self._arquivo(ficha.chave)
            temporario = arquivo.with_suffix(".tmp")
            temporario.write_text(json.dumps(asdict(ficha), ensure_ascii=False, indent=1), encoding="utf-8")
            temporario.replace(arquivo)
        except OSError as erro:
            log.warning("Não consegui salvar a ficha de %s: %s", ficha.chave, erro)

    def apagar(self, chave: str) -> None:
        try:
            self._arquivo(chave).unlink(missing_ok=True)
        except OSError:
            pass


def atualizar_mecanica(ficha: Ficha, pedido: str, editados: list[str], resposta_visivel: str, mexeu: bool) -> Ficha:
    """A atualização barata de cada turno: sem chamar o Claude, nunca levanta erro."""
    try:
        pedido = " ".join((pedido or "").split())
        if pedido:
            ficha.ultimo_pedido = pedido[:400]
            if not ficha.objetivo:
                ficha.objetivo = pedido[:200]
        for caminho in editados:
            if caminho in ficha.arquivos:
                ficha.arquivos.remove(caminho)
            ficha.arquivos.insert(0, caminho)
        del ficha.arquivos[MAX_ARQUIVOS:]
        if resposta_visivel:
            ficha.ultima_resposta = " ".join(resposta_visivel.split())[:MAX_RESPOSTA]
        if mexeu or editados:
            ficha.alterada = True
        ficha.atualizada = agora()
    except Exception:  # noqa: BLE001
        log.debug("Falha na atualização mecânica da ficha", exc_info=True)
    return ficha


_SECOES = {
    "objetivo": "objetivo",
    "decisoes tomadas": "decisoes",
    "decisoes": "decisoes",
    "arquivos importantes": "arquivos",
    "arquivos": "arquivos",
    "pendencias": "pendencias",
}


def _sem_acento(texto: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).lower()


def _itens(linhas: list[str]) -> list[str]:
    itens = []
    for linha in linhas:
        limpo = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", linha).strip()
        if limpo:
            itens.append(limpo[:300])
    return itens[:MAX_ITENS]


def mesclar_resumo_do_claude(ficha: Ficha, texto: str) -> Ficha:
    """Lê as quatro seções que o Claude devolveu. Se o formato vier torto, guarda o texto cru no objetivo."""
    secoes: dict[str, list[str]] = {}
    atual = ""
    for linha in (texto or "").splitlines():
        titulo = re.match(r"^\s*#{1,4}\s*(.+?)\s*:?\s*$", linha)
        if titulo:
            atual = _SECOES.get(_sem_acento(titulo.group(1)).strip(), "")
            if atual:
                secoes.setdefault(atual, [])
            continue
        if atual:
            secoes[atual].append(linha)
    if not secoes:
        bruto = " ".join((texto or "").split())
        if bruto:
            ficha.objetivo = bruto[:600]
    else:
        objetivo = " ".join(" ".join(secoes.get("objetivo", [])).split())
        if objetivo:
            ficha.objetivo = objetivo[:600]
        if secoes.get("decisoes"):
            ficha.decisoes = _itens(secoes["decisoes"])
        if secoes.get("pendencias"):
            ficha.pendencias = _itens(secoes["pendencias"])
        if secoes.get("arquivos"):
            vindos = _itens(secoes["arquivos"])
            ficha.arquivos = list(dict.fromkeys([*vindos, *ficha.arquivos]))[:MAX_ARQUIVOS]
    ficha.atualizada = agora()
    return ficha


def renderizar_para_prompt(ficha: Ficha, limite: int = 4500) -> str:
    """O texto que abre uma conversa renovada: compacto (uns 1.000 tokens no máximo)."""
    partes = [
        "(Contexto herdado, do app: esta é uma conversa nova do mesmo projeto. Abaixo está o resumo do que já foi "
        "feito na conversa anterior. Confie nele, mas confira os arquivos antes de depender de detalhes. Não "
        "comente este resumo com o usuário: continue o trabalho normalmente.)",
        f"Projeto: {ficha.projeto or os.path.basename(ficha.caminho)}",
    ]
    if ficha.objetivo:
        partes.append(f"Objetivo: {ficha.objetivo}")
    if ficha.decisoes:
        partes.append("Decisões tomadas:\n" + "\n".join(f"- {d}" for d in ficha.decisoes))
    if ficha.arquivos:
        partes.append("Arquivos importantes (mais recentes primeiro):\n" + "\n".join(f"- {a}" for a in ficha.arquivos[:15]))
    if ficha.pendencias:
        partes.append("Pendências:\n" + "\n".join(f"- {p}" for p in ficha.pendencias))
    if ficha.ultimo_pedido:
        partes.append(f"Último pedido do usuário: {ficha.ultimo_pedido}")
    if ficha.ultima_resposta:
        partes.append(f"Última resposta sua (começo): {ficha.ultima_resposta}")
    texto = "\n\n".join(partes)
    if len(texto) > limite:
        texto = texto[: limite - 1].rstrip() + "…"
    return texto
