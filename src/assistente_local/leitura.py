"""Pedidos para ouvir de novo uma resposta que ficou guardada ("o que o Kreux respondeu?"). Resolvidos pelo app, sem Claude.

Só reconhece frases curtas e inequívocas; qualquer outra coisa segue para o Claude como um pedido normal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .ativacao import normalizar


@dataclass(frozen=True)
class PedidoDeLeitura:
    """`projeto`: o nome do projeto como foi falado (vazio quando é "todas as que chegaram")."""

    projeto: str = ""
    todas: bool = False
    ouvir_retidas: bool = False  # "sim, ouvir" depois do resumo ("Terminaram o X e o Y. Quer ouvir?")
    adiar_retidas: bool = False  # "não" / "depois": as respostas guardadas ficam para quando ele pedir
    so_se_tiver: bool = False  # "como está o X?": só vale se há algo guardado; senão a pergunta vai para o Claude


_PROJETO = r"(?P<nome>[a-z0-9 ]{2,40}?)"
_PADROES_DO_PROJETO = (  # (padrão, só vale se há algo guardado)
    (re.compile(rf"^(?:e |entao )?o que (?:o |a )?{_PROJETO} (?:respondeu|disse|falou|mandou|retornou)$"), False),
    (re.compile(rf"^(?:le|ler|repete|repita|fala|diz) (?:a )?(?:ultima )?resposta (?:do|da|de) {_PROJETO}$"), False),
    (re.compile(rf"^(?:tem|teve) (?:alguma )?(?:resposta|novidade|retorno) (?:do|da|de) {_PROJETO}$"), False),
    (re.compile(rf"^(?:o |a )?{_PROJETO} (?:ja )?(?:terminou|acabou|respondeu)(?: ou nao)?$"), True),
    (re.compile(rf"^(?:como |e )?(?:esta|ta|anda) (?:o |a )?{_PROJETO}$"), True),
)
_TODAS = frozenset(
    {
        "o que chegou", "o que chegou ai", "o que eu perdi", "o que perdi", "alguma resposta", "tem alguma resposta",
        "tem resposta", "tem novidade", "alguma novidade", "tem novidades", "o que ficou pendente",
        "o que respondeu", "quem respondeu", "o que ja terminou", "le as respostas", "ler as respostas",
        "me atualiza", "me atualize", "o que rolou", "o que aconteceu",
    }
)
_OUVIR = frozenset(
    {"ouvir", "pode ler", "le", "ler", "le ai", "pode ouvir", "quero ouvir", "me fala", "fala", "le tudo", "le todas",
     "sim", "pode", "pode sim", "quero", "claro", "manda", "manda ver", "uhum", "aham"}
)
_ADIAR = frozenset({"nao", "depois", "mais tarde", "agora nao", "deixa", "deixa pra depois", "nao precisa", "guarda"})


def interpretar_leitura(texto: str, ha_retidas: bool = False) -> PedidoDeLeitura | None:
    """O que o usuário pediu para ouvir de novo, ou None se a frase é outra coisa."""
    frase = normalizar(texto)
    if not frase or len(frase.split()) > 9:
        return None
    if ha_retidas and frase in _OUVIR:
        return PedidoDeLeitura(ouvir_retidas=True)
    if ha_retidas and frase in _ADIAR:
        return PedidoDeLeitura(adiar_retidas=True)
    if frase in _TODAS:
        return PedidoDeLeitura(todas=True)
    for padrao, so_se_tiver in _PADROES_DO_PROJETO:
        achado = padrao.match(frase)
        if achado:
            return PedidoDeLeitura(projeto=achado.group("nome").strip(), so_se_tiver=so_se_tiver)
    return None

_RENOVAR = re.compile(
    r"^(?:pode |quero que voce )?(?:renova|renove|limpa|limpe|reinicia|reinicie|zera|zere) (?:o |a )?(?:contexto|conversa)"
    rf"(?: (?:do|da|de) {_PROJETO})?$"
)


def interpretar_renovacao(texto: str) -> str | None:
    """"Renova o contexto" → "" (a conversa em foco); "renova o contexto do Kreux" → "kreux"; outra frase → None."""
    frase = normalizar(texto)
    if not frase or len(frase.split()) > 8:
        return None
    achado = _RENOVAR.match(frase)
    if not achado:
        return None
    return (achado.group("nome") or "").strip()

_MARCAR = re.compile(
    r"^((?:marca|marque|anota|anote)\s+(?:isso|esse momento|este momento|aqui|o momento|"
    r"(?:um |o )?(?:problema|erro|bug|lentidao|demora)))\b\s*(?:como\b)?\s*(.*)$"
)


def interpretar_marca(texto: str) -> str | None:
    """"Marca isso" → "" ; "anota um problema: demorou muito" → "demorou muito"; outra frase → None.

    Usado pelo modo diagnóstico para o usuário marcar momentos (a nota fica com a grafia que ele falou).
    """
    frase = normalizar(texto)
    if not frase or len(frase.split()) > 25:
        return None
    achado = _MARCAR.match(frase)
    if not achado:
        return None
    palavras_do_comeco = len(achado.group(1).split()) + (1 if re.search(r"\bcomo\b", frase[len(achado.group(1)):][:8]) else 0)
    originais = (texto or "").split()
    return " ".join(originais[palavras_do_comeco:]).strip(" ,.:;-—")
