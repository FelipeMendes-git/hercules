"""Árbitro de fala: o app tem uma voz só, e várias linhas podem ter o que dizer ao mesmo tempo.

Só decide a ordem e o texto (lógica pura, sem áudio nem asyncio): o controlador enfileira o que cada linha quer
dizer e pergunta "o que falo agora?". As regras:

- uma fala nunca corta a outra (quem decide quando perguntar é o controlador, com a voz livre);
- aprovação > aviso do app > resposta da linha em foco > resposta de outra linha > aviso "o X respondeu" > narração;
- duas respostas do mesmo nível saem na ordem em que os *pedidos* foram feitos (e não na em que terminaram), e
  respostas da mesma linha nunca se invertem;
- narração de progresso é descartável: some depois de alguns segundos ou se a resposta da linha já chegou;
- respostas de linhas em segundo plano levam "No <projeto>:" na frente, para quem ouve saber de quem é;
- com muitas respostas de fundo acumuladas, vira um resumo curto ("Terminaram o X, o Y e o Z. Quer ouvir?") e as
  respostas ficam guardadas para ouvir depois.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Callable


class Tipo(IntEnum):
    """Menor número = mais prioridade."""

    APROVACAO = 0
    SISTEMA = 1
    RESPOSTA = 2  # vira "foco" ou "fundo" na hora de falar, conforme a linha em foco naquele momento
    AVISO_FUNDO = 4
    NARRACAO = 5


NARRACAO_VALE_S = 15.0
JANELA_DE_FUSAO_S = 0.4  # espera um pouquinho para respostas quase juntas saírem na ordem dos pedidos


@dataclass
class ItemDeFala:
    id: str
    linha: str  # chave da linha ("" = o app)
    projeto: str
    texto: str
    tipo: Tipo
    criado: float
    ordem_turno: int = 0
    expira_em: float | None = None
    prefixar: bool = True  # pode levar "No <projeto>:" na frente (a regra de quando vale é do árbitro)
    interno: bool = False  # item criado pelo próprio árbitro (o resumo)
    liberado: bool = False  # o usuário já pediu para ouvir (não entra de novo no resumo)
    pedido_em: float = 0.0  # quando chegou o pedido que gerou esta fala (diagnóstico: do pedido até a fala)


@dataclass
class Fala:
    """O que falar agora: o item e o texto final (com o nome do projeto, se for o caso)."""

    item: ItemDeFala
    texto: str


class ArbitroDeFala:
    def __init__(self, cfg_linhas, relogio: Callable[[], float] = time.monotonic) -> None:
        self.cfg = cfg_linhas
        self._relogio = relogio
        self._fila: list[ItemDeFala] = []
        self._pausado = False
        self.retidos: list[ItemDeFala] = []  # respostas guardadas pelo resumo, para ouvir depois
        self.geracao = 0  # sobe a cada limpar(): quem estava falando sabe que não deve voltar à fila
        self._seq = 0

    # ------------------------------------------------------------------ entrada
    def enfileirar(self, item: ItemDeFala) -> None:
        if item.tipo is Tipo.NARRACAO and item.expira_em is None:
            item.expira_em = item.criado + NARRACAO_VALE_S
        self._fila.append(item)

    def reenfileirar(self, item: ItemDeFala) -> None:
        """Uma resposta cortada no meio volta para ser falada de novo (as da mesma linha mantêm a ordem)."""
        if item.tipo in (Tipo.RESPOSTA, Tipo.APROVACAO):
            self._fila.append(item)

    def remover(self, id_: str) -> bool:
        """Tira um item da fila (a pergunta que já foi respondida, por exemplo). False se não estava."""
        antes = len(self._fila)
        self._fila = [i for i in self._fila if i.id != id_]
        return len(self._fila) != antes

    def novo_id(self) -> str:
        self._seq += 1
        return f"f{self._seq}"

    def pausar(self) -> None:
        self._pausado = True

    def retomar(self) -> None:
        self._pausado = False

    @property
    def pausado(self) -> bool:
        return self._pausado

    def limpar(self, linha: str | None = None) -> None:
        """Esquece o que estava esperando (tudo, ou só de uma linha). As respostas continuam no histórico."""
        self.geracao += 1
        if linha is None:
            self._fila.clear()
            self.retidos.clear()
        else:
            self._fila = [i for i in self._fila if i.linha != linha]
            self.retidos = [i for i in self.retidos if i.linha != linha]

    def pendentes(self) -> list[ItemDeFala]:
        return list(self._fila)

    # ------------------------------------------------------------------ resumo e retidos
    def liberar_retidos(self) -> int:
        """O usuário quis ouvir: as respostas guardadas voltam à fila, na ordem dos pedidos."""
        n = len(self.retidos)
        for item in self.retidos:
            item.liberado = True
        self._fila.extend(self.retidos)
        self.retidos = []
        return n

    def descartar_retidos(self) -> list[ItemDeFala]:
        descartados, self.retidos = self.retidos, []
        return descartados

    # ------------------------------------------------------------------ saída
    def proximo(self, foco: str, ultima_linha_falada: str = "") -> Fala | None:
        """O que falar agora, ou None (nada na fila, pausado, ou esperando a janela de fusão)."""
        if self._pausado:
            return None
        agora = self._relogio()
        self._descartar_narracao(agora, foco)
        if not self._fila:
            return None
        self._resumir_se_acumulou(foco)
        candidatos = sorted(self._fila, key=lambda i: self._chave(i, foco))
        primeiro = candidatos[0]
        if primeiro.tipo is Tipo.RESPOSTA and agora - primeiro.criado < JANELA_DE_FUSAO_S:
            return None  # outra resposta pode estar chegando junto, de um pedido que veio antes
        self._fila.remove(primeiro)
        return Fala(primeiro, self._texto(primeiro, foco, ultima_linha_falada))

    @staticmethod
    def _chave(item: ItemDeFala, foco: str) -> tuple:
        if item.tipo is Tipo.RESPOSTA:
            nivel = 2.0 if item.linha == foco else 3.0  # a linha em foco antes das de fundo
        else:
            nivel = float(item.tipo)
        return (nivel, item.ordem_turno, item.criado)

    def _descartar_narracao(self, agora: float, foco: str) -> None:
        com_resposta = {i.linha for i in self._fila if i.tipo is Tipo.RESPOSTA}
        self._fila = [
            i
            for i in self._fila
            if not (
                i.tipo is Tipo.NARRACAO
                and ((i.expira_em is not None and agora >= i.expira_em) or i.linha in com_resposta or i.linha != foco)
            )
        ]

    def _resumir_se_acumulou(self, foco: str) -> None:
        limite = int(getattr(self.cfg, "resumir_a_partir_de", 0) or 0)
        if limite <= 0:
            return
        de_fundo = [
            i for i in self._fila if i.tipo is Tipo.RESPOSTA and i.linha != foco and not i.interno and not i.liberado
        ]
        if len(de_fundo) < limite:
            return
        for item in de_fundo:
            self._fila.remove(item)
        de_fundo.sort(key=lambda i: i.ordem_turno)
        self.retidos.extend(de_fundo)
        nomes = _juntar_nomes([i.projeto for i in de_fundo])
        resumo = ItemDeFala(
            self.novo_id(), "", "", f"Terminaram {nomes}. Quer ouvir?", Tipo.SISTEMA, self._relogio(), 0,
            prefixar=False, interno=True,
        )
        self._fila.append(resumo)

    def _texto(self, item: ItemDeFala, foco: str, ultima_linha_falada: str) -> str:
        nome_do_projeto = getattr(self.cfg, "falar_nome_do_projeto", True)
        if (
            item.prefixar
            and nome_do_projeto
            and item.projeto
            and item.tipo is Tipo.RESPOSTA
            and (item.linha != foco or (ultima_linha_falada and ultima_linha_falada != item.linha))
        ):
            return f"No {item.projeto}: {item.texto}"
        return item.texto


def _juntar_nomes(nomes: list[str]) -> str:
    """"o Kreux, o Enbala e o Hércules" (sem repetir quem terminou duas vezes)."""
    unicos = list(dict.fromkeys(n for n in nomes if n))
    partes = [f"o {n}" for n in unicos]
    if len(partes) <= 1:
        return "".join(partes) or "alguns projetos"
    return ", ".join(partes[:-1]) + " e " + partes[-1]
