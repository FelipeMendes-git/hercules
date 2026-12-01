"""Linhas de trabalho: uma conversa do Claude Code por projeto, todas ao mesmo tempo.

Uma ``Linha`` guarda o que antes era do controlador inteiro: a sessão do Claude (``PonteClaude``), o
turno em andamento, a fila de pedidos e a última resposta. O controlador continua com o que é global
(o microfone, o rascunho do pedido, a voz): o usuário tem uma boca e o app uma voz só.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from . import config as cfgmod

log = logging.getLogger(__name__)


def chave_da_linha(caminho: str) -> str:
    """A chave de uma linha: o caminho do projeto, sem diferença de barra ou de caixa."""
    return os.path.normcase(os.path.abspath(caminho))


@dataclass(eq=False)
class Linha:
    chave: str
    projeto: cfgmod.Projeto
    ponte: object  # PonteClaude (ou uma falsa nos testes)
    iniciada: bool = False  # a fila de trabalho da ponte já foi aberta (precisa do loop rodando)
    aberta: bool = False  # o app já escolheu a conversa desta linha (definir_destino)
    # turno em andamento
    pensando: bool = False
    texto_turno: str = ""
    inicio_turno: float = 0.0
    turno_agiu: bool = False  # o Claude já usou uma ferramenta que muda alguma coisa
    refazer_com: str = ""  # pedido inteiro para mandar de novo assim que o turno interrompido acabar
    apos_turno: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    tarefa_turno: asyncio.Task | None = None
    pendentes: list[tuple[str, str]] = field(default_factory=list)  # (id, pedido) esperando o Claude terminar
    ordem_turno: int = 0  # em que ordem este pedido foi feito, entre todas as linhas (a voz usa para ordenar)
    # leitura
    ultima_resposta: str = ""
    ultima_fala: str = ""
    fala_guardada: str = ""  # a fala de uma resposta que não foi dita (modo "avisar"/silêncio): "o que o X respondeu?"
    ultimos_arquivos: list[str] = field(default_factory=list)
    resposta_nova: bool = False
    # bookkeeping
    ultimo_uso: float = 0.0
    pedido_em: float = 0.0  # quando chegou o pedido que está sendo atendido (diagnóstico: do pedido até a fala)
    fila_t0: float = 0.0  # quando o primeiro pedido da fila entrou nela
    parada_s: float = 0.0  # quanto tempo a linha estava parada quando chegou o pedido atual
    aguardando_vaga: str = ""  # pedido que espera uma vaga de processo
    custo_usd: float = 0.0
    tokens: int | None = None
    contexto_pct: float | None = None
    renovando: bool = False
    publicado: tuple | None = None  # último estado enviado à interface (evita repetir)

    @property
    def nome(self) -> str:
        return self.projeto.nome

    @property
    def ocupada(self) -> bool:
        """Trabalhando, ou com pedidos esperando: não pode ser descansada para liberar memória."""
        return bool(self.pensando or self.pendentes or self.aguardando_vaga or self.renovando)


class GerenciadorDeLinhas:
    """As linhas abertas e a escolha de quem libera a vaga quando há processos demais."""

    def __init__(self, fabrica: Callable[[Linha], object]):
        self._fabrica = fabrica
        self._linhas: dict[str, Linha] = {}

    def obter(self, projeto: cfgmod.Projeto | str) -> Linha | None:
        caminho = projeto if isinstance(projeto, str) else projeto.caminho
        return self._linhas.get(chave_da_linha(caminho))

    def obter_ou_criar(self, projeto: cfgmod.Projeto) -> Linha:
        chave = chave_da_linha(projeto.caminho)
        linha = self._linhas.get(chave)
        if linha is None:
            linha = Linha(chave, projeto, None)
            linha.ponte = self._fabrica(linha)
            self._linhas[chave] = linha
            log.info("Nova linha de trabalho: %s", projeto.nome)
        else:
            linha.projeto = projeto  # o nome ou os apelidos podem ter mudado
        return linha

    def todas(self) -> list[Linha]:
        return list(self._linhas.values())

    def conectadas(self) -> list[Linha]:
        """Linhas com o Claude Code aberto agora (cada uma é um processo)."""
        return [l for l in self._linhas.values() if getattr(l.ponte, "conectado", False)]

    def remover(self, chave: str) -> Linha | None:
        return self._linhas.pop(chave, None)

    def vitima_para_vaga(self, exceto: Linha | None = None) -> Linha | None:
        """A linha conectada, parada há mais tempo, que pode fechar o processo sem atrapalhar ninguém."""
        candidatas = [l for l in self.conectadas() if l is not exceto and not l.ocupada]
        if not candidatas:
            return None
        return min(candidatas, key=lambda l: l.ultimo_uso)
