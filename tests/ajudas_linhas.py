"""Ajudas para testar várias linhas de trabalho sem abrir o Claude Code de verdade."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from assistente_local import config
from assistente_local.controlador import Controlador
from assistente_local.estado import Estado
from assistente_local.historico import Historico
from assistente_local.ponte_claude import EventoAcao, EventoFim, EventoTexto, UsoContexto


@dataclass
class Roteiro:
    """O que a ponte falsa faz em um pedido: espera `atraso` segundos (ou até ser interrompida) e responde."""

    atraso: float = 0.0
    fala: str = "Pronto."
    acao: str = ""  # nome de uma ferramenta que muda coisas (marca o turno como "agiu")
    permissao: tuple[str, dict] | None = None  # (ferramenta, entrada) para pedir permissão no meio
    custo: float = 0.01


class PonteFalsa:
    """Mesma cara pública da PonteClaude, com roteiros em vez do Claude Code."""

    def __init__(self, nome: str, ao_pedir_permissao=None):
        self.nome = nome
        self.cfg = config.Claude()
        self.info = ("", "")
        self.cwd: str | None = None
        self.sessao: str | None = None
        self._cli = None
        self.descricao_cli = "falso"
        self._conectado = False
        self.iniciada = False
        self.ocupado = False
        self.pode_desfazer = False
        self.roteiros: list[Roteiro] = []
        self.recebidos: list[str] = []
        self.descansos = 0
        self.fechada = False
        self._interrompida: asyncio.Event | None = None
        self._pedir_permissao = ao_pedir_permissao
        self.permissoes: list[tuple[bool, bool]] = []
        # contexto e renovação (Fase 5)
        self.uso: UsoContexto | None = None  # o que `uso_de_contexto` devolve
        self.resumo = (
            "## Objetivo\nTerminar o checkout.\n## Decisões tomadas\n- Usar Pix.\n"
            "## Arquivos importantes\n- src/checkout.py\n## Pendências\n- Testar o estorno."
        )
        self.registros: list[dict] = []  # os pedidos de registro da memória externa
        self.resposta_registro = "registrado: Projetos/Kreux"
        self.registro_demora = 0.0
        self.registro_falha = False
        self.resumo_demora = 0.0
        self.resumo_falha = False
        self.internos: list[str] = []
        self.esquecidas = 0
        self._nota = ""
        self.notas: list[str] = []

    @property
    def conectado(self) -> bool:
        return self._conectado

    async def iniciar(self, cli_resolvido=None) -> None:
        self.iniciada = True
        self._interrompida = asyncio.Event()
        if cli_resolvido is not None:
            self._cli, self.descricao_cli = cli_resolvido
        else:
            self._cli, self.descricao_cli = None, "falso"

    async def definir_destino(self, cwd: str, sessao: str | None) -> None:
        self.cwd, self.sessao = cwd, sessao

    async def preaquecer(self) -> str | None:
        self._conectado = True
        return self.sessao

    async def descansar(self) -> None:
        if self.ocupado:  # como a de verdade: só fecha depois do pedido atual
            while self.ocupado:
                await asyncio.sleep(0.01)
        self._conectado = False
        self.descansos += 1

    async def fechar(self) -> None:
        self._conectado = False
        self.fechada = True

    async def uso_de_contexto(self):
        return self.uso if self._conectado else None

    async def perguntar_interno(self, texto: str, pastas_permitidas=None, skill: str = "", rotulo: str = ""):
        self.internos.append(texto)
        if skill:  # o registro da memória externa
            self.registros.append({"texto": texto, "pastas": list(pastas_permitidas or []), "skill": skill, "rotulo": rotulo})
            if self.registro_demora:
                await asyncio.sleep(self.registro_demora)
            if self.registro_falha:
                raise RuntimeError("a skill falhou")
            return self.resposta_registro, None
        if self.resumo_demora:
            await asyncio.sleep(self.resumo_demora)
        if self.resumo_falha:
            raise RuntimeError("o Claude não respondeu")
        return self.resumo, None

    def definir_nota(self, texto: str) -> None:
        self._nota = texto
        self.notas.append(texto)

    async def esquecer_sessao(self) -> None:
        self._conectado = False
        self.sessao = None
        self.esquecidas += 1

    async def interromper(self) -> None:
        if self._interrompida is not None:
            self._interrompida.set()

    async def desfazer(self) -> bool:
        return False

    async def verificar_login(self):
        return True

    def abrir_login(self) -> bool:
        return True

    async def perguntar(self, texto: str):
        self._conectado = True
        self.ocupado = True
        self.recebidos.append(f"{self._nota}\n\n{texto}" if self._nota else texto)
        self._nota = ""
        self._interrompida = asyncio.Event()
        roteiro = self.roteiros.pop(0) if self.roteiros else Roteiro()
        try:
            self.sessao = self.sessao or f"sessao-{self.nome}"
            if roteiro.acao:
                yield EventoAcao(roteiro.acao, "", f"{roteiro.acao} algo")
            if roteiro.permissao and self._pedir_permissao is not None:
                ferramenta, entrada = roteiro.permissao
                self.permissoes.append(await self._pedir_permissao(ferramenta, entrada, None, f"{ferramenta}:x"))
            interrompido = False
            try:
                await asyncio.wait_for(self._interrompida.wait(), roteiro.atraso) if roteiro.atraso else None
                interrompido = self._interrompida.is_set()
            except asyncio.TimeoutError:
                pass
            yield EventoTexto(roteiro.fala)
            yield EventoFim(
                f"{roteiro.fala}\n<falar>{roteiro.fala}</falar>", self.sessao, roteiro.atraso, roteiro.custo, "", interrompido
            )
        finally:
            self.ocupado = False


class FabricaDePontes:
    """Cria uma PonteFalsa por linha e guarda todas, para o teste olhar o que cada uma recebeu."""

    def __init__(self):
        self.pontes: dict[str, PonteFalsa] = {}
        self.controlador: Controlador | None = None

    def __call__(self, linha) -> PonteFalsa:
        async def pedir(ferramenta, entrada, contexto, chave):
            return await self.controlador._pedir_permissao(ferramenta, entrada, contexto, chave, linha=linha)

        ponte = PonteFalsa(linha.projeto.nome, pedir)
        self.pontes[linha.projeto.nome] = ponte
        return ponte


def criar_controlador(tmp_path, monkeypatch, cfg=None, projetos=("site", "educai", "kreux")):
    """Um Controlador com pontes falsas e projetos de verdade em pastas temporárias."""
    monkeypatch.setenv("ASSISTENTE_LOCAL_DADOS", str(tmp_path / "dados"))
    cfg = cfg or config.Config()
    cfg.saudacao.quando = "nunca"
    raiz = tmp_path / "dev"
    for nome in projetos:
        (raiz / nome).mkdir(parents=True, exist_ok=True)
    cfg.projetos.pastas_raiz = [str(raiz)]
    eventos: list = []
    fabrica = FabricaDePontes()
    controlador = Controlador(
        cfg, eventos.append, simular_microfone=True, sem_som=True,
        estado_salvo=Estado(tmp_path / "estado.json"), historico=Historico(tmp_path / "conversas"),
        fabrica_ponte=fabrica,
    )
    fabrica.controlador = controlador
    controlador._carregado = True
    controlador._em_espera = False
    falas: list[str] = []

    async def falar(texto, se_livre=False):
        falas.append(texto)

    monkeypatch.setattr(controlador, "_falar", falar)
    monkeypatch.setattr(controlador, "_acordar", lambda: None)
    return controlador, eventos, fabrica, falas


def projeto(controlador, nome):
    return next(p for p in controlador.projetos() if p.nome == nome)


async def preparar(controlador, arbitro=True):
    """O que o app faz ao ligar, sem carregar voz nem Whisper: liga o loop e abre a primeira conversa."""
    controlador._loop = asyncio.get_running_loop()
    controlador._falas = asyncio.Queue()
    controlador._trava_fala = asyncio.Lock()
    controlador._trava_voz = asyncio.Lock()
    await controlador._iniciar_linha(controlador._foco)
    if arbitro:  # quem decide quando cada fala sai (o asyncio.run cancela a tarefa no fim do teste)
        asyncio.create_task(controlador._laco_arbitro(), name="arbitro-de-teste")


async def esperar(condicao, limite=2.0):
    """Espera (sem travar o loop) até a condição ficar verdadeira."""
    fim = asyncio.get_running_loop().time() + limite
    while not condicao():
        if asyncio.get_running_loop().time() > fim:
            raise AssertionError("a condição não ficou verdadeira a tempo")
        await asyncio.sleep(0.01)
