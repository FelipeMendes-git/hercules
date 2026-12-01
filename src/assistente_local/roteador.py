"""Decide para qual projeto (linha de trabalho) vai um pedido falado. Sem modelo, sem custo: só regras.

Ordem: 1) o pedido começa citando o projeto ("no projeto Kreux, ...") 2) o projeto é citado no meio da frase
("o login do kreux está quebrado") 3) o assunto combina com o de um projeto 4) sem pista: a linha em foco (ou a
geral). Quando ficou em dúvida, devolve os candidatos para o controlador perguntar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from .ativacao import normalizar
from .foneticas import similaridade_fonetica

NOME_AREA_LIVRE = "Área livre"

# Como as pessoas apontam um projeto antes do nome. Do mais longo para o mais curto ("no projeto" ganha de "no").
_MARCADORES = tuple(
    sorted(
        (
            "la no projeto", "la no", "la na", "volta pro projeto", "volta pro", "volta para o", "no projeto",
            "na pasta do projeto", "para o projeto", "pro projeto", "pra o projeto", "do projeto", "sobre o projeto",
            "no app", "no repositorio", "no", "na", "do", "da", "para o", "para a", "pro", "pra", "sobre o", "sobre a",
            "projeto", "app", "repositorio",
        ),
        key=lambda m: -len(m.split()),
    )
)
_PONTUACAO = " ,.;:!?-–—\"'"
# Respostas e continuações curtas: pertencem à conversa que está acontecendo, nunca a outro projeto por assunto.
_CONTINUACAO = frozenset(
    {"sim", "nao", "ok", "okay", "certo", "continua", "continue", "segue", "pode", "faz", "vai", "isso", "esse", "essa",
     "e", "entao", "agora", "tambem", "beleza", "valeu", "obrigado", "para", "pare", "espera", "deixa", "cancela",
     "repete", "de", "novo", "mais", "outra", "outro", "tenta", "tente", "denovo", "claro", "negativo", "afirmativo"}
)
_NOTA_MINIMA_ASSUNTO = 1.0  # uma palavra que só existe num projeto já vale (peso 1 x raridade >= 1)
_FOLGA_ASSUNTO = 1.35  # o melhor precisa ser pelo menos isto vezes o segundo
_BANDA_DE_DUVIDA = 0.12  # abaixo do limiar, até aqui: "parece, mas não tenho certeza"
_MARGEM_ENTRE_NOMES = 0.05


@dataclass
class Candidato:
    projeto: Any
    nota: float
    ouvido: str  # como o nome foi ouvido (para aprender a grafia se o usuário confirmar)
    texto: str  # o pedido já limpo, se este for o escolhido


@dataclass
class Decisao:
    projeto: Any | None
    texto: str
    motivo: str  # nome_dito | citado | assunto | foco | geral | duvida
    confianca: float = 1.0
    candidatos: list[Candidato] = field(default_factory=list)
    ouvido: str = ""


def _limpar(palavra: str) -> str:
    return palavra.strip(_PONTUACAO)


def _rotulos(projeto: Any, aprendidas: Sequence[str]) -> list[str]:
    return [r for r in (projeto.nome, *getattr(projeto, "apelidos", ()), *aprendidas) if r]


def nota_do_nome(falado: str, projeto: Any, aprendidas: Sequence[str] = ()) -> float:
    """O quanto o texto falado se parece com o nome do projeto (ou um apelido): 0 a 1, pelo som."""
    if len(normalizar(falado).replace(" ", "")) < 3:
        return 0.0
    return max((similaridade_fonetica(falado, r) for r in _rotulos(projeto, aprendidas)), default=0.0)


class Roteador:
    def __init__(
        self,
        cfg_linhas: Any,
        vocabulario: Any = None,
        aprendidas: Callable[[Any], Sequence[str]] | None = None,
    ) -> None:
        self.cfg = cfg_linhas
        self.vocabulario = vocabulario
        self._aprendidas = aprendidas or (lambda _projeto: ())

    # ------------------------------------------------------------------ nomes
    def _melhores(self, falado: str, projetos: Sequence[Any]) -> list[tuple[Any, float]]:
        notas = [(p, nota_do_nome(falado, p, self._aprendidas(p))) for p in projetos]
        return sorted(notas, key=lambda par: -par[1])

    def _achar_apos(self, palavras: list[str], inicio: int, projetos: Sequence[Any], exigir_virgula: bool = False):
        """O melhor nome nas 1 a 3 palavras que começam em `inicio`: (projeto, nota, n, ouvido, margem)."""
        limiar = float(self.cfg.similaridade_nome_minima)
        melhor = None
        for n in (1, 2, 3):
            if inicio + n > len(palavras):
                break
            trecho = palavras[inicio : inicio + n]
            if exigir_virgula and not palavras[inicio + n - 1].rstrip().endswith((",", ":", ";")):
                continue
            ouvido = " ".join(_limpar(p) for p in trecho).strip()
            if not ouvido:
                continue
            ranking = self._melhores(ouvido, projetos)
            if not ranking:
                continue
            (primeiro, nota), segundo = ranking[0], (ranking[1][1] if len(ranking) > 1 else 0.0)
            if nota >= limiar - _BANDA_DE_DUVIDA and (melhor is None or nota > melhor[1] + 1e-9):
                melhor = (primeiro, nota, n, ouvido, nota - segundo, ranking)
        return melhor

    # ------------------------------------------------------------------ decisão
    def rotear(self, texto: str, projetos: Iterable[Any], foco: Any | None, geral: Any | None) -> Decisao:
        texto = (texto or "").strip()
        candidatos_possiveis = [p for p in projetos if p.nome != NOME_AREA_LIVRE]
        padrao = foco if foco is not None else geral
        if not texto or not candidatos_possiveis:
            return Decisao(padrao, texto, "foco" if padrao is foco else "geral")
        palavras = texto.split()
        tokens = [normalizar(p) for p in palavras]
        limiar = float(self.cfg.similaridade_nome_minima)

        # só o nome do projeto ("Kreux.")
        if len(palavras) <= 3:
            achado = self._achar_apos(palavras, 0, candidatos_possiveis)
            if achado and achado[2] == len(palavras) and achado[1] >= limiar:
                return Decisao(achado[0], "", "nome_dito", achado[1], ouvido=achado[3])

        # 1 e 2) o projeto citado depois de um marcador ("no projeto X"), no começo ou no meio
        melhor_citacao = None  # (nota, -posicao, projeto, n, ouvido, margem, i, tamanho_marcador, ranking)
        for i in range(len(tokens)):
            for marcador in _MARCADORES:
                partes = marcador.split()
                if tokens[i : i + len(partes)] != partes:
                    continue
                achado = self._achar_apos(palavras, i + len(partes), candidatos_possiveis)
                if achado is None:
                    continue
                projeto, nota, n, ouvido, margem, ranking = achado
                chave = (nota, -i)
                if melhor_citacao is None or chave > melhor_citacao[:2]:
                    melhor_citacao = (nota, -i, projeto, n, ouvido, margem, i, len(partes), ranking)
                break  # o marcador mais longo desta posição já valeu
        # o nome logo no começo, seguido de vírgula ("Kreux, arruma o login")
        if melhor_citacao is None or melhor_citacao[6] != 0:
            achado = self._achar_apos(palavras, 0, candidatos_possiveis, exigir_virgula=True)
            if achado and achado[1] >= limiar + 0.08:
                projeto, nota, n, ouvido, margem, ranking = achado
                melhor_citacao = (nota, 0, projeto, n, ouvido, margem, 0, 0, ranking)

        if melhor_citacao is not None:
            nota, _pos, projeto, n, ouvido, margem, i, tam_marcador, ranking = melhor_citacao
            candidatos = [
                Candidato(p, s, ouvido, self._texto_sem_citacao(palavras, i, tam_marcador, n, p) if i == 0 else
                          self._texto_corrigido(palavras, i + tam_marcador, n, p))
                for p, s in ranking
                if s >= limiar - _BANDA_DE_DUVIDA
            ]
            segundo_perto = len(ranking) > 1 and ranking[1][1] >= limiar and margem < _MARGEM_ENTRE_NOMES
            if nota >= limiar and not segundo_perto:
                if i == 0:
                    resto = self._texto_sem_citacao(palavras, i, tam_marcador, n, projeto)
                    return Decisao(projeto, resto, "nome_dito", nota, candidatos, ouvido)
                corrigido = self._texto_corrigido(palavras, i + tam_marcador, n, projeto)
                return Decisao(projeto, corrigido, "citado", nota, candidatos, ouvido)
            return Decisao(None, texto, "duvida", nota, candidatos, ouvido)

        # 3) pelo assunto
        decisao = self._por_assunto(texto, tokens, candidatos_possiveis, padrao)
        if decisao is not None:
            return decisao

        # 4) sem pista
        if self.cfg.sem_pista == "geral" and geral is not None:
            return Decisao(geral, texto, "geral", 0.0)
        return Decisao(padrao, texto, "foco" if padrao is foco else "geral", 0.0)

    # ------------------------------------------------------------------ pedaços
    @staticmethod
    def _texto_sem_citacao(palavras: list[str], i: int, tam_marcador: int, n: int, _projeto: Any) -> str:
        """O pedido sem "no projeto X," (só vale quando a citação está no começo)."""
        resto = palavras[i + tam_marcador + n :]
        return " ".join(resto).lstrip(_PONTUACAO)

    @staticmethod
    def _texto_corrigido(palavras: list[str], inicio: int, n: int, projeto: Any) -> str:
        """O pedido inteiro, com o nome falado trocado pelo nome certo do projeto ("creus" → "Kreux")."""
        depois = palavras[inicio + n - 1]
        pontuacao_final = depois[len(depois.rstrip(_PONTUACAO)) :]
        novo = palavras[:inicio] + [projeto.nome + pontuacao_final] + palavras[inicio + n :]
        return " ".join(novo)

    def _por_assunto(self, texto: str, tokens: list[str], projetos: Sequence[Any], padrao: Any | None) -> Decisao | None:
        if not self.cfg.rotear_por_assunto or self.vocabulario is None:
            return None
        significativos = [t for t in tokens if t]
        if len(significativos) <= 3 and significativos and significativos[0] in _CONTINUACAO:
            return None  # "sim", "continua", "e agora?": é a conversa que já está acontecendo
        if all(t in _CONTINUACAO for t in significativos):
            return None
        notas = self.vocabulario.pontuar_todos(texto, [p.caminho for p in projetos])
        ranking = sorted(((p, notas.get(p.caminho, 0.0)) for p in projetos), key=lambda par: -par[1])
        if not ranking or ranking[0][1] < _NOTA_MINIMA_ASSUNTO:
            return None
        melhor, nota = ranking[0]
        segunda = ranking[1][1] if len(ranking) > 1 else 0.0
        if padrao is not None and melhor.caminho == padrao.caminho:
            return Decisao(padrao, texto, "foco", 0.5)  # já é para onde ia
        if segunda >= _NOTA_MINIMA_ASSUNTO and nota < segunda * _FOLGA_ASSUNTO:
            candidatos = [Candidato(p, s, "", texto) for p, s in ranking[:2]]
            return Decisao(None, texto, "duvida", 0.3, candidatos)
        if nota >= segunda * _FOLGA_ASSUNTO:
            return Decisao(melhor, texto, "assunto", min(1.0, nota / (nota + 2.0)))
        return None


# ---------------------------------------------------------------------- atalho usado pela Fase 1 e pelas ferramentas
def prefixo_de_projeto(texto: str, projetos: Iterable[Any], limiar: float = 0.72) -> tuple[Any | None, str]:
    """Se o pedido começa citando um projeto ("no projeto Kreux, ..."), devolve (projeto, pedido sem a citação)."""

    class _Cfg:
        similaridade_nome_minima = limiar
        rotear_por_assunto = False
        sem_pista = "foco"

    decisao = Roteador(_Cfg()).rotear(texto, projetos, None, None)
    if decisao.motivo == "nome_dito":
        return decisao.projeto, decisao.texto
    return None, texto
