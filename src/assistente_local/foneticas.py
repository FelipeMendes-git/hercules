"""Comparar nomes pelo som, em português: "Creus" e "Kreux" são o mesmo nome falado.

O reconhecimento de voz escreve o que ouve, não o que está no projeto. Em vez de comparar letras, este módulo
reduz o texto a uma "chave fonética" (um jeito simplificado de escrever o som) e compara as chaves.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

# O "x" é traiçoeiro: som de "ch" (xícara), de "ks" (táxi), de "s" (próximo, ou no fim: "Kreux" falado "Kreus").
# Por isso uma palavra com "x" gera uma chave para cada leitura possível.
_LEITURAS_DO_X = ("X", "KS", "S")


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def _palavras(texto: str) -> list[str]:
    texto = (texto or "").lower().replace("ç", "s")  # antes de tirar o acento: o "ç" é som de "s"
    texto = _sem_acento(texto)
    return re.sub(r"[^a-z0-9]+", " ", texto).split()


def _simplificar(palavra: str, leitura_x: str) -> str:
    """O som de uma palavra, em letras maiúsculas (cada letra = um som)."""
    p = palavra
    # dígrafos e grupos, do mais longo para o mais curto
    for velho, novo in (
        ("sch", "X"), ("ch", "X"), ("sh", "X"), ("nh", "N"), ("lh", "L"), ("ph", "F"),
        ("ss", "S"), ("rr", "R"), ("th", "T"),
    ):
        p = p.replace(velho, novo)
    p = re.sub(r"qu([ei])", r"K\1", p)
    p = re.sub(r"gu([ei])", r"G\1", p)
    p = re.sub(r"sc([ei])", r"S\1", p)
    p = re.sub(r"xc([ei])", r"S\1", p)
    p = re.sub(r"c([ei])", r"S\1", p)
    p = p.replace("c", "K").replace("k", "K").replace("q", "K")
    p = re.sub(r"g([ei])", r"J\1", p)
    p = p.replace("j", "J")
    p = p.replace("z", "S").replace("y", "I").replace("w", "U").replace("h", "")
    p = p.replace("x", leitura_x)
    p = re.sub(r"n([bp])", r"M\1", p)  # "enbala" e "embala" soam igual
    p = p.upper()
    p = re.sub(r"(.)\1+", r"\1", p)  # letras dobradas viram uma
    if len(p) > 2:  # vogal final átona: o≈u, e≈i
        p = p[:-1] + {"O": "U", "E": "I"}.get(p[-1], p[-1])
    return p


def chave_fonetica(texto: str) -> list[str]:
    """Até três variantes da chave do texto (uma por leitura do "x"), sem espaços. Texto sem som → lista vazia."""
    palavras = _palavras(texto)
    if not palavras:
        return []
    tem_x = any("x" in p for p in palavras)
    chaves: list[str] = []
    for leitura in _LEITURAS_DO_X if tem_x else ("X",):
        chave = "".join(_simplificar(p, leitura) for p in palavras)
        if chave and chave not in chaves:
            chaves.append(chave)
    return chaves


def similaridade_fonetica(falado: str, nome: str) -> float:
    """0 a 1: quanto os dois textos soam parecidos (a melhor combinação das variantes de cada um)."""
    a, b = chave_fonetica(falado), chave_fonetica(nome)
    if not a or not b:
        return 0.0
    melhor = 0.0
    for ca in a:
        for cb in b:
            if ca == cb:
                return 1.0
            melhor = max(melhor, SequenceMatcher(None, ca, cb).ratio())
    return melhor
