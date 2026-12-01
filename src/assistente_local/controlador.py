"""O maestro do app: liga microfone, reconhecimento, voz, Claude, histórico e interface.

Roda numa thread própria com um loop asyncio. A interface usa os métodos públicos
(seguros para chamar de qualquer thread) e recebe tudo o que acontece pela função
``emitir``, sempre com objetos do módulo ``eventos``.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import gc
import logging
import math
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Awaitable, Callable

from . import caminhos, diagnostico, midia, modelos, plataforma, texto_fala, voz
from . import logs as modulo_logs
from . import config as cfgmod
from . import eventos as ev
from .foneticas import similaridade_fonetica
from .ativacao import (
    DetectorEnvio,
    DetectorNome,
    DetectorParada,
    achar_projeto,
    eh_cancelamento,
    interpretar_resposta,
    normalizar,
    parece_eco,
)
from .audio import sons
from .audio.ouvinte import Ouvinte
from .audio.reprodutor import Reprodutor
from .audio.segmentador import Fala
from .estado import Estado as EstadoSalvo
from .historico import Historico
from .linha import GerenciadorDeLinhas, Linha, chave_da_linha
from .vocabulario import Vocabulario
from .ponte_claude import (
    EventoAcao,
    EventoFim,
    EventoInfo,
    EventoTexto,
    PonteClaude,
    eh_erro_de_login,
    nome_do_modelo,
    normalizar_esforco,
    normalizar_modelo,
    rotulo_esforco,
    rotulo_permissao,
)
from .arbitro import ArbitroDeFala, Fala, ItemDeFala, Tipo
from .ficha import PROMPT_FICHA, Ficha, RepositorioDeFichas, atualizar_mecanica, mesclar_resumo_do_claude, renderizar_para_prompt
from .ficha import agora as agora_da_ficha
from .memoria_externa import libera_o_motivo
from .memoria_externa import registrar as registrar_na_memoria
from .leitura import interpretar_leitura, interpretar_marca, interpretar_renovacao
from .roteador import Decisao, Roteador, prefixo_de_projeto  # noqa: F401  (prefixo_de_projeto: atalho público)
from .saudacao import TAXA as TAXA_SAUDACAO
from .saudacao import Saudacoes, voz_confere

log = logging.getLogger(__name__)

NOME_AREA_LIVRE = "Área livre"
NOME_MUSICA = "Música"  # a conversa própria dos pedidos de música (não é um projeto: não aparece na lista)

# Pausa entre dois trechos falados: a mesma que o Kokoro põe entre frases dentro de um trecho.
_PAUSA_ENTRE_TRECHOS_S = 0.25
_LIMITE_ACORDAR_S = 90.0  # quanto o aviso de prontidão espera o carregamento antes de seguir mesmo assim

# Ferramentas que só leem: depois delas, completar o pedido ainda junta com ele (o Claude não mexeu em nada).
_SO_LEITURA = frozenset(
    {"Read", "Glob", "Grep", "LS", "NotebookRead", "WebSearch", "WebFetch", "TodoWrite", "ToolSearch"}
)


def _mesmo_caminho(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _devolver_memoria_ao_windows() -> None:
    """Depois de descarregar modelos, devolve ao sistema as páginas de memória que sobraram."""
    gc.collect()
    try:
        from . import plataforma

        plataforma.devolver_memoria()
    except Exception as erro:
        log.debug("Não consegui reduzir a memória em uso: %s", erro)


def _da_linha(campo: str) -> property:
    """Apelido de um campo da linha em foco (os nomes que o controlador usava antes das linhas)."""

    def ler(self):
        return getattr(self._foco, campo)

    def gravar(self, valor):
        setattr(self._foco, campo, valor)

    return property(ler, gravar)


@dataclass
class _Aprovacao:
    id: str
    futuro: asyncio.Future
    pergunta: str
    linha: Linha | None = None
    falada: str = ""  # o que é dito em voz alta quando chega a vez
    ferramenta: str = ""
    criada: float = 0.0
    falada_em: float | None = None  # quando virou a pergunta da vez
    item_id: str = ""  # o item dela na fila da voz
    vez: asyncio.TimerHandle | None = None  # prazo para responder, contado a partir da vez
    espera: asyncio.TimerHandle | None = None  # prazo máximo esperando na fila


@dataclass
class _RotaPendente:
    """O app não teve certeza de para qual projeto vai o pedido e perguntou ao usuário ("É o Kreux?")."""

    id: str
    decisao: Decisao
    pedido: str
    inicio: float
    indice: int = 0
    prazo: asyncio.TimerHandle | None = None

    @property
    def candidato(self):
        return self.decisao.candidatos[self.indice]

    @property
    def pergunta(self) -> str:
        return f"É o {self.candidato.projeto.nome}?"


class _FerramentasDoApp:
    """O que o Claude pode fazer no próprio app, pelas ferramentas do servidor "app" (ver ponte_claude)."""

    def __init__(self, controlador: "Controlador", linha: Linha | None = None) -> None:
        self._c = controlador
        self._linha = linha  # a linha (projeto) cujo Claude está usando estas ferramentas

    def _depois(self, acao: Callable[[], Awaitable[None]]) -> None:
        """Roda a ação quando a resposta desta linha terminar."""
        if self._linha is None:
            self._c._depois_do_turno(acao)
        else:
            self._c._depois_do_turno(acao, self._linha)

    async def listar_projetos(self) -> tuple[str, bool]:
        atual = self._c.projeto_atual
        linhas = []
        for projeto in self._c.projetos():
            marca = "  (em foco)" if atual is not None and _mesmo_caminho(projeto.caminho, atual.caminho) else ""
            trabalhando = getattr(self._c, "_linha_trabalhando", lambda _p: False)(projeto)
            if trabalhando:
                marca += "  (trabalhando)"
            linhas.append(f"- {projeto.nome}: {projeto.caminho}{marca}")
        return "Projetos que o app conhece:\n" + "\n".join(linhas), False

    def _achar(self, projeto: str) -> cfgmod.Projeto | None:
        texto = projeto.strip().strip('"')
        if not texto:
            return None
        if os.path.isabs(texto):
            achado = self._c._projeto_por_caminho(texto)
            if achado is not None and hasattr(self._c, "_projeto_achado_pelo_caminho"):
                self._c._projeto_achado_pelo_caminho(achado)  # guarda a pasta e o jeito de falar que não foi achado antes
            return achado
        resolver = getattr(self._c, "_resolver_projeto", None)
        achado = resolver(texto) if resolver else achar_projeto(texto, self._c.projetos())
        if achado is None and hasattr(self._c, "_lembrar_nome_nao_achado"):
            self._c._lembrar_nome_nao_achado(texto)
        return achado

    async def cadastrar_projeto(self, pasta: str, apelidos: str) -> tuple[str, bool]:
        projeto, mensagem = self._c._cadastrar_projeto(pasta, [a.strip() for a in apelidos.replace(";", ",").split(",") if a.strip()])
        return mensagem, projeto is None

    async def cadastrar_pasta_de_projetos(self, pasta: str) -> tuple[str, bool]:
        return self._c._cadastrar_pasta_de_projetos(pasta)

    async def aprender_nome_de_projeto(self, projeto: str, como_ouvi: str) -> tuple[str, bool]:
        alvo = self._achar(projeto)
        if alvo is None:
            return f"Não achei o projeto {projeto!r}. Passe o caminho da pasta, ou cadastre antes com cadastrar_projeto.", True
        return self._c._aprender_nome(alvo, como_ouvi)

    async def trocar_projeto(self, projeto: str, continuar_com: str) -> tuple[str, bool]:
        alvo = self._achar(projeto)
        if alvo is None:
            nomes = ", ".join(p.nome for p in self._c.projetos())
            return f"Não achei o projeto {projeto!r}. Os projetos são: {nomes}.", True
        atual = self._c.projeto_atual
        if atual is not None and _mesmo_caminho(alvo.caminho, atual.caminho):
            if continuar_com.strip():
                self._c._chamar(self._c._seguir_com, continuar_com, self._c._linha_do_projeto(alvo))
            return f"Você já está no projeto {alvo.nome} ({alvo.caminho}).", False
        # Na hora: nenhuma outra linha é interrompida, a conversa de cada projeto segue sozinha.
        self._c._agendar(self._c._trocar_projeto(alvo, anunciar=False, continuar_com=continuar_com))
        extra = " e o pedido de continuar_com vai para a conversa dele" if continuar_com.strip() else ""
        return (
            f"Combinado: o foco passa agora para o projeto {alvo.nome} ({alvo.caminho}){extra}. "
            "Avise o usuário em poucas palavras.",
            False,
        )

    async def enviar_para_projeto(self, projeto: str, pedido: str) -> tuple[str, bool]:
        alvo = self._achar(projeto)
        if alvo is None:
            nomes = ", ".join(p.nome for p in self._c.projetos())
            return f"Não achei o projeto {projeto!r}. Os projetos são: {nomes}.", True
        if not pedido.strip():
            return "Faltou o pedido para enviar.", True
        self._c._agendar(self._c._enviar_para(alvo, pedido.strip()))
        return (
            f"Enviado ao projeto {alvo.nome}. Ele trabalha por conta própria e responde sozinho; "
            "não espere por ele. Avise o usuário em poucas palavras.",
            False,
        )

    async def nova_conversa(self, continuar_com: str) -> tuple[str, bool]:
        linha = self._linha
        self._depois(lambda: self._c._nova_conversa(anunciar=False, continuar_com=continuar_com, parar=False, linha=linha))
        return "Combinado: quando a sua resposta terminar, o app começa uma conversa nova neste projeto.", False

    async def copiar(self, texto: str) -> tuple[str, bool]:
        if not texto:
            return "Nada para copiar.", True
        self._c._emitir(ev.Copiar(texto, "o texto pedido"))
        return "Copiado para a área de transferência do usuário.", False

    async def abrir(self, caminho: str, na_pasta: bool) -> tuple[str, bool]:
        alvo = Path(caminho.strip().strip('"'))
        if not alvo.is_absolute() and self._c.projeto_atual is not None:
            alvo = Path(self._c.projeto_atual.caminho) / alvo
        try:
            existe = alvo.exists()
        except OSError:
            existe = False
        if not existe:
            return f"Não existe: {alvo}", True
        self._c._emitir(ev.Abrir(str(alvo.resolve()), na_pasta))
        return f"Aberto no PC do usuário: {alvo.resolve()}", False

    async def desfazer(self) -> tuple[str, bool]:
        linha = self._linha
        ponte = linha.ponte if linha is not None else self._c._ponte
        if not ponte.pode_desfazer:
            return "Não há alterações de arquivo para desfazer (comandos de terminal não são desfeitos).", True
        self._depois(lambda: self._c._desfazer(anunciar=False, linha=linha))
        return (
            "Combinado: quando a sua resposta terminar, o app desfaz as alterações de arquivo do último pedido "
            "que alterou arquivos.",
            False,
        )

    async def ajustar_claude(self, esforco: str, modelo: str) -> tuple[str, bool]:
        novo_esforco = normalizar_esforco(esforco) if esforco.strip() else None
        novo_modelo = normalizar_modelo(modelo) if modelo.strip() else None
        if esforco.strip() and novo_esforco is None:
            return f"Esforço {esforco!r} não existe. Use low, medium, high, xhigh, max ou padrao.", True
        if modelo.strip() and novo_modelo is None:
            return f"Modelo {modelo!r} não reconhecido. Use opus, sonnet, haiku ou padrao.", True
        atual = self._c.cfg.claude
        mudancas = {}
        if novo_esforco is not None and novo_esforco != atual.esforco:
            mudancas["esforco"] = novo_esforco
        if novo_modelo is not None and novo_modelo != atual.modelo:
            mudancas["modelo"] = novo_modelo
        modelo_final = nome_do_modelo(mudancas.get("modelo", atual.modelo))
        esforco_final = rotulo_esforco(mudancas.get("esforco", atual.esforco))
        if not mudancas:
            return f"Já está assim: {modelo_final}, esforço {esforco_final}.", False
        self._depois(lambda: self._c._mudar_claude(**mudancas))
        return (
            f"Combinado: a partir da próxima resposta, {modelo_final} com esforço {esforco_final} (fica salvo). "
            "O app reabre o Claude Code quando esta resposta terminar; a conversa continua.",
            False,
        )


class Controlador:
    def __init__(
        self,
        cfg: cfgmod.Config,
        emitir: Callable[[object], None],
        *,
        simular_microfone: bool = False,
        sem_som: bool = False,
        estado_salvo: EstadoSalvo | None = None,
        historico: Historico | None = None,
        projeto_inicial: cfgmod.Projeto | None = None,
        fabrica_ponte: Callable[[Linha], PonteClaude] | None = None,
    ):
        from .reconhecimento import Reconhecedor

        self.cfg = cfg
        self._emitir_externo = emitir
        self._simular_microfone = simular_microfone
        self._projeto_forcado = projeto_inicial
        self._estado_salvo = estado_salvo or EstadoSalvo()
        self.historico = historico or Historico()
        self._reconhecedor = Reconhecedor(cfg.reconhecimento)
        self._reprodutor = Reprodutor(cfg.audio.saida, cfg.audio.volume, silencioso=sem_som)
        self._motor_voz = None
        self._voz_de_reserva = False  # a voz escolhida não carregou e quem fala é a reserva do Windows
        self._ouvinte: Ouvinte | None = None
        # Uma linha de trabalho por projeto, cada uma com a sua sessão do Claude Code. O foco é a linha que
        # recebe o que você fala sem citar projeto. Até a primeira escolha de projeto, o foco é a Área livre.
        self._fabrica_ponte = fabrica_ponte or self._criar_ponte
        self._linhas = GerenciadorDeLinhas(self._fabrica_ponte)
        self._foco: Linha = self._linhas.obter_ou_criar(
            cfgmod.Projeto(NOME_AREA_LIVRE, str(caminhos.pasta_dados() / "area-livre"))
        )
        self._foco_aberto = False  # o app ainda não escolheu o projeto inicial
        self._cli_resolvido: tuple[str | None, str] | None = None
        # Para onde vai cada pedido falado: pelo nome do projeto, pelo assunto, ou a linha em foco.
        self._vocabulario = Vocabulario()
        self._roteador = Roteador(cfg.linhas, self._vocabulario, self._grafias_aprendidas)
        self._rota_pendente: _RotaPendente | None = None  # "É o Kreux?" esperando um sim ou um não
        # Uma voz só: o árbitro decide o que falar e em que ordem quando várias linhas têm o que dizer.
        self._arbitro = ArbitroDeFala(cfg.linhas)
        self._contador_turnos = 0
        self._ultima_linha_falada = ""
        self._nomes_nao_achados: list[tuple[str, float]] = []  # nomes que o Claude procurou e o app não achou
        self._historico_lido_em = float("-inf")  # projetos conhecidos pelas conversas salvas (lidos de tempos em tempos)
        self._historico_projetos: dict[str, cfgmod.Projeto] = {}
        # O que cada linha lembra do próprio trabalho, para renovar a conversa antes de ela encher (e custar caro).
        self._fichas = RepositorioDeFichas()
        self._fichas_lidas: dict[str, Ficha] = {}
        self._saudacoes = Saudacoes(cfg.saudacao, cfg.voz)
        self._criar_detectores()
        self._executor_stt = ThreadPoolExecutor(1, thread_name_prefix="reconhecimento")
        self._executor_voz = ThreadPoolExecutor(1, thread_name_prefix="voz")

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._parar: asyncio.Event | None = None
        self._trava_fala: asyncio.Lock | None = None
        self._trava_voz: asyncio.Lock | None = None
        self._falas: asyncio.Queue | None = None
        self.pronto = threading.Event()

        self._carregado = False
        self._em_espera = False
        self._acordando = False
        self._despertando = False  # carregando voz, reconhecimento e Claude depois de ser chamado
        self._despertar: asyncio.Task | None = None
        self._ultimo_uso = time.monotonic()
        self._comeco_de_sessao = True  # a próxima chamada ganha a saudação
        self._tarefa_saudacao: asyncio.Task | None = None
        self._erro_fatal = ""
        self._gravando = False
        self._transcrevendo = False
        self._falando = False
        self._mic_ligado = True
        self._microfone_ok = True
        self._aprovacoes: list[_Aprovacao] = []  # a fila de permissões de todas as linhas (a primeira é a da vez)
        self._janela_ate = 0.0
        self._fim_ultima_fala = 0.0
        self._texto_falando = ""
        self._ultima_fala = ""
        self._fala_cancelada = False
        # O pedido falado que ainda não foi: espera um silêncio de `espera_envio_s` ou a palavra de envio.
        self._rascunho: list[str] = []
        self._rascunho_inicio = 0.0
        self._rascunho_ate = 0.0
        self._fim_voz = 0.0  # quando a sua última fala terminou (time.monotonic)
        self._tarefa_envio: asyncio.Task | None = None
        self._tratando_fala = False
        # O modelo leve achou o nome e o preciso ainda está conferindo: a bolinha segue como estava.
        self._conferindo_nome: ev.Estado | None = None
        self._ultima_narracao = 0.0
        self._estado_emitido: tuple[ev.Estado, str] | None = None

    # ------------------------------------------------------------------ o foco, com os nomes de antes
    # O estado de um turno (pensando, fila, pedido em andamento...) mora em cada Linha. Estes apelidos apontam
    # para a linha em foco, que é o que o resto do app (e os testes) sempre usou como "a conversa".
    _ponte = _da_linha("ponte")  # compat: linha em foco
    _pensando = _da_linha("pensando")
    _pendentes = _da_linha("pendentes")
    _texto_turno = _da_linha("texto_turno")
    _inicio_turno = _da_linha("inicio_turno")
    _turno_agiu = _da_linha("turno_agiu")
    _refazer_com = _da_linha("refazer_com")
    _apos_turno = _da_linha("apos_turno")
    _tarefa_turno = _da_linha("tarefa_turno")
    _ultima_resposta = _da_linha("ultima_resposta")
    _ultimos_arquivos = _da_linha("ultimos_arquivos")

    @property
    def _projeto(self) -> cfgmod.Projeto | None:
        return self._foco.projeto if self._foco_aberto else None

    @_projeto.setter
    def _projeto(self, projeto: cfgmod.Projeto | None) -> None:
        if projeto is not None:
            self._foco.projeto = projeto
        self._foco_aberto = projeto is not None

    def _criar_ponte(self, linha: Linha) -> PonteClaude:
        """A sessão do Claude Code de uma linha: as permissões e as ferramentas do app sabem de que projeto vêm."""

        async def pedir(ferramenta, entrada, contexto, chave):
            return await self._pedir_permissao(
                ferramenta, entrada, contexto, chave, linha=linha, origem=ponte.rotulo_interno
            )

        ponte = PonteClaude(self._cfg_claude_da(linha), pedir, _FerramentasDoApp(self, linha))
        ponte.pastas_extras = self._pastas_extras()
        ponte.instrucoes_do_app = self._instrucoes_do_app()
        return ponte

    def _projeto_da_musica(self) -> cfgmod.Projeto:
        return cfgmod.Projeto(NOME_MUSICA, str(caminhos.pasta_dados() / "musica"))

    def _eh_a_linha_de_musica(self, linha: Linha) -> bool:
        return linha.chave == chave_da_linha(str(caminhos.pasta_dados() / "musica"))

    def _cfg_claude_da(self, linha: Linha, base: cfgmod.Claude | None = None) -> cfgmod.Claude:
        """As opções do Claude desta linha: as do app; a conversa de música usa um modelo leve e pouco esforço."""
        base = base or self.cfg.claude
        if self._eh_a_linha_de_musica(linha):
            modelo_musica = self.cfg.linhas.modelo_musica.strip()
            return dataclasses.replace(base, modelo=modelo_musica or base.modelo, esforco="low")
        modelo = self.cfg.linhas.modelo_linha_geral.strip()
        if linha.nome == NOME_AREA_LIVRE and modelo:
            return dataclasses.replace(base, modelo=modelo)
        return base

    def _pastas_extras(self, m: cfgmod.MemoriaExterna | None = None) -> list[str]:
        """Pastas fora do projeto que as sessões podem acessar: o cofre da memória externa, se estiver ligada."""
        m = m or self.cfg.memoria_externa
        return [m.pasta_extra.strip()] if m.ligada and m.skill.strip() and m.pasta_extra.strip() else []

    def _instrucoes_do_app(self) -> str:
        if not self.cfg.linhas.subagentes_para_leitura:
            return ""
        return (
            "# Conversa enxuta\n"
            "Para ler muitos arquivos ou fazer buscas grandes, delegue a subagentes e trabalhe só com o resumo deles: "
            "isso mantém esta conversa curta e barata."
        )

    def _alguma_pensando(self) -> bool:
        return any(l.pensando for l in self._linhas.todas())

    def _linha_do_projeto(self, projeto: cfgmod.Projeto) -> Linha:
        return self._linhas.obter_ou_criar(projeto)

    def _linha_trabalhando(self, projeto: cfgmod.Projeto) -> bool:
        linha = self._linhas.obter(projeto)
        return bool(linha and linha.pensando)

    # ================================================================== API pública (qualquer thread)
    def iniciar(self) -> None:
        self._thread = threading.Thread(target=self._rodar, name="controlador", daemon=True)
        self._thread.start()

    def encerrar(self, timeout: float | None = None) -> None:
        if timeout is None:
            timeout = 12.0
            m = self.cfg.memoria_externa
            if self._memoria_ligada() and libera_o_motivo(m.quando, "fechar_app"):
                timeout = max(timeout, float(m.espera_max_s) + 20.0)  # dá tempo de guardar o contexto antes de sair
        if self._loop is not None and self._parar is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._parar.set)
        if self._thread is not None:
            self._thread.join(timeout)

    def enviar_texto(self, texto: str) -> None:
        self._agendar(self._comando(texto, origem="teclado"))

    def responder_aprovacao(self, id_: str, aprovado: bool, sempre: bool = False) -> None:
        self._chamar(self._resolver_aprovacao, id_, aprovado, sempre, "janela")

    def interromper(self) -> None:
        """Parar (botão ou Esc): a linha em foco e a fala. As outras linhas seguem trabalhando."""
        self._agendar(self._parar_tudo(avisar=True, linha=self._foco))

    def interromper_linha(self, chave: str) -> None:
        self._agendar(self._parar_linha_da_chave(chave))

    def ouvir_resposta(self, chave: str) -> None:
        """Menu da barra lateral: fala a última resposta guardada desta linha (sem chamar o Claude)."""
        self._chamar(self._ouvir_resposta_da_chave, chave)

    def _ouvir_resposta_da_chave(self, chave: str) -> None:
        linha = next((l for l in self._linhas.todas() if l.chave == chave), None)
        conteudo = (linha.fala_guardada or linha.ultima_fala) if linha is not None else ""
        if linha is None or not conteudo:
            return
        self._enfileirar_fala(linha, conteudo, Tipo.RESPOSTA)
        linha.resposta_nova = False
        self._publicar_linha(linha)

    def descansar_linha(self, chave: str) -> None:
        """Fecha o processo do Claude Code desta linha para liberar memória (a conversa continua)."""
        self._agendar(self._descansar_linha_da_chave(chave))

    def nova_conversa(self) -> None:
        self._agendar(self._nova_conversa())

    def trocar_projeto(self, caminho: str) -> None:
        self._agendar(self._trocar_projeto_por_caminho(caminho))

    def retirar_projeto(self, caminho: str, apagar_conversas: bool = False) -> None:
        """Projeto arquivado ou removido na janela: sai dele e, se pedido, apaga as conversas salvas."""
        self._agendar(self._retirar_projeto(caminho, apagar_conversas))

    def continuar_conversa(self, caminho_projeto: str, sessao: str) -> None:
        self._agendar(self._continuar_conversa(caminho_projeto, sessao))

    def definir_microfone(self, ligado: bool) -> None:
        self._chamar(self._definir_microfone, ligado)

    def repetir(self) -> None:
        self._agendar(self._falar(self._ultima_fala or "Ainda não falei nada nesta conversa."))

    def parar_fala(self) -> None:
        self._chamar(self._parar_fala)

    def enviar_rascunho(self) -> None:
        """Manda já o pedido que você está falando (o mesmo que dizer a palavra de envio)."""
        self._chamar(self._enviar_rascunho)

    def descartar_rascunho(self) -> None:
        self._chamar(self._descartar_rascunho, True)

    def tirar_da_fila(self, id_: str) -> None:
        self._chamar(self._tirar_da_fila, id_)

    def aplicar_config(self, cfg: cfgmod.Config) -> None:
        self._agendar(self._aplicar_config(cfg))

    def mudar_claude(self, **mudancas: str) -> None:
        """Modelo ou esforço escolhido na janela (no chip lá embaixo)."""
        self._agendar(self._mudar_claude_pela_janela(mudancas))

    def abrir_login(self) -> bool:
        return self._ponte.abrir_login()

    def confirmar_login(self) -> None:
        self._agendar(self._confirmar_login())

    def projetos(self) -> list[cfgmod.Projeto]:
        livre = cfgmod.Projeto(NOME_AREA_LIVRE, str(caminhos.pasta_dados() / "area-livre"))
        configurados = cfgmod.projetos_disponiveis(self.cfg)
        return [livre, *configurados, *self._projetos_do_historico(configurados)]

    def _projetos_do_historico(self, ja_conhecidos: list[cfgmod.Projeto]) -> list[cfgmod.Projeto]:
        """Projetos em que você já conversou (pelas conversas salvas) e que não estão cadastrados: o app também os conhece.

        Sem isso, quem abriu um projeto por "Novo projeto" ou pelo Claude, sem cadastrar a pasta, nunca seria achado
        pelo nome nem pelo assunto. Respeita o que foi arquivado ou removido.
        """
        agora = time.monotonic()
        if agora - self._historico_lido_em > 20.0:
            self._historico_lido_em = agora
            conhecidos: dict[str, cfgmod.Projeto] = {}
            fora = {os.path.normcase(os.path.abspath(c)) for c in (*self.cfg.projetos.arquivados, *self.cfg.projetos.removidos)}
            internas = {
                os.path.normcase(os.path.abspath(p))
                for p in (caminhos.pasta_dados() / "area-livre", caminhos.pasta_dados() / "musica")
            }
            try:
                for resumo in self.historico.listar():
                    caminho = resumo.caminho_projeto
                    if not caminho or not os.path.isdir(caminho):
                        continue
                    chave = os.path.normcase(os.path.abspath(caminho))
                    if chave not in fora and chave not in internas and chave not in conhecidos:
                        conhecidos[chave] = cfgmod.Projeto(Path(caminho).name or resumo.projeto, caminho)
            except Exception:  # noqa: BLE001
                log.debug("Não consegui ler os projetos do histórico", exc_info=True)
            self._historico_projetos = conhecidos
        ja = {os.path.normcase(os.path.abspath(p.caminho)) for p in ja_conhecidos}
        return [p for chave, p in self._historico_projetos.items() if chave not in ja]

    def grafias_aprendidas(self) -> dict[str, list[str]]:
        """Para a tela de configurações: as grafias que o app aprendeu de cada projeto (caminho → lista)."""
        achadas = {p.caminho: self._estado_salvo.apelidos_aprendidos(p.caminho) for p in self.projetos()}
        return {caminho: lista for caminho, lista in achadas.items() if lista}

    def esquecer_grafia(self, caminho_projeto: str, grafia: str | None = None) -> None:
        """Apaga uma grafia aprendida (ou todas as do projeto, sem `grafia`)."""
        for antiga in [grafia] if grafia else self._estado_salvo.apelidos_aprendidos(caminho_projeto):
            self._estado_salvo.esquecer_apelido(caminho_projeto, antiga)

    def nivel_da_voz(self) -> float:
        """Volume do que o Hércules está falando agora (0 a ~0,5); a interface pulsa com ele."""
        return self._reprodutor.nivel

    def _emitir_info_claude(self, modelo: str = "", permissao: str = "") -> None:
        """Modelo, esforço e permissões para a interface (o modelo vem confirmado pela sessão, se já abriu)."""
        c = self.cfg.claude
        if not modelo and self._ponte.info[0]:
            modelo, permissao = self._ponte.info
        self._emitir(
            ev.InfoClaude(
                nome_do_modelo(modelo or c.modelo),
                rotulo_esforco(c.esforco),
                rotulo_permissao(permissao or c.modo_permissao),
                confirmado=bool(modelo),
            )
        )

    @property
    def projeto_atual(self) -> cfgmod.Projeto | None:
        return self._projeto

    @property
    def microfone_ligado(self) -> bool:
        return self._mic_ligado

    # ================================================================== infraestrutura
    def _agendar(self, corrotina) -> None:
        if self._loop is None or self._loop.is_closed():
            corrotina.close()
            log.warning("Pedido ignorado: o assistente ainda não está rodando.")
            return
        asyncio.run_coroutine_threadsafe(self._seguro(corrotina), self._loop)

    def _chamar(self, funcao, *argumentos) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(funcao, *argumentos)

    async def _seguro(self, corrotina) -> None:
        try:
            await corrotina
        except asyncio.CancelledError:
            raise
        except Exception as erro:
            log.exception("Erro inesperado")
            self._emitir(ev.Aviso(f"Algo deu errado: {erro}", "erro"))

    def _emitir(self, evento: object) -> None:
        try:
            self.historico.registrar_evento(evento)
        except Exception:
            log.exception("Falha ao gravar o histórico")
        try:
            self._emitir_externo(evento)
        except Exception:
            log.exception("Falha ao avisar a interface")

    def _criar_detectores(self) -> None:
        a = self.cfg.ativacao
        self._detector = DetectorNome(a.nome, a.apelidos, a.similaridade_minima)
        # O modelo leve erra mais a grafia: aceita um pouco menos de semelhança (o principal confere depois).
        self._detector_leniente = DetectorNome(a.nome, a.apelidos, max(0.6, a.similaridade_minima - 0.08))
        self._parada = DetectorParada(a.palavra_parar, self._detector)
        self._parada_leniente = DetectorParada(a.palavra_parar, self._detector_leniente, minimo=0.72)
        self._envio = DetectorEnvio(a.palavra_enviar)

    def _som(self, nome: str) -> None:
        if self.cfg.audio.sons and not self._falando:
            self._reprodutor.tocar(sons.som(nome), sons.TAXA)

    def _dica(self) -> str:
        a = self.cfg.ativacao
        nomes = [a.nome, "Claude", a.palavra_parar.capitalize(), a.palavra_enviar.capitalize()]
        if self._projeto and self._projeto.nome != NOME_AREA_LIVRE:
            nomes.append(self._projeto.nome)
        nomes += self._nomes_de_projetos(12)
        return ", ".join(dict.fromkeys(n for n in nomes if n)) + "."

    def _nomes_de_projetos(self, limite: int) -> list[str]:
        """Os nomes (do jeito certo de escrever) dos projetos mais prováveis, para o Whisper acertar na transcrição."""
        abertas = [l.projeto.nome for l in self._linhas.todas() if l.aberta]
        outros = [p.nome for p in self.projetos() if p.nome != NOME_AREA_LIVRE]
        nomes = [n for n in dict.fromkeys([*abertas, *outros]) if n and n != NOME_AREA_LIVRE]
        return nomes[:limite]

    # ================================================================== estado para a interface
    def _calcular_estado(self) -> tuple[ev.Estado, str]:
        if self._erro_fatal:
            return ev.Estado.ERRO, self._erro_fatal
        if not self._carregado:
            return ev.Estado.CARREGANDO, ""
        if self._aprovacao is not None:
            return ev.Estado.APROVACAO, self._aprovacao.pergunta
        if self._rota_pendente is not None:
            return ev.Estado.APROVACAO, self._rota_pendente.pergunta
        if self._falando:
            return ev.Estado.FALANDO, ""
        if self._conferindo_nome is not None:
            return self._conferindo_nome, self.cfg.ativacao.nome
        if self._acordando or self._despertando:
            return ev.Estado.ACORDANDO, ""
        if self._transcrevendo:
            return ev.Estado.TRANSCREVENDO, ""
        if self._rascunho:  # você está no meio de um pedido (mesmo com o Claude ainda no anterior)
            if self._gravando:
                return ev.Estado.GRAVANDO, ""
            return ev.Estado.RASCUNHO, self.cfg.ativacao.palavra_enviar
        if self._alguma_pensando():
            return ev.Estado.PENSANDO, ""
        if not self._mic_ligado:
            return ev.Estado.MUDO, ""
        if not self._microfone_ok:
            return ev.Estado.SEM_MICROFONE, ""
        if self._em_espera and self.cfg.ativacao.modo != "continuo":
            # Cochilando, ele só procura o nome em segundo plano: não mostra que está ouvindo você.
            return ev.Estado.ESPERA, self.cfg.ativacao.nome
        if self._gravando:
            return ev.Estado.GRAVANDO, ""
        if self._acordado_sem_nome() or time.monotonic() < self._janela_ate:
            return ev.Estado.CONVERSA, ""
        return ev.Estado.OUVINDO, self.cfg.ativacao.nome

    def _atualizar_estado(self) -> None:
        novo = self._calcular_estado()
        if novo != self._estado_emitido:
            self._estado_emitido = novo
            self._emitir(ev.EstadoMudou(*novo))

    # ================================================================== linhas de trabalho
    def _estado_da_linha(self, linha: Linha) -> str:
        if linha.aguardando_vaga:
            return "aguardando_vaga"
        if any(a.linha is linha for a in self._aprovacoes):
            return "aprovacao"
        if linha.renovando:
            return "renovando"
        if linha.pensando:
            return "pensando"
        if linha.iniciada and not linha.ponte.conectado:
            return "descansando"
        return "ociosa"

    def _publicar_linha(self, linha: Linha) -> None:
        """Conta à interface em que pé está esta linha (só quando mudou)."""
        evento = ev.LinhaMudou(
            linha.chave,
            linha.projeto.nome,
            linha.projeto.caminho,
            self._estado_da_linha(linha),
            linha is self._foco and self._foco_aberto,
            linha.resposta_nova,
            len(linha.pendentes),
            linha.contexto_pct,
            round(linha.custo_usd, 4),
            linha.tokens,
        )
        marca = tuple(vars(evento).values())
        if marca != linha.publicado:
            linha.publicado = marca
            self._emitir(evento)

    def _publicar_linhas(self) -> None:
        for linha in self._linhas.todas():
            if linha.aberta:
                self._publicar_linha(linha)

    async def _iniciar_linha(self, linha: Linha) -> None:
        """Abre a fila de trabalho da ponte desta linha (precisa do loop rodando); o CLI é resolvido uma vez só."""
        if linha.iniciada:
            return
        linha.iniciada = True
        await linha.ponte.iniciar(self._cli_resolvido)
        if self._cli_resolvido is None and getattr(linha.ponte, "_cli", None) is not None:
            self._cli_resolvido = (linha.ponte._cli, linha.ponte.descricao_cli)

    async def _garantir_vaga(self, linha: Linha) -> bool:
        """Há lugar para esta linha abrir o Claude Code? Se não, a linha mais parada e ociosa fecha o dela."""
        if linha.ponte.conectado:
            return True
        limite = max(1, int(self.cfg.linhas.max_paralelas))
        minimo = float(self.cfg.linhas.memoria_minima_gib)
        while True:
            outras = [l for l in self._linhas.conectadas() if l is not linha]
            livre = plataforma.memoria_livre_gib() if minimo > 0 else None
            pouca_memoria = livre is not None and livre < minimo
            if len(outras) < limite and not (pouca_memoria and outras):
                return True
            vitima = self._linhas.vitima_para_vaga(exceto=linha)
            if vitima is None:
                if len(outras) < limite and pouca_memoria:
                    return True  # só há linhas ocupadas e ainda cabe uma por limite: segue (aviso no log)
                return False
            log.info("Sem vaga para %s: descansando %s.", linha.nome, vitima.nome)
            diagnostico.evento(
                "vaga", acao="descansou", linha=linha.nome, de=vitima.nome, conectadas=len(outras),
                ram_livre_gib=round(livre, 2) if livre is not None else None, motivo="memoria" if pouca_memoria else "limite",
            )
            try:
                await vitima.ponte.descansar()
            except Exception as erro:
                log.warning("Falha ao descansar a linha %s: %s", vitima.nome, erro)
            self._publicar_linha(vitima)
            if vitima.ponte.conectado:  # não fechou (falha ou falsa): não insistir, evita laço infinito
                return len(outras) - 1 < limite

    def _atender_vagas(self) -> None:
        """Quando uma linha termina, as que esperavam vaga tentam de novo, na ordem em que pediram."""
        for linha in self._linhas.todas():
            if linha.aguardando_vaga and not linha.pensando:
                pedido, linha.aguardando_vaga = linha.aguardando_vaga, ""
                self._iniciar(pedido, linha)

    async def _parar_linha_da_chave(self, chave: str) -> None:
        linha = next((l for l in self._linhas.todas() if l.chave == chave), None)
        if linha is not None:
            await self._parar_tudo(avisar=True, linha=linha)

    async def _descansar_linha_da_chave(self, chave: str) -> None:
        linha = next((l for l in self._linhas.todas() if l.chave == chave), None)
        if linha is None or linha.ocupada:
            return
        try:
            await linha.ponte.descansar()
        except Exception as erro:
            log.warning("Falha ao descansar a linha %s: %s", linha.nome, erro)
        self._publicar_linha(linha)

    # ------------------------------------------------------------------ para onde vai o pedido
    def _grafias_aprendidas(self, projeto: cfgmod.Projeto) -> list[str]:
        return self._estado_salvo.apelidos_aprendidos(projeto.caminho)

    # ---------------------------------------------------------------- guardar projetos, pastas e jeitos de falar
    def _gravar_cfg(self, novo: cfgmod.Config) -> None:
        """Salva a configuração alterada pelo próprio app (como a janela faz) e avisa a interface."""
        cfgmod.salvar(novo)
        self.cfg = novo
        self._roteador.cfg = novo.linhas
        self._arbitro.cfg = novo.linhas
        self._historico_lido_em = float("-inf")  # relê a lista de projetos
        self._emitir(ev.ConfigAlterada(novo))

    def _cadastrar_projeto(self, caminho: str, apelidos: list[str] | None = None) -> tuple[cfgmod.Projeto | None, str]:
        """Guarda uma pasta como projeto (e como falam o nome dele). Devolve (projeto, mensagem para o Claude)."""
        pasta = cfgmod.expandir_caminho(caminho.strip().strip('"'))
        if not pasta or not os.path.isdir(pasta):
            return None, f"A pasta {caminho!r} não existe neste computador."
        pasta = os.path.normpath(os.path.abspath(pasta))
        chave = os.path.normcase(pasta)
        apelidos = [a for a in (apelidos or []) if a]
        novo = copy.deepcopy(self.cfg)
        for lista in (novo.projetos.arquivados, novo.projetos.removidos):  # foi pedido de propósito: volta para a lista
            lista[:] = [c for c in lista if not (cfgmod.caminho_e_deste_sistema(c)
                                                  and os.path.normcase(os.path.abspath(cfgmod.expandir_caminho(c))) == chave)]
        existente = next(
            (p for p in novo.projetos.lista
             if cfgmod.caminho_e_deste_sistema(p.caminho) and os.path.normcase(os.path.abspath(cfgmod.expandir_caminho(p.caminho))) == chave),
            None,
        )
        ja_conhecido = next((p for p in cfgmod.projetos_disponiveis(novo) if os.path.normcase(os.path.abspath(p.caminho)) == chave), None)
        if existente is None:
            nome = ja_conhecido.nome if ja_conhecido else self._nome_livre_para(pasta, novo)
            existente = cfgmod.Projeto(nome, pasta, [])
            novo.projetos.lista.append(existente)
        for apelido in apelidos:
            if apelido.casefold() not in {a.casefold() for a in existente.apelidos}:
                existente.apelidos.append(apelido)
        self._gravar_cfg(novo)
        for apelido in apelidos:  # o app também aprende o jeito de falar (serve nos dois sistemas: vale pelo nome da pasta)
            self._estado_salvo.aprender_apelido(pasta, apelido)
        projeto = next((p for p in self.projetos() if os.path.normcase(os.path.abspath(p.caminho)) == chave), existente)
        diagnostico.evento("projeto_cadastrado", projeto=projeto.nome, apelidos=len(apelidos))
        extra = " Jeitos de falar o nome guardados: " + ", ".join(apelidos) + "." if apelidos else ""
        return projeto, f"Guardei o projeto {projeto.nome} ({pasta}).{extra} O app passa a achá-lo pelo nome."

    def _nome_livre_para(self, pasta: str, cfg: cfgmod.Config) -> str:
        usados = {p.nome.casefold() for p in cfgmod.projetos_disponiveis(cfg)} | {NOME_AREA_LIVRE.casefold()}
        base = Path(pasta).name or pasta
        candidato = base
        if candidato.casefold() in usados and Path(pasta).parent.name:
            candidato = f"{base} ({Path(pasta).parent.name})"
        n = 2
        while candidato.casefold() in usados:
            candidato, n = f"{base} {n}", n + 1
        return candidato

    def _cadastrar_pasta_de_projetos(self, pasta: str) -> tuple[str, bool]:
        """Guarda a pasta em que ficam todos os projetos (só a deste sistema; a do outro sistema continua intacta)."""
        real = cfgmod.expandir_caminho(pasta.strip().strip('"'))
        if not real or not os.path.isdir(real):
            return f"A pasta {pasta!r} não existe neste computador.", True
        escrita = cfgmod.escrever_portavel(real)
        novo = copy.deepcopy(self.cfg)
        atuais = cfgmod.do_sistema(novo.projetos.pastas_raiz)
        ja = {os.path.normcase(os.path.abspath(cfgmod.expandir_caminho(a))) for a in atuais}
        antes = {p.caminho for p in cfgmod.projetos_disponiveis(novo)}
        if os.path.normcase(os.path.abspath(real)) not in ja:
            novo.projetos.pastas_raiz = cfgmod.mesclar_do_sistema(novo.projetos.pastas_raiz, [*atuais, escrita])
        self._gravar_cfg(novo)
        achados = sorted(p.nome for p in cfgmod.projetos_disponiveis(novo) if p.caminho not in antes)
        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._preparar_vocabulario(), self._loop)
        diagnostico.evento("pasta_de_projetos_cadastrada", novos=len(achados))
        if not achados and os.path.normcase(os.path.abspath(real)) in ja:
            return f"A pasta {real} já estava guardada.", False
        lista = ", ".join(achados[:12]) + ("…" if len(achados) > 12 else "")
        return f"Guardei a pasta de projetos {real}. Projetos achados: {lista or 'nenhum novo'}.", False

    def _aprender_nome(self, projeto: cfgmod.Projeto, como_ouvi: str) -> tuple[str, bool]:
        como_ouvi = " ".join((como_ouvi or "").split())
        if not como_ouvi:
            return "Faltou dizer como o nome foi ouvido.", True
        if normalizar(como_ouvi) == normalizar(projeto.nome):
            return f"{projeto.nome} já é o nome do projeto: nada para aprender.", False
        novo = self._estado_salvo.aprender_apelido(projeto.caminho, como_ouvi)
        diagnostico.evento("nome_aprendido", projeto=projeto.nome, ouvido=diagnostico.texto(como_ouvi, 40))
        if novo:
            return f'Guardei: "{como_ouvi}" é o projeto {projeto.nome}.', False
        return f'Já sabia que "{como_ouvi}" é {projeto.nome}.', False

    def _lembrar_nome_nao_achado(self, texto: str) -> None:
        """O Claude procurou um nome que o app não achou: se logo depois ele achar o projeto pela pasta, é esse."""
        agora = time.monotonic()
        self._nomes_nao_achados = [(t, q) for t, q in self._nomes_nao_achados if agora - q < 180.0][-4:]
        self._nomes_nao_achados.append((texto.strip(), agora))

    def _projeto_achado_pelo_caminho(self, projeto: cfgmod.Projeto) -> None:
        """Achou o projeto pela pasta: guarda a pasta (para da próxima vez achar pelo nome) e os nomes que falharam."""
        agora = time.monotonic()
        pendentes = [t for t, q in self._nomes_nao_achados if agora - q < 180.0]
        self._nomes_nao_achados = []
        conhecido = any(
            os.path.normcase(os.path.abspath(p.caminho)) == os.path.normcase(os.path.abspath(projeto.caminho))
            for p in cfgmod.projetos_disponiveis(self.cfg)
        )
        if not conhecido and os.path.isdir(projeto.caminho):
            self._cadastrar_projeto(projeto.caminho)
        if not self.cfg.linhas.aprender_grafias:
            return
        for texto in pendentes:
            if normalizar(texto) != normalizar(projeto.nome) and similaridade_fonetica(texto, projeto.nome) >= 0.5:
                if self._estado_salvo.aprender_apelido(projeto.caminho, texto):
                    log.info("Aprendi: %r é o projeto %s", texto, projeto.nome)

    def _resolver_projeto(self, texto: str) -> cfgmod.Projeto | None:
        """O projeto que o texto cita (aproximado, pelo som, com as grafias que o app já aprendeu)."""
        return achar_projeto(
            texto, self.projetos(), float(self.cfg.linhas.similaridade_nome_minima), self._grafias_aprendidas
        )

    def _decidir(self, texto: str) -> Decisao:
        projetos = self.projetos()
        foco = self._foco.projeto if self._foco_aberto else None
        return self._roteador.rotear(texto, projetos, foco, projetos[0])

    def _deve_ir_para_a_musica(self, pedido: str, motivo: str = "") -> bool:
        """Pedido de tocar algo vai para a conversa de música, a menos que você tenha dito de qual projeto é."""
        return (
            bool(self.cfg.linhas.linha_de_musica)
            and motivo not in ("nome_dito", "citado")
            and midia.eh_pedido_de_musica(pedido)
        )

    def _entregar_musica(self, pedido: str, inicio: float | None = None, origem: str = "voz") -> None:
        """O pedido de música vai para a linha própria, leve, que não espera o projeto em que você trabalha."""
        linha = self._linhas.obter_ou_criar(self._projeto_da_musica())
        self._emitir(ev.FalaUsuario(pedido, origem, linha=linha.chave))
        if self._foco is not linha:
            self._emitir(ev.Aviso("Pedido de música enviado à conversa de música: o projeto não precisa esperar."))
        self._mandar_para_o_claude(pedido, comecou=inicio, linha=linha)

    def _entregar(self, projeto: cfgmod.Projeto, pedido: str, inicio: float | None = None) -> None:
        """Manda o pedido já roteado à linha do projeto (sem tirar o foco de onde está) e lembra do assunto."""
        linha = self._linhas.obter_ou_criar(projeto)
        if not pedido.strip():  # só o nome do projeto: passa a falar com ele
            self._agendar(self._trocar_projeto(projeto, anunciar=False))
            return
        self._lembrar_assunto(projeto, pedido)
        self._emitir(ev.FalaUsuario(pedido, "voz", linha=linha.chave))
        self._mandar_para_o_claude(pedido, comecou=inicio, linha=linha)

    def _lembrar_assunto(self, projeto: cfgmod.Projeto, pedido: str) -> None:
        if projeto.nome == NOME_AREA_LIVRE:
            return
        try:
            self._vocabulario.registrar_pedido(projeto.caminho, pedido)
            self._estado_salvo.guardar_pedido(projeto.caminho, pedido)
        except Exception:  # noqa: BLE001
            log.debug("Não consegui guardar o assunto do pedido", exc_info=True)

    def _rotear_pedido(self, pedido: str, inicio: float | None) -> None:
        """O pedido falado ficou pronto: decide a linha (ou pergunta, se ficou em dúvida) e entrega."""
        t0 = time.perf_counter()
        decisao = self._decidir(pedido)
        decisao_ms = (time.perf_counter() - t0) * 1000
        diagnostico.evento(
            "pedido", motivo=decisao.motivo, confianca=round(decisao.confianca, 2), decisao_ms=round(decisao_ms, 2),
            projeto=decisao.projeto.nome if decisao.projeto else None, chars=len(pedido),
            texto=diagnostico.texto(pedido), rascunho_s=round(time.monotonic() - inicio, 2) if inicio else None,
            candidatos=[c.projeto.nome for c in decisao.candidatos[:3]] or None,
        )
        if self._deve_ir_para_a_musica(pedido, decisao.motivo):
            diagnostico.evento("pedido_musica", origem="voz", chars=len(pedido), texto=diagnostico.texto(pedido))
            self._entregar_musica(pedido, inicio, "voz")
            return
        if decisao.motivo == "duvida":
            if self.cfg.linhas.perguntar_quando_duvida and decisao.candidatos:
                self._perguntar_rota(decisao, pedido, inicio or time.monotonic())
                return
            decisao = Decisao(self._foco.projeto, pedido, "foco", 0.0)
        elif decisao.motivo in ("nome_dito", "citado", "assunto"):
            log.info("Roteado para %s (%s, %.2f)", decisao.projeto.nome, decisao.motivo, decisao.confianca)
        self._entregar(decisao.projeto or self._foco.projeto, decisao.texto, inicio)

    def _perguntar_rota(self, decisao: Decisao, pedido: str, inicio: float, indice: int = 0) -> None:
        pendente = _RotaPendente(uuid.uuid4().hex[:8], decisao, pedido, inicio, indice)
        self._rota_pendente = pendente
        self._emitir(ev.Aviso(f"Não tenho certeza do projeto: {pendente.pergunta} Responda sim ou não."))
        self._aceitar_respostas_curtas(math.inf)
        pendente.prazo = self._loop.call_later(25.0, self._rota_sem_resposta, pendente.id)
        self._atualizar_estado()
        self._enfileirar_fala(None, pendente.pergunta, Tipo.APROVACAO, prefixar=False)

    def _rota_sem_resposta(self, id_: str) -> None:
        if self._rota_pendente is not None and self._rota_pendente.id == id_:
            self._responder_rota(None)

    def _responder_rota(self, resposta: bool | None) -> None:
        """Sim: vai para o projeto perguntado (e aprende a grafia). Não: o próximo candidato, ou a linha em foco."""
        pendente, self._rota_pendente = self._rota_pendente, None
        if pendente is None:
            return
        if pendente.prazo is not None:
            pendente.prazo.cancel()
        self._aceitar_respostas_curtas(self._janela_ate)
        candidato = pendente.candidato
        diagnostico.evento(
            "rota_duvida", resposta="sim" if resposta else ("nao" if resposta is False else "sem_resposta"),
            projeto=candidato.projeto.nome, nota=round(candidato.nota, 2), ouvido=diagnostico.texto(candidato.ouvido, 40),
        )
        if resposta:
            if self.cfg.linhas.aprender_grafias and candidato.ouvido:
                if self._estado_salvo.aprender_apelido(candidato.projeto.caminho, candidato.ouvido):
                    log.info("Aprendi: %r é o projeto %s", candidato.ouvido, candidato.projeto.nome)
            self._entregar(candidato.projeto, candidato.texto, pendente.inicio)
        elif resposta is False and pendente.indice + 1 < len(pendente.decisao.candidatos):
            self._perguntar_rota(pendente.decisao, pendente.pedido, pendente.inicio, pendente.indice + 1)
        else:
            self._entregar(self._foco.projeto, pendente.pedido, pendente.inicio)  # sem resposta: a linha em foco
        self._atualizar_estado()

    def _cancelar_rota(self) -> None:
        pendente, self._rota_pendente = self._rota_pendente, None
        if pendente is not None and pendente.prazo is not None:
            pendente.prazo.cancel()

    async def _preparar_vocabulario(self) -> None:
        """Lê do disco o assunto de cada projeto, em segundo plano (nunca atrapalha o app)."""

        def ler() -> None:
            for projeto in self.projetos():
                if projeto.nome == NOME_AREA_LIVRE:
                    continue
                self._vocabulario.lembrar_pedidos(projeto.caminho, self._estado_salvo.ultimos_pedidos(projeto.caminho))
                self._vocabulario.atualizar(projeto.caminho, projeto.nome, projeto.apelidos)

        try:
            await self._loop.run_in_executor(None, ler)
        except Exception:  # noqa: BLE001
            log.debug("Falha ao preparar o vocabulário dos projetos", exc_info=True)

    async def _enviar_para(self, projeto: cfgmod.Projeto, pedido: str) -> None:
        """Um pedido para a linha de outro projeto, sem mudar o foco (ferramenta do Claude)."""
        linha = self._linhas.obter_ou_criar(projeto)
        self._acordar()
        self._lembrar_assunto(projeto, pedido)
        self._emitir(ev.FalaUsuario(pedido, "delegado", linha=linha.chave))
        self._mandar_para_o_claude(pedido, juntar=False, linha=linha)

    async def _abrir_linha(self, linha: Linha) -> None:
        """Escolhe a conversa desta linha (sem tirar o foco de quem está) se ainda não escolheu."""
        await self._iniciar_linha(linha)
        if not linha.aberta:
            await self._preparar_projeto(linha.projeto, anunciar=False, focar=False)

    def _abrir_janela(self) -> None:
        duracao = float(self.cfg.ativacao.janela_conversa_s)
        if self._em_espera:  # cochilando (ex.: depois da palavra de parar), só o nome acorda
            self._atualizar_estado()
            return
        if duracao > 0 and self._loop is not None:
            self._janela_ate = time.monotonic() + duracao
            self._loop.call_later(duracao + 0.05, self._atualizar_estado)
            if self._aprovacao is None:
                self._aceitar_respostas_curtas(self._janela_ate)  # ex.: "sim" para uma pergunta do Claude
        self._atualizar_estado()

    def _aceitar_respostas_curtas(self, ate: float) -> None:
        """Até ``ate``, o microfone aceita falas bem curtas ("sim", "não"); fora disso elas são ruído."""
        if self._ouvinte is not None:
            self._ouvinte.aceitar_falas_curtas_ate(ate)

    # ================================================================== ciclo de vida
    def _rodar(self) -> None:
        try:
            asyncio.run(self._principal())
        except Exception:
            log.exception("O controlador parou com erro")

    async def _principal(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._aplicar_diagnostico()
        self._parar = asyncio.Event()
        self._trava_fala = asyncio.Lock()
        self._trava_voz = asyncio.Lock()
        self._falas = asyncio.Queue()
        try:
            await self._carregar()
        except Exception as erro:
            log.exception("Falha ao iniciar")
            self._erro_fatal = str(erro)
            self._atualizar_estado()
            self._emitir(ev.Aviso(f"Não consegui iniciar: {erro}", "erro"))
            await self._parar.wait()
            await self._desligar()
            return
        tarefas = [
            asyncio.create_task(self._laco_falas(), name="falas"),
            asyncio.create_task(self._laco_arbitro(), name="arbitro"),
            asyncio.create_task(self._manutencao(), name="manutencao"),
            asyncio.create_task(self._seguro(self._gravar_saudacoes()), name="saudacoes"),
        ]
        self.pronto.set()
        tarefas.append(asyncio.create_task(self._preparar_vocabulario(), name="vocabulario"))
        tarefas.append(asyncio.create_task(self._amostrador_diagnostico(), name="diagnostico"))
        await self._checar_login()
        await self._parar.wait()
        for tarefa in tarefas:
            tarefa.cancel()
        await self._desligar()

    async def _manutencao(self) -> None:
        """A cada 10 s: reconecta o microfone que caiu e volta para a espera depois de um tempo sem uso."""
        while True:
            await asyncio.sleep(10)
            try:
                ouvinte = self._ouvinte
                if (
                    not self._simular_microfone
                    and ouvinte is not None
                    and ouvinte.microfone_ok is False
                    and not self._falando
                ):
                    await self._loop.run_in_executor(None, self._reabrir_audio)
                minutos = float(self.cfg.espera.voltar_apos_min)
                if minutos > 0 and not self._em_espera and time.monotonic() - self._ultimo_uso > minutos * 60:
                    await self._entrar_em_espera()
                await self._renovar_linhas_paradas()
                await self._descansar_linhas_paradas()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Falha na manutenção")

    async def _descansar_linhas_paradas(self) -> None:
        """Fecha o processo das linhas paradas há mais que `descansar_inativa_min` (menos a que você está usando)."""
        minutos = float(self.cfg.linhas.descansar_inativa_min)
        if minutos <= 0:
            return
        agora = time.monotonic()
        for linha in self._linhas.conectadas():
            if linha.ocupada or self._aprovacao_da(linha):
                continue
            if linha is self._foco and agora - self._ultimo_uso <= minutos * 60:
                continue  # a em foco só descansa junto com o app (modo em espera)
            if agora - linha.ultimo_uso > minutos * 60:
                log.info("Linha %s parada há mais de %.0f min: fechando o Claude Code dela.", linha.nome, minutos)
                diagnostico.evento("descanso", linha=linha.nome, parada_min=round((agora - linha.ultimo_uso) / 60, 1))
                try:
                    await self._memoria_externa(linha, "linha_inativa")  # antes de fechar, com o cache ainda quente
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao registrar a linha parada na memória externa")
                try:
                    await linha.ponte.descansar()
                except Exception as erro:
                    log.warning("Falha ao descansar a linha %s: %s", linha.nome, erro)
                self._publicar_linha(linha)

    # ================================================================== modo em espera
    def _acordar(self) -> None:
        """Você chamou: carrega a voz e abre o Claude Code em paralelo (o reconhecimento carrega na transcrição)."""
        agora = time.monotonic()
        minutos = float(self.cfg.espera.voltar_apos_min) or 10.0
        if self._em_espera or agora - self._ultimo_uso > max(60.0, minutos * 60):
            self._comeco_de_sessao = True  # depois de um tempo parado: a chamada ganha a saudação
        self._ultimo_uso = agora
        if not self._em_espera:
            return
        self._em_espera = False
        log.info("Acordando: carregando voz, reconhecimento e Claude Code.")
        self._despertando = True
        self._despertar = asyncio.create_task(self._seguro(self._carregar_ao_acordar()), name="despertar")
        self._atualizar_estado()

    async def _carregar_ao_acordar(self) -> None:
        """Carrega voz, Whisper principal e sessão do Claude juntos; o aviso de prontidão espera por isso."""
        inicio = time.perf_counter()
        tempos: dict[str, float] = {}

        async def fase(nome: str, coro) -> None:
            comeco = time.perf_counter()
            try:
                await coro
            finally:
                tempos[nome] = time.perf_counter() - comeco

        async def reconhecimento() -> None:
            try:
                await self._loop.run_in_executor(self._executor_stt, self._reconhecedor.carregar_principal)
            except Exception as erro:
                log.exception("Falha ao carregar o reconhecimento de voz")
                self._emitir(ev.Aviso(f"Não consegui carregar o reconhecimento de voz: {erro}", "erro"))

        try:
            tarefas = [
                asyncio.ensure_future(fase("voz", self._garantir_voz())),
                asyncio.ensure_future(fase("whisper", reconhecimento())),
                asyncio.ensure_future(fase("claude", self._preaquecer_claude())),
            ]
            _, pendentes = await asyncio.wait(tarefas, timeout=_LIMITE_ACORDAR_S)
            if pendentes:
                log.warning("Acordar passou de %.0f s; seguindo sem esperar o resto.", _LIMITE_ACORDAR_S)
                self._emitir(ev.Aviso("Ainda carregando em segundo plano; vou seguir sem esperar.", "erro"))
        finally:
            self._despertando = False
            self._atualizar_estado()
            log.info(
                "Acordar pronto em %.1f s (voz %.1f, Whisper %.1f, Claude %.1f).",
                time.perf_counter() - inicio,
                tempos.get("voz", 0.0),
                tempos.get("whisper", 0.0),
                tempos.get("claude", 0.0),
            )

    async def _esperar_pronto(self) -> None:
        """Segura o aviso de prontidão (saudação, "Pode falar") até o acordar terminar de carregar."""
        tarefa = self._despertar
        if tarefa is not None and not tarefa.done():
            await asyncio.wait({tarefa})

    async def _preaquecer_claude(self) -> None:
        try:
            await self._ponte.preaquecer()
        except Exception as erro:
            log.warning("Falha ao abrir o Claude Code: %s", erro)
            self._emitir(ev.Aviso(str(erro), "erro"))

    async def _entrar_em_espera(self) -> None:
        """Solta o que só é preciso depois de ser chamado: reconhecimento preciso, voz e Claude Code."""
        if (
            self._em_espera
            or any(l.ocupada for l in self._linhas.todas())
            or self._falando
            or self._transcrevendo
            or self._aprovacao is not None
        ):
            return
        self._em_espera = True
        self._atualizar_estado()
        if self._reconhecedor.pode_esperar:
            await self._loop.run_in_executor(self._executor_stt, self._reconhecedor.liberar_principal)
        if not self._em_espera:
            return  # chamaram no meio do caminho
        self._motor_voz = None
        await self._descansar_todas()
        if self._em_espera:
            _devolver_memoria_ao_windows()
            log.info("Em espera: só a detecção de voz e o modelo leve ficaram carregados.")

    async def _descansar_todas(self) -> None:
        """Fecha o Claude Code de todas as linhas (cada conversa continua e volta quando for preciso)."""
        for linha in self._linhas.todas():
            try:
                await linha.ponte.descansar()
            except Exception as erro:
                log.warning("Falha ao fechar o Claude Code (%s): %s", linha.nome, erro)
            self._publicar_linha(linha)

    async def _garantir_voz(self) -> bool:
        if self._motor_voz is not None:
            return True
        async with self._trava_voz:
            if self._motor_voz is None:
                try:
                    motor = await self._loop.run_in_executor(self._executor_voz, voz.criar, self.cfg.voz, None)
                    reserva = not voz_confere(motor, self.cfg.voz)
                    if reserva and not self._voz_de_reserva:
                        self._emitir(ev.Aviso(f"A voz escolhida não carregou; usando a {motor.descricao}."))
                    self._motor_voz, self._voz_de_reserva = motor, reserva
                except Exception as erro:
                    log.exception("Falha ao carregar a voz")
                    self._emitir(ev.Aviso(f"Não consegui carregar a voz: {erro}", "erro"))
                    return False
        return True

    def _reabrir_audio(self) -> bool:
        """Atualiza a lista de dispositivos do Windows e reabre saída e microfone (roda fora do loop)."""
        import sounddevice as sd

        self._ouvinte.fechar_microfone()
        self._reprodutor.fechar()
        try:
            sd._terminate()  # o PortAudio só enxerga aparelhos novos depois de reiniciar
            sd._initialize()
        except Exception as erro:
            log.warning("Falha ao reiniciar o áudio: %s", erro)
        try:
            self._reprodutor.iniciar()
        except Exception as erro:
            log.warning("Saída de áudio indisponível: %s", erro)
        return self._ouvinte.tentar_abrir()

    def _ao_estado_microfone(self, ok: bool, mensagem: str) -> None:  # qualquer thread
        def aplicar() -> None:
            self._microfone_ok = ok
            self._emitir(ev.Aviso(mensagem, "info" if ok else "erro"))
            self._atualizar_estado()

        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(aplicar)
        else:
            self._microfone_ok = ok

    async def _carregar(self) -> None:
        loop = asyncio.get_running_loop()

        def progresso(mensagem: str, fracao: float | None = None) -> None:
            self._emitir(ev.Carregando(mensagem, fracao))

        def progresso_de_thread(mensagem: str, fracao: float | None = None) -> None:
            loop.call_soon_threadsafe(progresso, mensagem, fracao)

        self._atualizar_estado()
        progresso("Preparando o áudio")
        await loop.run_in_executor(None, self._reprodutor.iniciar)
        if self.cfg.voz.motor == "kokoro" and not modelos.kokoro_pronto():
            await loop.run_in_executor(self._executor_voz, modelos.baixar_kokoro, progresso_de_thread)
        descricao_reconhecimento = await loop.run_in_executor(
            self._executor_stt, self._reconhecedor.preparar, progresso_de_thread
        )
        em_espera = bool(self.cfg.espera.comecar_em_espera) and self._reconhecedor.pode_esperar
        if not em_espera:
            progresso("Carregando o reconhecimento de voz")
            await loop.run_in_executor(self._executor_stt, self._reconhecedor.carregar_principal)
            progresso("Carregando a voz")
            await self._garantir_voz()
        progresso("Ligando o microfone")
        self._ouvinte = Ouvinte(self.cfg.audio, self._ao_ouvir_fala, self._ao_nivel, self._ao_estado_microfone)
        await loop.run_in_executor(None, self._ouvinte.iniciar, self._simular_microfone)
        progresso("Preparando o Claude Code")
        await self._iniciar_linha(self._foco)
        self._em_espera = em_espera
        await self._preparar_projeto(
            self._escolher_projeto_inicial(), anunciar=False, nova=self.cfg.claude.conversa_nova_ao_abrir
        )
        self._ultimo_uso = time.monotonic()
        self._carregado = True
        if em_espera:
            descricao_reconhecimento += " (o preciso carrega quando você chama)"
        self._emitir(
            ev.Pronto(
                descricao_reconhecimento,
                voz.descrever(self.cfg.voz),
                self._ouvinte.nome_dispositivo or ("simulado" if self._simular_microfone else "indisponível"),
                self._reprodutor.nome_dispositivo,
                self._ponte.descricao_cli,
            )
        )
        self._emitir_info_claude()
        self._atualizar_estado()
        self._som("pronto")

    def _escolher_projeto_inicial(self) -> cfgmod.Projeto:
        if self._projeto_forcado is not None:
            return self._projeto_forcado
        projetos = self.projetos()
        inicial = self.cfg.projetos.projeto_inicial.strip()
        if inicial:
            for projeto in projetos:
                if _mesmo_caminho(projeto.caminho, inicial) or projeto.nome.lower() == inicial.lower():
                    return projeto
            if os.path.isdir(inicial):
                return cfgmod.Projeto(Path(inicial).name, inicial)
            log.warning("Projeto inicial não encontrado: %s. Abrindo como de costume.", inicial)
        if self.cfg.projetos.comecar_sem_projeto:
            return projetos[0]  # a Área livre: só entra num projeto quando você pedir
        salvo = self._estado_salvo.projeto_atual
        if salvo:
            for projeto in projetos:
                if _mesmo_caminho(projeto.caminho, salvo):
                    return projeto
            if os.path.isdir(salvo):
                return cfgmod.Projeto(Path(salvo).name, salvo)
        return projetos[0]

    async def _desligar(self) -> None:
        try:
            await self._registrar_ao_fechar()  # a skill do usuário guarda o contexto de quem ainda não foi registrado
        except Exception:  # noqa: BLE001
            log.exception("Falha ao registrar na memória externa ao fechar")

        async def fechar(linha: Linha) -> None:
            try:
                if linha.pensando:
                    await linha.ponte.interromper()
                await linha.ponte.fechar()
            except Exception as erro:
                log.warning("Falha ao fechar o Claude Code (%s): %s", linha.nome, erro)

        try:
            await asyncio.wait_for(
                asyncio.gather(*(fechar(l) for l in self._linhas.todas() if l.iniciada), return_exceptions=True), 10
            )
        except Exception as erro:
            log.warning("Falha ao fechar o Claude Code: %s", erro)
        if self._ouvinte is not None:
            self._ouvinte.parar()
        diagnostico.desligar()  # grava o "fim" e fecha o arquivo do diagnóstico
        self._reprodutor.fechar()
        self._executor_stt.shutdown(wait=False, cancel_futures=True)
        self._executor_voz.shutdown(wait=False, cancel_futures=True)

    # ================================================================== login
    async def _checar_login(self, anunciar: bool = False) -> bool:
        logado = await self._ponte.verificar_login()
        if logado is False:
            self._emitir(ev.LoginNecessario())
            if anunciar:
                await self._falar("O Claude Code precisa de login. As instruções estão na tela.")
            return False
        return True

    async def _confirmar_login(self) -> None:
        if not await self._checar_login():
            await self._falar("Ainda não encontrei o login. Termine de entrar na janela que abriu e tente de novo.")
            return
        try:
            await self._descansar_todas()  # fecha as sessões abertas antes do login
            await self._ponte.preaquecer()
        except Exception as erro:
            self._emitir(ev.Aviso(str(erro), "erro"))
            return
        self._em_espera = False
        self._ultimo_uso = time.monotonic()
        self._emitir(ev.LoginConfirmado())
        await self._falar("Pronto, agora estou ligado ao Claude.")
        self._abrir_janela()

    # ================================================================== projeto e conversa
    async def _preparar_projeto(
        self,
        projeto: cfgmod.Projeto,
        anunciar: bool = True,
        nova: bool = False,
        sessao_forcada: str | None = None,
        focar: bool = True,
    ) -> None:
        """Escolhe o projeto e a conversa dele. Cada projeto é uma linha; ``focar`` põe esta em foco.

        A conversa só é (re)escolhida na primeira vez, numa conversa nova ou numa conversa específica: voltar
        a uma linha que já está aberta (até trabalhando) só muda o foco e não mexe na sessão dela.
        """
        linha = self._linhas.obter_ou_criar(projeto)
        await self._iniciar_linha(linha)
        reabrir = nova or bool(sessao_forcada) or not linha.aberta
        if nova:
            self._estado_salvo.esquecer_sessao(projeto.caminho)
        if projeto.nome == NOME_AREA_LIVRE or self._eh_a_linha_de_musica(linha):
            Path(projeto.caminho).mkdir(parents=True, exist_ok=True)
        anterior = self._foco
        if focar:
            self._foco = linha
            self._foco_aberto = True
            self._estado_salvo.projeto_atual = projeto.caminho
        retomada = bool(linha.ponte.sessao)
        if reabrir:
            if sessao_forcada:
                sessao = sessao_forcada
            elif nova or not self.cfg.claude.retomar_conversa:
                sessao = None
            else:
                sessao = self._estado_salvo.sessao(projeto.caminho)
            retomada = bool(sessao)
            linha.aberta = True
            linha.ultimo_uso = time.monotonic()
            try:
                await linha.ponte.definir_destino(projeto.caminho, sessao)
                if focar and not self._em_espera and await self._garantir_vaga(linha):
                    em_uso = await linha.ponte.preaquecer()
                    retomada = bool(sessao) and em_uso == sessao
            except Exception as erro:
                log.error("Falha ao abrir o Claude Code em %s: %s", projeto.caminho, erro)
                self._emitir(ev.Aviso(str(erro), "erro"))
            linha.ultima_resposta = ""
            linha.ultimos_arquivos = []
            entradas = self.historico.abrir(projeto.nome, projeto.caminho, sessao, linha=linha.chave, focar=focar)
        else:
            entradas = self.historico.entradas(linha.chave)
            if focar:
                self.historico.definir_foco(linha.chave)
        if not focar:
            self._publicar_linha(linha)
            return
        linha.resposta_nova = False
        diagnostico.evento("foco", projeto=projeto.nome, de=anterior.nome if anterior is not linha else None, retomada=retomada)
        self._emitir(ev.ConversaCarregada(projeto.nome, entradas, linha=linha.chave))
        self._emitir(ev.ProjetoAtual(projeto.nome, projeto.caminho, retomada))
        if linha.pendentes:
            self._emitir_fila(linha)
        self._publicar_linha(linha)
        if anterior is not linha:
            self._publicar_linha(anterior)
        self._atualizar_estado()
        if anunciar:
            await self._falar(f"Projeto {projeto.nome}." + (" Continuando a conversa de antes." if retomada else ""))

    async def _trocar_projeto(
        self, projeto: cfgmod.Projeto, anunciar: bool = True, continuar_com: str = "", parar: bool = False
    ) -> None:
        """Muda o foco para o projeto. Nenhuma outra linha é interrompida (``parar`` só vale para a do próprio projeto)."""
        if self._projeto is not None and _mesmo_caminho(projeto.caminho, self._projeto.caminho):
            if anunciar:
                await self._falar(f"Já estamos no projeto {projeto.nome}.")
            self._seguir_com(continuar_com)
            return
        await self._preparar_projeto(projeto, anunciar=anunciar)
        self._seguir_com(continuar_com)

    def _seguir_com(self, pedido: str, linha: Linha | None = None) -> None:
        """Depois de trocar de projeto ou de conversa, manda o resto do pedido para o Claude, se houver."""
        pedido = (pedido or "").strip()
        linha = linha or self._foco
        if pedido:
            self._emitir(ev.FalaUsuario(pedido, "continuação", linha=linha.chave))
            self._mandar_para_o_claude(pedido, juntar=False, linha=linha)
        else:
            self._abrir_janela()

    def _depois_do_turno(self, acao: Callable[[], Awaitable[None]], linha: Linha | None = None) -> None:
        (linha or self._foco).apos_turno.append(acao)

    def _projeto_por_caminho(self, caminho: str) -> cfgmod.Projeto | None:
        for projeto in self.projetos():
            if _mesmo_caminho(projeto.caminho, caminho):
                return projeto
        if os.path.isdir(caminho):
            return cfgmod.Projeto(Path(caminho).name, caminho)
        return None

    async def _trocar_projeto_por_caminho(self, caminho: str) -> None:
        projeto = self._projeto_por_caminho(caminho)
        if projeto is not None:
            await self._trocar_projeto(projeto)

    async def _retirar_projeto(self, caminho: str, apagar_conversas: bool) -> None:
        if self._projeto is not None and _mesmo_caminho(caminho, self._projeto.caminho):
            await self._trocar_projeto(self.projetos()[0], anunciar=False)  # a Área livre
        linha = self._linhas.obter(caminho)
        if linha is not None and linha is not self._foco:
            await self._parar_tudo(linha=linha)
            try:
                await linha.ponte.fechar()
            except Exception as erro:
                log.warning("Falha ao fechar a linha %s: %s", linha.nome, erro)
            self._linhas.remover(linha.chave)
            self.historico.fechar(linha.chave)
            self._emitir(ev.LinhaFechada(linha.chave))
        if apagar_conversas:
            self.historico.apagar_projeto(caminho)
            self._estado_salvo.esquecer_sessao(caminho)
            self._emitir(ev.ConversasMudaram())

    async def _continuar_conversa(self, caminho_projeto: str, sessao: str) -> None:
        projeto = self._projeto_por_caminho(caminho_projeto)
        if projeto is None:
            self._emitir(ev.Aviso(f"A pasta {caminho_projeto} não existe mais.", "erro"))
            return
        linha = self._linhas.obter(projeto)
        if linha is not None:  # só a linha deste projeto para: as outras seguem
            await self._parar_tudo(linha=linha)
            await self._esperar_turno(linha=linha)
        await self._preparar_projeto(projeto, anunciar=False, sessao_forcada=sessao)
        self._abrir_janela()

    async def _nova_conversa(
        self, anunciar: bool = True, continuar_com: str = "", parar: bool = True, linha: Linha | None = None
    ) -> None:
        linha = linha or self._foco
        if parar:
            await self._parar_tudo(linha=linha)
            await self._esperar_turno(linha=linha)
        if linha is self._foco and self._projeto is not None:
            await self._preparar_projeto(linha.projeto, anunciar=False, nova=True)
        elif linha is not self._foco:
            await self._preparar_projeto(linha.projeto, anunciar=False, nova=True, focar=False)
        self._emitir(ev.ConversaNova(linha=linha.chave))
        if anunciar:
            await self._falar("Certo, nova conversa.")
        self._seguir_com(continuar_com, linha)

    async def _desfazer(self, anunciar: bool = True, linha: Linha | None = None) -> None:
        linha = linha or self._foco
        if linha.pensando:
            if anunciar:
                await self._falar("Espere ele terminar, e aí eu desfaço.")
            return
        try:
            desfeito = await linha.ponte.desfazer()
        except Exception as erro:
            log.warning("Falha ao desfazer: %s", erro)
            desfeito = False
        if desfeito:
            self._emitir(ev.Aviso("Alterações de arquivo do último pedido desfeitas."))
            if anunciar:
                await self._falar("Pronto, desfiz as alterações nos arquivos do último pedido.")
        elif anunciar:
            await self._falar("Não tenho nenhuma alteração de arquivo para desfazer.")
        self._abrir_janela()

    async def _esperar_turno(self, limite: float = 20.0, linha: Linha | None = None) -> None:
        """Espera o turno em andamento (de uma linha, ou de todas) terminar, até ``limite`` segundos."""
        linhas = [linha] if linha is not None else self._linhas.todas()
        tarefas = [
            l.tarefa_turno
            for l in linhas
            if l.tarefa_turno is not None and not l.tarefa_turno.done() and l.tarefa_turno is not asyncio.current_task()
        ]
        if not tarefas:
            return
        try:
            await asyncio.wait_for(asyncio.shield(asyncio.gather(*tarefas, return_exceptions=True)), limite)
        except (asyncio.TimeoutError, Exception) as erro:
            log.warning("O turno anterior não terminou a tempo: %s", erro)

    async def _parar_tudo(self, avisar: bool = False, linha: Linha | None = None) -> None:
        """Interrompe o trabalho: de uma linha só (``linha``) ou de todas (a palavra de parar)."""
        alvos = [linha] if linha is not None else self._linhas.todas()
        for alvo in alvos:
            self._limpar_fila(linha=alvo)
            alvo.refazer_com = ""
        self._descartar_rascunho()
        self._cancelar_rota()
        self._arbitro.limpar(None if linha is None else linha.chave)  # as respostas continuam no histórico
        self._parar_fala()
        for pendente in list(self._aprovacoes):
            if linha is None or pendente.linha in (None, linha):
                self._resolver_aprovacao(pendente.id, False, False, "parar")
        for alvo in alvos:
            if alvo.pensando:
                await alvo.ponte.interromper()
        if avisar:
            self._som("ok")
    async def _mudar_claude_pela_janela(self, mudancas: dict[str, str]) -> None:
        atual = self.cfg.claude
        mudancas = {campo: valor for campo, valor in mudancas.items() if getattr(atual, campo) != valor}
        if not mudancas:
            return
        if set(mudancas) == {"modo_permissao"}:
            descricao = f"permissões em {rotulo_permissao(mudancas['modo_permissao']).lower()}"
        else:
            modelo = nome_do_modelo(mudancas.get("modelo", atual.modelo))
            esforco = rotulo_esforco(mudancas.get("esforco", atual.esforco))
            descricao = f"{modelo} com esforço {esforco}"
        if self._pensando:  # o Claude Code só fecha depois desta resposta (a ponte faz um pedido por vez)
            self._emitir(ev.Aviso(f"{descricao[:1].upper()}{descricao[1:]} vale a partir da próxima resposta."))
        else:
            self._emitir(ev.Aviso(f"Agora: {descricao}."))
        await self._mudar_claude(**mudancas)

    async def _mudar_claude(self, **mudancas) -> None:
        """Outro esforço ou modelo (por voz ou na janela): salva, reabre o Claude Code (a conversa continua) e avisa a janela."""
        novo = copy.deepcopy(self.cfg)
        for campo, valor in mudancas.items():
            setattr(novo.claude, campo, valor)
        cfgmod.salvar(novo)
        self.cfg = novo
        self._roteador.cfg = novo.linhas
        self._arbitro.cfg = novo.linhas
        for linha in self._linhas.todas():
            linha.ponte.cfg = self._cfg_claude_da(linha, novo.claude)
            linha.ponte.instrucoes_do_app = self._instrucoes_do_app()
            linha.ponte.info = ("", "")
        self._emitir_info_claude()
        self._emitir(ev.ConfigAlterada(novo))
        # A próxima pergunta reabre com as opções novas, na mesma conversa. Uma linha ocupada só fecha depois
        # da resposta dela (a ponte faz um pedido por vez), por isso todas juntas e sem esperar uma pela outra.
        resultados = await asyncio.gather(*(l.ponte.descansar() for l in self._linhas.todas()), return_exceptions=True)
        for resultado in resultados:
            if isinstance(resultado, Exception):
                log.warning("Falha ao fechar o Claude Code: %s", resultado)
        if not self._em_espera:
            asyncio.create_task(self._seguro(self._preaquecer_claude()))
        log.info("Claude ajustado por voz: %s", mudancas)

    async def _dormir_agora(self) -> None:
        """A palavra de parar: interrompe tudo e volta a cochilar. Só acorda de novo quando chamam o nome."""
        await self._parar_tudo(avisar=True)
        self._janela_ate = 0.0
        self._aceitar_respostas_curtas(0.0)
        await self._esperar_turno(limite=8.0)  # o Claude termina de parar (resposta interrompida não é falada)
        prazo = time.monotonic() + 3.0
        while self._falando and time.monotonic() < prazo:
            await asyncio.sleep(0.05)
        await self._entrar_em_espera()
        if not self._em_espera:
            # Algo ainda ocupado impediu de soltar os modelos; mesmo assim, só o nome acorda de novo.
            self._em_espera = True
            self._atualizar_estado()
        log.info("Palavra de parar: voltei a cochilar.")

    def _definir_microfone(self, ligado: bool) -> None:
        self._mic_ligado = bool(ligado)
        if self._ouvinte is not None:
            self._ouvinte.definir_mudo(not self._mic_ligado)
        self._atualizar_estado()

    async def _aplicar_config(self, novo: cfgmod.Config) -> None:
        antigo = self.cfg
        self.cfg = novo
        self._roteador.cfg = novo.linhas
        self._arbitro.cfg = novo.linhas
        self._aplicar_diagnostico()
        self._criar_detectores()
        if self._ouvinte is not None:
            self._ouvinte.aplicar_config(novo.audio)
        self._reprodutor.volume = novo.audio.volume
        for linha in self._linhas.todas():
            linha.ponte.cfg = self._cfg_claude_da(linha, novo.claude)
            linha.ponte.instrucoes_do_app = self._instrucoes_do_app()
            linha.ponte.pastas_extras = self._pastas_extras()
        if self._pastas_extras() != self._pastas_extras(antigo.memoria_externa):
            for linha in self._linhas.todas():  # a pasta do cofre mudou: as sessões abertas reabrem com a pasta nova
                if linha.ponte.conectado and not linha.ocupada:
                    await linha.ponte.descansar()
        if asdict(novo.voz) != asdict(antigo.voz):
            self._motor_voz = None  # carrega a voz nova na próxima fala
            self._voz_de_reserva = False
            if not self._em_espera:
                await self._garantir_voz()
        if asdict(novo.voz) != asdict(antigo.voz) or asdict(novo.saudacao) != asdict(antigo.saudacao):
            self._saudacoes = Saudacoes(novo.saudacao, novo.voz)
            asyncio.create_task(self._seguro(self._gravar_saudacoes()))  # grava as frases novas
        reiniciar = []
        if asdict(novo.reconhecimento) != asdict(antigo.reconhecimento):
            reiniciar.append("reconhecimento de voz")
        if (novo.audio.microfone, novo.audio.saida) != (antigo.audio.microfone, antigo.audio.saida):
            reiniciar.append("microfone e saída de áudio")
        if asdict(novo.claude) != asdict(antigo.claude):
            for linha in self._linhas.todas():
                linha.ponte.info = ("", "")
            self._emitir_info_claude()  # o modelo novo é confirmado quando a sessão reabrir
            await self._parar_tudo()
            await self._esperar_turno()
            await self._descansar_todas()  # reabre com as opções novas
            if not self._em_espera:
                await self._preaquecer_claude()
        mensagem = "Configurações aplicadas."
        if reiniciar:
            mensagem += " Reinicie o app para aplicar: " + ", ".join(reiniciar) + "."
        self._emitir(ev.Aviso(mensagem))
        self._atualizar_estado()

    # ================================================================== falas do usuário
    def _ao_ouvir_fala(self, fala: Fala) -> None:  # thread do ouvinte
        if self._loop is not None and self._falas is not None:
            self._loop.call_soon_threadsafe(self._falas.put_nowait, fala)

    def _ao_nivel(self, nivel: float, gravando: bool) -> None:  # thread do ouvinte
        self._emitir(ev.NivelMicrofone(nivel, gravando and not self._em_espera))
        if gravando != self._gravando and self._loop is not None:
            self._loop.call_soon_threadsafe(self._definir_gravando, gravando)

    def _definir_gravando(self, gravando: bool) -> None:
        self._gravando = gravando
        if not gravando:
            # O corte da fala só acontece depois de `silencio_fim_ms` calado: a voz parou antes disso.
            self._fim_voz = time.monotonic() - self.cfg.audio.silencio_fim_ms / 1000
            if self._rascunho:
                self._adiar_envio()
        if self._rascunho:
            self._emitir_rascunho()
        self._atualizar_estado()

    async def _laco_falas(self) -> None:
        while True:
            fala = await self._falas.get()
            self._tratando_fala = True
            try:
                await self._tratar_fala(fala)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Falha ao tratar uma fala")
            finally:
                self._tratando_fala = False

    async def _tratar_fala(self, fala: Fala) -> None:
        try:
            await self._ouvir_fala(fala)
        finally:
            await self._fim_da_conferencia()

    async def _fim_da_conferencia(self) -> None:
        """O modelo preciso não confirmou o nome que o leve achou: volta a cochilar, sem mostrar nada."""
        conferindo, self._conferindo_nome = self._conferindo_nome, None
        if conferindo is ev.Estado.ESPERA:
            await self._entrar_em_espera()
        self._atualizar_estado()

    async def _ouvir_fala(self, fala: Fala) -> None:
        if not self._mic_ligado or not self._carregado:
            return
        comeco = fala.inicio_voz or fala.inicio  # quando a voz começou (sem o trecho guardado de antes)
        durante_fala = self._falando or comeco < self._fim_ultima_fala + 0.2
        texto_falado = self._texto_falando or self._ultima_fala
        acordado = self._acordado_sem_nome()
        esperando_voce = (
            self._aprovacao is not None
            or self._rota_pendente is not None  # "É o Kreux?": a resposta não precisa do nome
            or acordado  # acordado: toda fala é com ele (o eco da própria voz sai mais abaixo)
            or bool(self._rascunho)  # no meio de um pedido: a continuação não precisa do nome
            or (comeco <= self._janela_ate and not durante_fala)
            or (self._completa_pedido(comeco) and not durante_fala)
        )
        if not esperando_voce and self._reconhecedor.tem_modelo_rapido:
            # 1º estágio: o modelo leve, no processador, só procura o nome. A placa de vídeo fica livre.
            previa = await self._loop.run_in_executor(
                self._executor_stt,
                self._reconhecedor.transcrever_rapido,
                fala.audio,
                self._dica(),
                self.cfg.ativacao.nome,
            )
            texto_previa = previa.texto.strip()
            diagnostico.evento("stt", estagio="leve", tempo_s=round(previa.tempo_s, 3), audio_s=round(fala.duracao, 2))
            if not texto_previa:
                log.info("Modelo leve não entendeu nada (%.1f s de áudio).", fala.duracao)
                return
            if (durante_fala and parece_eco(texto_previa, texto_falado)):
                return
            if self._parada_leniente.eh_parada(texto_previa):
                log.info("Palavra de parar (modelo leve): %s", texto_previa)
                await self._dormir_agora()
                return
            deteccao_previa = self._detector_leniente.detectar(texto_previa)
            # Música e volume: o app faz sozinho, com ou sem o nome, sem acordar nem chamar o Claude.
            if await self._tentar_midia(deteccao_previa.comando if deteccao_previa.ativado else texto_previa):
                return
            if not deteccao_previa.ativado:
                log.info("Ouvi sem o nome (%.2f s, modelo leve): %s", previa.tempo_s, texto_previa)
                self._emitir(ev.FalaIgnorada(texto_previa, "não chamou pelo nome"))
                return
            log.info("Talvez o nome (%.2f s, modelo leve): %s", previa.tempo_s, texto_previa)
            # Parece o nome: voz e Claude Code já começam a carregar, em paralelo. Mas o modelo leve erra
            # (uma letra de música vira "Hércules"): só fica acordado se o modelo preciso confirmar o nome,
            # e só então a saudação toca.
            self._conferindo_nome = ev.Estado.ESPERA if self._em_espera else ev.Estado.OUVINDO
            self._acordar()
        # 2º estágio: o modelo principal transcreve com precisão (carrega antes, se estava em espera).
        self._acordando = not self._reconhecedor.principal_carregado
        self._transcrevendo = True
        self._atualizar_estado()
        # Palavra solta, sem contexto, o Whisper erra ("Sim." vira "Sänge."): numa resposta, ele recebe a
        # pergunta e as palavras esperadas.
        if self._aprovacao is not None:
            dica, palavras = f"{self._aprovacao.pergunta} Responda sim ou não.", "sim não pode"
        elif self._rota_pendente is not None:
            dica, palavras = f"{self._rota_pendente.pergunta} Responda sim ou não.", "sim não"
        elif fala.curta:
            dica, palavras = f"{self._ultima_fala} {self._dica()}".strip(), "sim não"
        else:
            dica, palavras = self._dica(), ""
        try:
            transcricao = await self._loop.run_in_executor(
                self._executor_stt, self._reconhecedor.transcrever, fala.audio, dica, palavras
            )
        finally:
            self._acordando = False
            self._transcrevendo = False
            self._atualizar_estado()
        texto = transcricao.texto.strip()
        diagnostico.evento(
            "stt", estagio="preciso", tempo_s=round(transcricao.tempo_s, 3), audio_s=round(fala.duracao, 2),
            confianca=round(transcricao.confianca, 2), chars=len(texto), texto=diagnostico.texto(texto),
        )
        if not texto:
            return
        log.info("Ouvi (%.2f s, confiança %.2f): %s", transcricao.tempo_s, transcricao.confianca, texto)
        if fala.curta and self._aprovacao is None and self._rota_pendente is None and interpretar_resposta(texto) is None:
            log.info("Fala curta ignorada (não parece uma resposta): %s", texto)  # tosse, estalo...
            return
        deteccao = self._detector.detectar(texto)
        if deteccao.ativado and self._conferindo_nome is not None:
            self._conferindo_nome = None  # confirmado: agora sim, acordou
            self._atualizar_estado()
        if durante_fala and parece_eco(texto, texto_falado):
            log.debug("Ignorado (eco da própria voz): %s", texto)
            return
        if self._parada.eh_parada(texto):
            log.info("Palavra de parar: %s", texto)
            await self._dormir_agora()
            return
        if self._aprovacao is None and await self._tentar_midia(deteccao.comando if deteccao.ativado else texto):
            return
        if self._conferindo_nome is not None:
            # O modelo leve achou o nome, o preciso não: alarme falso. Ignora a fala e volta como estava.
            log.info("Alarme falso (o modelo preciso não ouviu o nome): %s", texto)
            self._emitir(ev.FalaIgnorada(texto, "não chamou pelo nome"))
            return

        if self._aprovacao is not None:
            # O eco da própria voz já saiu acima (pelas palavras); um "sim" logo depois da pergunta vale.
            resposta = interpretar_resposta(deteccao.comando if deteccao.ativado else texto)
            self._emitir(ev.FalaUsuario(texto))
            if resposta is None:
                await self._falar("Não entendi. Responda sim ou não.")
                return
            self._resolver_aprovacao(self._aprovacao.id, resposta, False, "voz")
            return

        if self._rota_pendente is not None:
            resposta = interpretar_resposta(deteccao.comando if deteccao.ativado else texto)
            if resposta is not None:  # "sim" ou "não" para "É o Kreux?"
                self._emitir(ev.FalaUsuario(texto))
                self._responder_rota(resposta)
                return
            self._responder_rota(None)  # falou outra coisa: o pedido que estava na dúvida vai para a linha em foco

        # "O que o Kreux respondeu?", "o que chegou?" e o "sim" do resumo: lidos pelo app, sem chamar o Claude
        comando_falado = deteccao.comando if deteccao.ativado else texto
        if not self._rascunho and (
            await self._tentar_leitura(comando_falado)
            or await self._tentar_renovar(comando_falado)
            or await self._tentar_marcar(comando_falado)
        ):
            return

        if self._rascunho:  # continuação do pedido que você está falando (com ou sem o nome)
            self._receber_trecho(deteccao.comando if deteccao.ativado else texto)
            return
        if deteccao.ativado:
            await self._comando(deteccao.comando, origem="voz", texto_ouvido=texto, inicio_voz=comeco)
            return
        if acordado:  # mesmo por cima da resposta ou com o Claude ocupado (vira rascunho e depois fila)
            await self._comando(texto, origem="voz", texto_ouvido=texto, inicio_voz=comeco)
            return
        livre =(self.cfg.ativacao.modo == "continuo" or comeco <= self._janela_ate) and not self._pensando
        if (livre or self._completa_pedido(comeco)) and not durante_fala:
            await self._comando(texto, origem="voz", texto_ouvido=texto, inicio_voz=comeco)
            return
        self._emitir(ev.FalaIgnorada(texto, "não chamou pelo nome"))

    async def _tentar_midia(self, texto: str) -> bool:
        """Se a frase é só um comando de música ou volume, faz na hora e devolve True."""
        comando = midia.interpretar_midia(texto)
        if comando is None:
            return False
        acao, passos = comando
        log.info("Comando de mídia (%s): %s", acao, texto)
        ok = await midia.executar(acao, passos)
        if not ok:
            self._som("erro")
        return True

    def _acordado_sem_nome(self) -> bool:
        """O nome só acorda: acordado, ele assume que toda fala é com ele (até a palavra de parar)."""
        a = self.cfg.ativacao
        return a.modo == "continuo" or (a.nome_so_para_acordar and not self._em_espera)

    def _completa_pedido(self, comeco: float) -> bool:
        """Logo depois de mandar um pedido, antes de o Claude mexer em algo, dá para completá-lo sem o nome."""
        limite = self.cfg.ativacao.juntar_pedido_s
        return (
            self._pensando
            and limite > 0
            and bool(self._texto_turno)
            and not self._turno_agiu
            and self._aprovacao is None
            and comeco - self._inicio_turno <= limite
        )

    async def _comando(
        self, comando: str, origem: str, texto_ouvido: str = "", inicio_voz: float | None = None
    ) -> None:
        comando = (comando or "").strip()
        if comando and self._parada.eh_parada(comando):  # a única ordem que o app trata sozinho
            self._emitir(ev.FalaUsuario(texto_ouvido or comando, origem))
            await self._dormir_agora()
            return
        if origem != "voz" and await self._tentar_midia(comando):  # digitado na janela
            return
        self._acordar()
        saudando = self._tarefa_saudacao is not None and not self._tarefa_saudacao.done()
        if not comando:
            if saudando:
                return  # a saudação já convida você a falar e abre a conversa no fim
            if origem == "voz" and self._quer_saudar():
                self._tarefa_saudacao = asyncio.create_task(self._seguro(self._saudar(com_pedido=False)))
                return
            self._som("ativou")
            await self._esperar_pronto()
            if self.cfg.ativacao.responder_ao_chamado and not self._pensando and not self._falando:
                await self._falar("Pode falar.")
            self._abrir_janela()
            return
        if origem == "voz":
            # Falado: vira rascunho e só vai depois de um silêncio (ou da palavra de envio).
            self._receber_trecho(comando, inicio_voz=inicio_voz, cortar_fala=not saudando)
        elif self._deve_ir_para_a_musica(comando):
            diagnostico.evento("pedido_musica", origem=origem, chars=len(comando), texto=diagnostico.texto(comando))
            self._entregar_musica(comando, None, origem)
        else:
            self._emitir(ev.FalaUsuario(texto_ouvido or comando, origem))
            self._mandar_para_o_claude(comando)
        if not saudando and origem == "voz" and self._quer_saudar():
            self._tarefa_saudacao = asyncio.create_task(self._seguro(self._saudar(com_pedido=True)))

    # ================================================================== saudação
    def _quer_saudar(self) -> bool:
        quando = self.cfg.saudacao.quando
        comeco, self._comeco_de_sessao = self._comeco_de_sessao, False
        return quando == "sempre" or (quando == "acordar" and comeco)

    async def _saudar(self, com_pedido: bool) -> None:
        """Toca a saudação fixa (voz gravada + música). Não passa pelo Claude."""
        await self._esperar_pronto()
        montado = None
        if not self._voz_de_reserva:  # com a reserva, a gravação soaria diferente das respostas
            try:
                montado = await self._loop.run_in_executor(None, self._saudacoes.montar, com_pedido)
            except Exception:
                log.exception("Falha ao montar a saudação")
        if montado is None:  # frases ainda não gravadas: um cumprimento simples
            if not com_pedido:
                await self._falar("Pode falar.")
        else:
            audio, texto = montado
            await self._tocar_audio_falado(audio, TAXA_SAUDACAO, texto)
        self._abrir_janela()

    async def _gravar_saudacoes(self) -> None:
        """Grava as frases da saudação com a voz do app (uma vez; depois tocam na hora)."""
        if self.cfg.saudacao.quando == "nunca":
            return
        saudacoes = self._saudacoes
        await self._loop.run_in_executor(None, saudacoes.preparar_musica)  # compõe a vinheta antes da 1ª chamada
        await self._loop.run_in_executor(None, saudacoes.limpar)  # gravações de outra voz ou de frases antigas
        faltando = await self._loop.run_in_executor(None, saudacoes.faltando)
        if not faltando:
            return
        cfg_voz = self.cfg.voz
        motor = self._motor_voz or await self._loop.run_in_executor(self._executor_voz, voz.criar, cfg_voz, None)
        if not voz_confere(motor, cfg_voz):
            log.warning("Saudação não gravada: a voz escolhida não carregou.")
            return
        feitas = 0
        for texto in faltando:  # uma frase por vez: as falas do Claude não esperam a gravação inteira
            if saudacoes is not self._saudacoes:
                break  # a configuração mudou; a gravação nova cuida do resto
            feitas += await self._loop.run_in_executor(self._executor_voz, saudacoes.gravar, motor, [texto])
        log.info("Saudação: %d frases gravadas.", feitas)
        del motor
        if self._em_espera:
            _devolver_memoria_ao_windows()  # a voz carregada só para gravar já foi solta

    # ================================================================== rascunho (pedido falado ainda não enviado)
    def _receber_trecho(self, trecho: str, inicio_voz: float | None = None, cortar_fala: bool = False) -> None:
        """Junta um trecho falado ao pedido; ele vai depois de `espera_envio_s` calado ou da palavra de envio."""
        trecho, enviar = self._envio.separar(trecho)
        if trecho and eh_cancelamento(trecho):
            if self._rascunho:
                self._descartar_rascunho(avisar=True)
                return
            if self._pendentes:
                self._limpar_fila(avisar=True)
                return
        if trecho:
            if not self._rascunho:
                self._rascunho_inicio = inicio_voz if inicio_voz is not None else time.monotonic()
                self._rascunho_ate = 0.0
                if cortar_fala:
                    self._parar_fala()  # pedido novo por cima da resposta: ele para de falar e escuta
            self._rascunho.append(trecho)
        if not self._rascunho:
            return  # só o nome ou só "câmbio", sem nada para mandar
        if enviar or self.cfg.ativacao.espera_envio_s <= 0:
            self._enviar_rascunho()
            return
        self._adiar_envio()
        if self._tarefa_envio is None or self._tarefa_envio.done():
            self._tarefa_envio = asyncio.create_task(self._seguro(self._esperar_envio()), name="envio")
        self._emitir_rascunho()
        self._atualizar_estado()

    def _adiar_envio(self) -> None:
        """O prazo conta a partir do fim da sua última fala (ou de agora, se não houve fala há pouco)."""
        agora = time.monotonic()
        fim = self._fim_voz if agora - self._fim_voz < 10.0 else agora
        self._rascunho_ate = max(self._rascunho_ate, fim + float(self.cfg.ativacao.espera_envio_s))

    async def _esperar_envio(self) -> None:
        while self._rascunho:
            ocupado = self._gravando or self._tratando_fala or (self._falas is not None and not self._falas.empty())
            if ocupado or time.monotonic() < self._rascunho_ate:
                await asyncio.sleep(0.1)  # enquanto você fala (ou a fala é entendida), o prazo não corre
                continue
            self._enviar_rascunho()

    def _emitir_rascunho(self) -> None:
        texto = " ".join(self._rascunho)
        envia_em = 0.0 if self._gravando or not texto else self._rascunho_ate
        self._emitir(ev.Rascunho(texto, envia_em, self.cfg.ativacao.palavra_enviar))

    def _enviar_rascunho(self) -> None:
        if not self._rascunho:
            return
        pedido = " ".join(self._rascunho)
        inicio = self._rascunho_inicio
        self._rascunho.clear()
        self._rascunho_ate = 0.0
        self._emitir_rascunho()
        self._rotear_pedido(pedido, inicio)  # pelo nome do projeto, pelo assunto, ou a linha em foco
        self._atualizar_estado()

    def _descartar_rascunho(self, avisar: bool = False) -> None:
        if not self._rascunho:
            return
        log.info("Pedido descartado antes de ir: %s", " ".join(self._rascunho))
        self._rascunho.clear()
        self._rascunho_ate = 0.0
        self._emitir_rascunho()
        if avisar:
            self._som("ok")
            self._emitir(ev.Aviso("Pedido descartado. Ele não foi para o Claude."))
            self._abrir_janela()  # dá para falar de novo sem o nome
        self._atualizar_estado()

    # ================================================================== fila (pedidos com o Claude ocupado)
    def _emitir_fila(self, linha: Linha | None = None) -> None:
        linha = linha or self._foco
        self._emitir(ev.Fila(list(linha.pendentes), linha=linha.chave))
        self._publicar_linha(linha)

    def _limpar_fila(self, avisar: bool = False, linha: Linha | None = None) -> None:
        linha = linha or self._foco
        if not linha.pendentes:
            return
        linha.pendentes.clear()
        self._emitir_fila(linha)
        if avisar:
            self._som("ok")
            self._emitir(ev.Aviso("Fila esvaziada. O Claude continua só no pedido atual."))

    def _consumir_fila(self, linha: Linha) -> str:
        """Os pedidos que esperavam na fila viram um pedido só, que começa agora."""
        proximo = " ".join(texto for _id, texto in linha.pendentes)
        agora = time.monotonic()
        espera = agora - linha.fila_t0 if linha.fila_t0 else 0.0
        diagnostico.evento("fila", linha=linha.nome, espera_s=round(espera, 3), itens=len(linha.pendentes))
        linha.pedido_em = linha.fila_t0 or agora
        linha.fila_t0 = 0.0
        linha.pendentes.clear()
        self._emitir_fila(linha)
        return proximo

    def _tirar_da_fila(self, id_: str) -> None:
        for linha in self._linhas.todas():
            antes = len(linha.pendentes)
            linha.pendentes = [(i, t) for i, t in linha.pendentes if i != id_]
            if len(linha.pendentes) != antes:
                self._emitir_fila(linha)

    def _pode_juntar(self, comecou: float | None, linha: Linha | None = None) -> bool:
        """O pedido novo completa o atual? Só se começou logo depois dele e o Claude ainda não mexeu em nada."""
        linha = linha or self._foco
        limite = self.cfg.ativacao.juntar_pedido_s
        if limite <= 0 or not linha.texto_turno or linha.turno_agiu or self._aprovacao_da(linha):
            return False
        comecou = time.monotonic() if comecou is None else comecou
        return comecou - linha.inicio_turno <= limite

    def _aprovacao_da(self, linha: Linha) -> bool:
        """Esta linha está com alguma permissão esperando resposta?"""
        return any(a.linha in (None, linha) for a in self._aprovacoes)

    async def _interromper_para_juntar(self, linha: Linha | None = None) -> None:
        linha = linha or self._foco
        # Com o Claude Code ainda abrindo, interromper não faz nada: espera a pergunta sair e aí interrompe.
        prazo = time.monotonic() + 15.0
        while linha.refazer_com and linha.pensando and not linha.ponte.ocupado and time.monotonic() < prazo:
            await asyncio.sleep(0.2)
        if linha.refazer_com and linha.pensando:
            await linha.ponte.interromper()

    def _mandar_para_o_claude(
        self, comando: str, comecou: float | None = None, juntar: bool = True, linha: Linha | None = None
    ) -> None:
        """Entrega um pedido a uma linha (por padrão a em foco): ela começa na hora, ou anota na fila dela."""
        linha = linha or self._foco
        if linha.pensando or linha.aguardando_vaga or linha.renovando:
            if linha.refazer_com:  # já está sendo refeito: entra junto
                linha.refazer_com = f"{linha.refazer_com} {comando}"
                return
            if juntar and linha.pensando and not linha.renovando and self._pode_juntar(comecou, linha):
                linha.refazer_com = f"{linha.texto_turno} {comando}"
                log.info("[%s] Complemento do pedido: interrompo e mando tudo junto.", linha.nome)
                self._emitir(ev.Aviso("Juntei com o pedido anterior. Mando tudo de novo, junto."))
                asyncio.create_task(self._seguro(self._interromper_para_juntar(linha)), name="juntar")
                return
            linha.pendentes.append((uuid.uuid4().hex[:8], comando))
            linha.fila_t0 = linha.fila_t0 or time.monotonic()
            diagnostico.evento(
                "fila_entrada", linha=linha.nome, na_fila=len(linha.pendentes), chars=len(comando),
                ocupada_ha_s=round(time.monotonic() - linha.inicio_turno, 1) if linha.pensando else None,
                motivo_espera="pensando" if linha.pensando else "renovando" if linha.renovando else "vaga",
                musica=midia.eh_pedido_de_musica(comando), texto=diagnostico.texto(comando),
            )
            self._som("ok")
            self._emitir(ev.Aviso("Anotado. Mando para o Claude quando ele terminar."))
            self._emitir_fila(linha)
            return
        linha.pedido_em = time.monotonic()
        self._iniciar(comando, linha)

    def _iniciar(self, texto: str, linha: Linha) -> None:
        """Começa o turno de uma linha (a em foco usa a chamada de um argumento só, a de sempre)."""
        if linha is self._foco:
            self._iniciar_turno(texto)
        else:
            self._iniciar_turno(texto, linha)

    # ================================================================== turno com o Claude
    def _iniciar_turno(self, texto: str, linha: Linha | None = None) -> None:
        linha = linha or self._foco
        self._janela_ate = 0.0
        linha.texto_turno = texto
        linha.inicio_turno = time.monotonic()
        linha.turno_agiu = False
        linha.refazer_com = ""
        linha.pensando = True
        self._contador_turnos += 1
        linha.ordem_turno = self._contador_turnos
        linha.parada_s = max(0.0, linha.inicio_turno - linha.ultimo_uso)
        linha.ultimo_uso = linha.inicio_turno
        self._atualizar_estado()
        self._publicar_linha(linha)
        linha.tarefa_turno = asyncio.create_task(self._seguro(self._turno(texto, linha)), name=f"turno-{linha.nome}")

    async def _turno(self, texto: str, linha: Linha | None = None) -> None:
        linha = linha or self._foco
        chave = linha.chave
        inicio = time.monotonic()
        fim: EventoFim | None = None
        editados: list[str] = []
        medidas: dict = {"acoes": 0}  # diagnóstico: onde o tempo deste turno foi
        try:
            sessao_aberta = not linha.ponte.conectado
            t = time.perf_counter()
            if linha is not self._foco or self._foco_aberto:
                await self._abrir_linha(linha)  # a conversa dela (só na primeira vez)
                await self._renovar_ao_voltar(linha)  # parada há muito tempo e grande: conversa nova com a ficha
            medidas["abrir_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            tem_vaga = await self._garantir_vaga(linha)
            medidas["vaga_s"] = round(time.perf_counter() - t, 3)
            if not tem_vaga:
                diagnostico.evento("vaga", acao="sem_vaga", linha=linha.nome)
                linha.aguardando_vaga = texto
                self._emitir(ev.Aviso(f"Todas as {self.cfg.linhas.max_paralelas} linhas estão ocupadas; começo o {linha.nome} assim que uma terminar."))
                return
            self._som("pensando")
            self._emitir(ev.InicioResposta(linha=chave))
            self._ultima_narracao = inicio
            enviado_em = time.perf_counter()
            async for evento in linha.ponte.perguntar(texto):
                if "primeiro_s" not in medidas and isinstance(evento, (EventoTexto, EventoAcao)):
                    medidas["primeiro_s"] = round(time.perf_counter() - enviado_em, 3)
                if isinstance(evento, EventoAcao):
                    medidas["acoes"] += 1
                if isinstance(evento, EventoTexto):
                    visivel = texto_fala.sem_marcacao_de_fala(evento.texto)
                    if visivel:
                        self._emitir(ev.TextoClaude(visivel, linha=chave))
                elif isinstance(evento, EventoAcao):
                    if evento.ferramenta not in _SO_LEITURA:
                        linha.turno_agiu = True  # daqui em diante, um pedido novo vai para a fila
                    if evento.caminho:
                        editados.append(evento.caminho)
                    self._emitir(ev.AcaoClaude(evento.detalhe, evento.ferramenta, linha=chave))
                    self._narrar(evento.fala, inicio, linha)
                elif isinstance(evento, EventoInfo):
                    if linha is self._foco:
                        self._emitir_info_claude(evento.modelo, evento.permissao)
                elif isinstance(evento, EventoFim):
                    fim = evento
        finally:
            semvaga = bool(linha.aguardando_vaga)
            linha.pensando = False
            self._atualizar_estado()
            self._publicar_linha(linha)
        if semvaga:
            return
        if fim is None:
            fim = EventoFim("", None, time.monotonic() - inicio, None, "A resposta terminou sem resultado.")
        if fim.sessao:
            self._estado_salvo.guardar_sessao(linha.projeto.caminho, fim.sessao)
        self.historico.associar_sessao(fim.sessao, chave)
        if fim.custo_usd:
            linha.custo_usd += fim.custo_usd

        fala, visivel = texto_fala.extrair_fala(fim.texto_final)
        if not fala and visivel and not fim.erro:
            fala = texto_fala.resumo_falavel(visivel)
        login = bool(fim.erro) and eh_erro_de_login(fim.erro)
        if fim.erro:
            fala = (
                "O Claude Code precisa de login. As instruções estão na tela."
                if login
                else "Deu um problema com o Claude. Os detalhes estão na tela."
            )
        refazer, linha.refazer_com = linha.refazer_com, ""
        if fim.interrompido or refazer:
            fala = ""  # interrompido para juntar com o complemento: a resposta parcial não é falada
        if fim.erro:
            visivel = ""  # o texto cru do erro (em inglês) não é resposta; a explicação vai em fim.erro
        arquivos = self._arquivos_da_resposta(editados, visivel, linha)
        if visivel:
            linha.ultima_resposta = visivel
            linha.ultimos_arquivos = arquivos
        if not fim.interrompido and not fim.erro:
            self._guardar_ficha(atualizar_mecanica(self._ficha_da(linha), texto, editados, visivel, linha.turno_agiu))
        self._emitir(
            ev.FimResposta(
                fala, fim.duracao_s, fim.custo_usd, fim.erro, fim.interrompido, visivel, arquivos,
                linha=chave, projeto=linha.nome,
            )
        )
        diagnostico.evento(
            "turno", linha=chave, projeto=linha.nome, total_s=round(time.monotonic() - inicio, 3),
            atraso_s=round(max(0.0, linha.inicio_turno - linha.pedido_em), 3) if linha.pedido_em else None,
            sessao_aberta=sessao_aberta, chars=len(texto), texto=diagnostico.texto(texto),
            custo=fim.custo_usd, interrompido=fim.interrompido, erro=fim.erro or None, refeito=bool(refazer),
            sessao_s=round(fim.duracao_s, 3), tokens=linha.tokens, pct=linha.contexto_pct, **medidas,
        )
        if login:
            self._emitir(ev.LoginNecessario())
        if refazer and not login:
            linha.ultimo_uso = self._ultimo_uso = time.monotonic()
            linha.apos_turno = []  # o pedido inteiro, mandado de novo, pede de novo o que precisar
            self._iniciar(refazer, linha)
            return
        if fala:
            linha.ultima_fala = fala
            self._ultima_fala = fala
            self._enfileirar_resposta(linha, fala)
        elif not fim.interrompido:
            self._som("pronto")
        linha.ultimo_uso = self._ultimo_uso = time.monotonic()
        acoes, linha.apos_turno = linha.apos_turno, []
        if not fim.interrompido and not fim.erro:
            for acao in acoes:  # o que o Claude pediu ao app (conversa nova, desfazer, ajustar)
                try:
                    await acao()
                except Exception:
                    log.exception("Falha numa ação pedida pelo Claude")
        if linha.pensando:
            return  # a ação já mandou o resto do pedido para o Claude
        if not fim.erro:
            await self._cuidar_do_contexto(linha)  # mede o contexto e, se passou do limite, renova antes do próximo
        if linha.renovando or linha.pensando:
            return
        self._abrir_janela()
        if linha.pendentes:
            self._iniciar(self._consumir_fila(linha), linha)
        else:
            self._publicar_linha(linha)
        self._atender_vagas()

    # ================================================================== modo diagnóstico
    def _aplicar_diagnostico(self) -> None:
        """Liga ou desliga o modo diagnóstico conforme a configuração (log detalhado + registro de tempos)."""
        d = self.cfg.diagnostico
        if d.ligado and not diagnostico.ligado():
            arquivo = diagnostico.ligar(textos=d.gravar_textos)
            modulo_logs.definir_detalhado(True)
            diagnostico.evento(
                "sessao", versao=getattr(self, "_versao", None), max_paralelas=self.cfg.linhas.max_paralelas,
                renovar_pct=self.cfg.linhas.renovar_acima_pct, fundo=self.cfg.linhas.fundo_ao_terminar,
                memoria_externa=self._memoria_ligada(), modelo=self.cfg.claude.modelo, esforco=self.cfg.claude.esforco,
                projetos=len(self.projetos()) - 1,
            )
            log.info("Modo diagnóstico ligado: %s", arquivo)
        elif d.ligado:
            diagnostico._registro.textos = bool(d.gravar_textos)
        elif not d.ligado and diagnostico.ligado():
            diagnostico.desligar()
            modulo_logs.definir_detalhado(False)
            log.info("Modo diagnóstico desligado")

    async def _amostrador_diagnostico(self) -> None:
        """Com o diagnóstico ligado: mede quanto o controlador atrasa (travadas) e, de tempos em tempos, a memória."""
        atrasos: list[float] = []
        ultima = time.monotonic()
        while True:
            if not diagnostico.ligado():
                atrasos.clear()
                await asyncio.sleep(2.0)
                ultima = time.monotonic()
                continue
            antes = time.monotonic()
            await asyncio.sleep(0.5)
            atrasos.append(max(0.0, time.monotonic() - antes - 0.5))
            if time.monotonic() - ultima < max(1.0, float(self.cfg.diagnostico.intervalo_amostra_s)):
                continue
            ultima = time.monotonic()
            ordenados = sorted(atrasos)
            p95 = ordenados[int(0.95 * (len(ordenados) - 1))] if ordenados else 0.0
            filhos = await self._loop.run_in_executor(None, plataforma.processos_descendentes)
            claude = [mb for nome, mb in filhos if "claude" in nome.lower() or "node" in nome.lower()]
            linhas = self._linhas.todas()
            diagnostico.evento(
                "amostra", lag_p95_ms=round(p95 * 1000, 1), lag_max_ms=round((ordenados[-1] if ordenados else 0.0) * 1000, 1),
                ram_livre_gib=round(plataforma.memoria_livre_gib() or 0.0, 2) or None,
                app_mb=round(plataforma.memoria_do_app_mb() or 0.0, 1) or None,
                procs=len(claude), procs_mb=round(sum(claude), 1), filhos=len(filhos),
                conectadas=len(self._linhas.conectadas()), pensando=sum(1 for l in linhas if l.pensando),
                abertas=sum(1 for l in linhas if l.aberta), fila_voz=len(self._arbitro.pendentes()),
                aprovacoes=len(self._aprovacoes), falando=self._falando,
            )
            atrasos.clear()

    def marcar_momento(self, nota: str = "") -> None:
        """"Marca este momento" no diagnóstico (menu ou voz): o relatório mostra o que aconteceu em volta."""
        self._chamar(self._marcar_momento, nota)

    def _marcar_momento(self, nota: str = "") -> None:
        if not diagnostico.ligado():
            self._emitir(ev.Aviso("O modo diagnóstico está desligado (⚙ → Diagnóstico)."))
            return
        diagnostico.evento("marca", nota=nota or None, foco=self._foco.nome)
        self._som("ok")
        self._emitir(ev.Aviso("Momento marcado no diagnóstico."))

    async def _tentar_marcar(self, texto: str) -> bool:
        """"Marca isso", "anota um problema: demorou": só com o diagnóstico ligado; senão é um pedido normal."""
        if not diagnostico.ligado():
            return False
        nota = interpretar_marca(texto)
        if nota is None:
            return False
        self._marcar_momento(nota)
        self._enfileirar_fala(None, "Marcado.", Tipo.SISTEMA, prefixar=False)
        return True

    # ================================================================== contexto: ficha e renovação
    def _ficha_da(self, linha: Linha) -> Ficha:
        ficha = self._fichas_lidas.get(linha.chave)
        if ficha is None:
            ficha = self._fichas.ler(linha.chave, linha.nome, linha.projeto.caminho)
            self._fichas_lidas[linha.chave] = ficha
        return ficha

    def _guardar_ficha(self, ficha: Ficha) -> None:
        self._fichas_lidas[ficha.chave] = ficha
        self._fichas.salvar(ficha)

    async def _atualizar_contexto(self, linha: Linha) -> None:
        """Mede quanto do contexto da conversa da linha já foi usado (uma chamada local, sem gastar tokens)."""
        medir = getattr(linha.ponte, "uso_de_contexto", None)
        if medir is None:
            return
        try:
            uso = await asyncio.wait_for(medir(), 8)
        except Exception:  # noqa: BLE001
            return
        if uso is None:
            return
        linha.tokens, linha.contexto_pct = uso.tokens, uso.percentual
        self._publicar_linha(linha)

    def _limite_de_renovacao(self, linha: Linha) -> float:
        limite = float(self.cfg.linhas.renovar_acima_pct)
        if limite > 0 and (linha.nome == NOME_AREA_LIVRE or self._eh_a_linha_de_musica(linha)):
            limite = min(limite, 30.0)  # a conversa geral é de perguntas soltas: renova mais cedo
        return limite

    def _deve_renovar(self, linha: Linha, motivo: str) -> bool:
        c = self.cfg.linhas
        if linha.ocupada or linha.pensando or self._aprovacao_da(linha) or linha.tokens is None:
            return False
        if linha.tokens < int(c.renovar_min_tokens):
            return False  # conversa pequena: retomar sai barato, não vale renovar
        if motivo == "tamanho":
            limite = self._limite_de_renovacao(linha)
            return limite > 0 and linha.contexto_pct is not None and linha.contexto_pct >= limite
        if motivo == "inativa":
            minutos = float(c.renovar_inativa_min)
            return minutos > 0 and time.monotonic() - linha.ultimo_uso >= minutos * 60
        return False

    async def _cuidar_do_contexto(self, linha: Linha) -> None:
        """Entre dois turnos: mede o contexto da linha e, se passou do limite, renova antes do próximo pedido."""
        await self._atualizar_contexto(linha)
        if self._deve_renovar(linha, "tamanho"):
            await self._renovar_linha(linha, "tamanho")

    async def _renovar_linha(self, linha: Linha, motivo: str) -> None:
        """Pede à sessão (ainda quente) um resumo, fecha a sessão e a próxima conversa começa só com a ficha."""
        if linha.renovando or linha.pensando:
            return
        linha.renovando = True
        tokens_antes = linha.tokens
        self._publicar_linha(linha)
        ficha = self._ficha_da(linha)
        inicio = time.perf_counter()
        medidas: dict = {"ok": True}
        try:
            await self._memoria_externa(linha, motivo)  # a skill do usuário guarda o contexto antes (Fase 6)
            medidas["memoria_s"] = round(time.perf_counter() - inicio, 3)
            if linha.ponte.conectado:
                t = time.perf_counter()
                try:
                    texto, _fim = await asyncio.wait_for(linha.ponte.perguntar_interno(PROMPT_FICHA), 60)
                    mesclar_resumo_do_claude(ficha, texto)
                except Exception as erro:  # noqa: BLE001
                    medidas["ok"] = False
                    log.warning("[%s] Sem o resumo do Claude (%s): vale a ficha que o app já tem.", linha.nome, erro)
                    await linha.ponte.interromper()
                medidas["resumo_s"] = round(time.perf_counter() - t, 3)
            self._guardar_ficha(ficha)
            await self._abrir_conversa_renovada(linha, ficha, motivo, tokens_antes)
        except Exception:
            medidas["ok"] = False
            log.exception("[%s] Falha ao renovar o contexto", linha.nome)
        finally:
            linha.renovando = False
            self._publicar_linha(linha)
            diagnostico.evento(
                "renovacao", linha=linha.nome, motivo=motivo, tokens_antes=tokens_antes,
                total_s=round(time.perf_counter() - inicio, 3), **medidas,
            )
        self._seguir_fila_da_linha(linha)

    async def _abrir_conversa_renovada(self, linha: Linha, ficha: Ficha, motivo: str, tokens_antes: int | None) -> None:
        """Esquece a sessão antiga e deixa a ficha pronta para abrir a conversa nova."""
        await linha.ponte.esquecer_sessao()
        self._estado_salvo.esquecer_sessao(linha.projeto.caminho)
        linha.ponte.definir_nota(renderizar_para_prompt(ficha))
        ficha.geracao += 1
        self._guardar_ficha(ficha)
        linha.tokens, linha.contexto_pct = None, 0.0
        log.info("[%s] Contexto renovado (%s, era %s tokens)", linha.nome, motivo, tokens_antes)
        self._emitir(ev.LinhaRenovada(linha.chave, motivo, tokens_antes))
        if linha is self._foco and not self._em_espera and await self._garantir_vaga(linha):
            try:
                await linha.ponte.preaquecer()  # já abre a conversa nova
            except Exception as erro:  # noqa: BLE001
                log.warning("Falha ao reabrir a linha %s: %s", linha.nome, erro)

    async def _renovar_ao_voltar(self, linha: Linha) -> None:
        """A linha ficou parada muito tempo com a conversa grande: em vez de retomá-la (cache frio = preço cheio),
        abre uma conversa nova com a ficha. Sem pedir resumo (a sessão já estava fechada)."""
        c = self.cfg.linhas
        minutos = float(c.renovar_inativa_min)
        if (
            minutos <= 0
            or linha.ponte.conectado
            or not linha.aberta
            or linha.tokens is None
            or linha.tokens < int(c.renovar_min_tokens)
            or linha.parada_s < minutos * 60
        ):
            return
        log.info("[%s] Parada há muito tempo com a conversa grande: abro uma nova com a ficha.", linha.nome)
        await self._abrir_conversa_renovada(linha, self._ficha_da(linha), "inativa", linha.tokens)

    async def _renovar_linhas_paradas(self) -> None:
        for linha in self._linhas.conectadas():
            if self._deve_renovar(linha, "inativa"):
                await self._renovar_linha(linha, "inativa")

    def _seguir_fila_da_linha(self, linha: Linha) -> None:
        """Terminou a renovação: os pedidos que chegaram enquanto isso começam agora."""
        if linha.pendentes and not linha.pensando:
            self._iniciar(self._consumir_fila(linha), linha)

    # ================================================================== memória externa (a skill do usuário)
    def _memoria_ligada(self) -> bool:
        m = self.cfg.memoria_externa
        return bool(m.ligada and m.skill.strip())

    async def _memoria_externa(self, linha: Linha, motivo: str) -> None:
        """Pede ao agente da linha que use a skill do usuário para registrar o contexto (se a opção estiver ligada).

        Nunca atrapalha o que a chamou: falha, demora ou skill ausente só viram um aviso.
        """
        m = self.cfg.memoria_externa
        if not self._memoria_ligada() or not libera_o_motivo(m.quando, motivo):
            return
        ficha = self._ficha_da(linha)
        if motivo != "manual" and not ficha.alterada:
            return  # nada mudou desde o último registro: não gasta um turno à toa
        if not linha.ponte.conectado:
            if motivo != "manual" or not await self._garantir_vaga(linha):
                return  # linha em repouso: o que falta fica na ficha e sai no próximo registro (reabrir custaria caro)
            await linha.ponte.preaquecer()
        self._emitir(ev.Aviso(f"Registrando o contexto do {linha.nome} na memória externa…"))
        inicio = time.perf_counter()
        resultado = await registrar_na_memoria(
            linha.ponte, m, linha.nome, linha.projeto.caminho, motivo, [m.pasta_extra] if m.pasta_extra else []
        )
        diagnostico.evento(
            "memoria", linha=linha.nome, motivo=motivo, total_s=round(time.perf_counter() - inicio, 3),
            ok=resultado.ok, nada=resultado.nada or None, erro=resultado.erro or None,
        )
        if resultado.ok:
            ficha.alterada = False
            ficha.registrada_ate = agora_da_ficha()
            self._guardar_ficha(ficha)
            if resultado.nada:
                self._emitir(ev.Aviso(f"{linha.nome}: nada novo a registrar na memória externa."))
            else:
                destino = f" em {resultado.destino}" if resultado.destino else ""
                self._emitir(ev.Aviso(f"{linha.nome}: contexto registrado{destino}."))
        else:
            self._emitir(ev.Aviso(f"Não consegui registrar o {linha.nome} na memória externa: {resultado.erro}.", "erro"))

    def registrar_linha(self, chave: str) -> None:
        """Menu da barra lateral: registra o contexto desta linha na memória externa agora."""
        self._agendar(self._registrar_pela_chave(chave))

    async def _registrar_pela_chave(self, chave: str) -> None:
        linha = next((l for l in self._linhas.todas() if l.chave == chave), None)
        if linha is None or linha.ocupada or not self._memoria_ligada():
            return
        linha.renovando = True  # mesmo efeito de uma renovação: pedidos novos esperam o registro terminar
        self._publicar_linha(linha)
        try:
            await self._memoria_externa(linha, "manual")
        finally:
            linha.renovando = False
            self._publicar_linha(linha)
        self._seguir_fila_da_linha(linha)

    async def _registrar_ao_fechar(self) -> None:
        """Ao fechar o app: cada linha aberta com trabalho ainda não registrado guarda o contexto (com um teto de tempo)."""
        m = self.cfg.memoria_externa
        if not self._memoria_ligada() or not libera_o_motivo(m.quando, "fechar_app"):
            return
        alvos = [l for l in self._linhas.todas() if l.ponte.conectado and not l.pensando and self._ficha_da(l).alterada]
        if not alvos:
            return
        vagas = asyncio.Semaphore(max(1, int(self.cfg.linhas.max_paralelas)))

        async def um(linha: Linha) -> None:
            async with vagas:
                await self._memoria_externa(linha, "fechar_app")

        try:
            await asyncio.wait_for(asyncio.gather(*(um(l) for l in alvos), return_exceptions=True), float(m.espera_max_s))
        except asyncio.TimeoutError:
            log.warning("O registro da memória externa passou de %s s ao fechar; fechando assim mesmo.", m.espera_max_s)

    def renovar_linha(self, chave: str) -> None:
        """Menu da barra lateral ou voz: renova o contexto desta linha agora (se ela não estiver ocupada)."""
        self._agendar(self._renovar_pela_chave(chave))

    async def _renovar_pela_chave(self, chave: str) -> None:
        linha = next((l for l in self._linhas.todas() if l.chave == chave), None)
        if linha is None or linha.ocupada or self._aprovacao_da(linha):
            return
        if linha.ponte.conectado:
            await self._atualizar_contexto(linha)
            await self._renovar_linha(linha, "manual")
        else:
            await self._abrir_conversa_renovada(linha, self._ficha_da(linha), "manual", linha.tokens)

    async def _tentar_renovar(self, texto: str) -> bool:
        """"Renova o contexto" / "renova o contexto do Kreux": o app cuida, sem passar pelo Claude."""
        pedido = interpretar_renovacao(texto)
        if pedido is None:
            return False
        linha = self._foco
        if pedido:
            projeto = self._resolver_projeto(pedido)
            if projeto is None:
                return False
            linha = self._linhas.obter(projeto)
        if linha is None or not linha.aberta:
            self._enfileirar_fala(None, "Esse projeto ainda não tem conversa.", Tipo.SISTEMA, prefixar=False)
            return True
        if linha.ocupada:
            self._enfileirar_fala(None, f"O {linha.nome} está trabalhando. Peço de novo quando ele terminar.", Tipo.SISTEMA, prefixar=False)
            return True
        self._agendar(self._renovar_e_avisar(linha))
        return True

    async def _renovar_e_avisar(self, linha: Linha) -> None:
        await self._renovar_pela_chave(linha.chave)
        self._enfileirar_fala(None, f"Pronto, o contexto do {linha.nome} foi renovado.", Tipo.SISTEMA, prefixar=False)
    # ================================================================== a voz: quem fala e em que ordem
    def _enfileirar_resposta(self, linha: Linha, fala: str) -> None:
        """O fim de um turno vai para a fila da voz (o árbitro decide a hora e a ordem); a linha já segue em frente."""
        em_foco = linha is self._foco
        if self._eh_a_linha_de_musica(linha):  # "Tocando X": é a resposta ao que você acabou de pedir, em qualquer modo
            self._enfileirar_fala(linha, fala, Tipo.RESPOSTA, prefixar=False)
            return
        modo = self.cfg.linhas.fundo_ao_terminar
        if not em_foco:
            linha.resposta_nova = True
            linha.fala_guardada = fala
            self._publicar_linha(linha)
        if em_foco or modo == "falar":
            tipo, texto = Tipo.RESPOSTA, fala
        elif modo == "avisar":
            self._som("pronto")
            tipo, texto = Tipo.AVISO_FUNDO, f"{linha.nome} respondeu."
        else:
            self._som("pronto")
            return
        self._enfileirar_fala(linha, texto, tipo)

    def _enfileirar_fala(self, linha: Linha | None, texto: str, tipo: Tipo, prefixar: bool = True) -> ItemDeFala:
        item = ItemDeFala(
            self._arbitro.novo_id(),
            linha.chave if linha else "",
            linha.nome if linha else "",
            texto,
            tipo,
            time.monotonic(),
            linha.ordem_turno if linha else 0,
            prefixar=prefixar,
            pedido_em=linha.pedido_em if linha else 0.0,
        )
        self._arbitro.enfileirar(item)
        return item

    def _voz_ocupada_pelo_usuario(self) -> bool:
        """Você está falando ou ditando um pedido: a voz do assistente espera (a sua vez tem prioridade)."""
        return bool(
            self._gravando
            or self._rascunho
            or self._transcrevendo
            or self._tratando_fala
            or (self._falas is not None and not self._falas.empty())
        )

    async def _laco_arbitro(self) -> None:
        """Pergunta ao árbitro, de pouquinho em pouquinho, o que falar agora (só com a voz livre)."""
        while True:
            await asyncio.sleep(0.1)
            try:
                if self._voz_ocupada_pelo_usuario():
                    self._arbitro.pausar()
                else:
                    self._arbitro.retomar()
                if (
                    self._trava_fala is None
                    or self._trava_fala.locked()
                    or self._em_espera
                    or not self._carregado
                ):
                    continue
                aprovando = self._aprovacao is not None or self._rota_pendente is not None
                fala = self._arbitro.proximo(self._foco.chave, self._ultima_linha_falada)
                if fala is None:
                    continue
                if aprovando and fala.item.tipo is not Tipo.APROVACAO:
                    self._arbitro.reenfileirar(fala.item)  # a pergunta que espera resposta fala primeiro
                    await asyncio.sleep(0.2)
                    continue
                await self._falar_item(fala)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Falha no árbitro de fala")

    async def _falar_item(self, fala: Fala) -> None:
        item = fala.item
        geracao = self._arbitro.geracao
        self._emitir(ev.Falando(item.linha, item.projeto, fala.texto))
        comeco = time.monotonic()
        if item.tipo is Tipo.NARRACAO:
            await self._falar(fala.texto, se_livre=True)
        else:
            await self._falar(fala.texto)
        cortada = self._fala_cancelada
        diagnostico.evento(
            "fala", tipo_fala=item.tipo.name, linha=item.projeto or None, chars=len(fala.texto),
            espera_s=round(comeco - item.criado, 3), duracao_s=round(time.monotonic() - comeco, 3),
            ponta_a_ponta_s=round(comeco - item.pedido_em, 3) if item.pedido_em and item.tipo is Tipo.RESPOSTA else None,
            cortada=cortada, texto=diagnostico.texto(fala.texto),
        )
        linha = next((l for l in self._linhas.todas() if l.chave == item.linha), None)
        if cortada and item.tipo is Tipo.RESPOSTA and geracao == self._arbitro.geracao:
            self._arbitro.reenfileirar(item)  # você falou por cima: a resposta espera e sai depois, inteira
            return
        self._ultima_linha_falada = item.linha or self._ultima_linha_falada
        if item.interno:
            self._emitir(ev.Aviso(f"{len(self._arbitro.retidos)} respostas esperando. Diga \"sim\" para ouvir."))
            self._abrir_janela()  # "Quer ouvir?": dá para responder sem repetir o nome
        if linha is not None and item.tipo is Tipo.RESPOSTA and not cortada:
            linha.resposta_nova = False
            linha.fala_guardada = ""
            self._publicar_linha(linha)

    async def _tentar_leitura(self, texto: str) -> bool:
        """"O que o Kreux respondeu?", "o que chegou?", "sim" para o resumo: o app lê o que ficou guardado, sem Claude."""
        pedido = interpretar_leitura(texto, bool(self._arbitro.retidos))
        if pedido is None:
            return False
        if pedido.ouvir_retidas:
            self._arbitro.liberar_retidos()
            return True
        if pedido.adiar_retidas:
            descartadas = self._arbitro.descartar_retidos()
            log.info("%d respostas ficaram guardadas para depois", len(descartadas))
            self._enfileirar_fala(None, "Certo, ficam guardadas.", Tipo.SISTEMA, prefixar=False)
            return True
        if pedido.todas:
            novas = [l for l in self._linhas.todas() if l.resposta_nova and (l.fala_guardada or l.ultima_fala)]
            if not novas:
                self._enfileirar_fala(None, "Não tem nada novo.", Tipo.SISTEMA, prefixar=False)
                return True
            for linha in sorted(novas, key=lambda l: l.ordem_turno):
                self._enfileirar_fala(linha, linha.fala_guardada or linha.ultima_fala, Tipo.RESPOSTA)
                linha.resposta_nova = False  # já está na fila para ser ouvida: não conta de novo
                self._publicar_linha(linha)
            return True
        projeto = self._resolver_projeto(pedido.projeto)
        if projeto is None:
            return False  # não é um projeto que eu conheça: é uma pergunta para o Claude
        linha = self._linhas.obter(projeto)
        conteudo = (linha.fala_guardada or linha.ultima_fala) if linha is not None else ""
        if linha is not None and linha.pensando:
            self._enfileirar_fala(None, f"O {projeto.nome} ainda está trabalhando.", Tipo.SISTEMA, prefixar=False)
        elif conteudo:
            self._enfileirar_fala(linha, conteudo, Tipo.RESPOSTA)
            linha.resposta_nova = False
            self._publicar_linha(linha)
        elif pedido.so_se_tiver:
            return False
        else:
            self._enfileirar_fala(None, f"Ainda não tenho resposta do {projeto.nome}.", Tipo.SISTEMA, prefixar=False)
        return True
    def _arquivos_da_resposta(self, editados: list[str], texto: str, linha: Linha | None = None) -> list[str]:
        """Arquivos criados ou editados no turno, mais os que a resposta cita e que existem."""
        linha = linha or self._foco
        base = linha.projeto.caminho if (linha is not self._foco or self._foco_aberto) else None
        achados: list[str] = []
        vistos: set[str] = set()
        candidatos = []
        for caminho in editados:
            candidato = Path(caminho)
            if not candidato.is_absolute() and base:
                candidato = Path(base) / candidato
            candidatos.append(candidato)
        candidatos += [Path(c) for c in texto_fala.encontrar_caminhos(texto, base)]
        for candidato in candidatos:
            try:
                if not candidato.exists():
                    continue
                absoluto = str(candidato.resolve())
            except (OSError, ValueError):
                continue
            chave = os.path.normcase(absoluto)
            if chave not in vistos:
                vistos.add(chave)
                achados.append(absoluto)
        return achados[:10]

    def _narrar(self, frase: str, inicio_turno: float, linha: Linha | None = None) -> None:
        if linha is not None and linha is not self._foco:
            return  # só a linha em foco narra o progresso: as outras trabalham em silêncio
        if not frase or not self.cfg.claude.narrar_progresso or self._falando or self._aprovacao is not None:
            return
        agora = time.monotonic()
        if agora - inicio_turno < 6.0 or agora - self._ultima_narracao < 12.0:
            return
        self._ultima_narracao = agora
        self._enfileirar_fala(linha or self._foco, frase, Tipo.NARRACAO, prefixar=False)

    # ================================================================== permissões (uma fila para todas as linhas)
    @property
    def _aprovacao(self) -> _Aprovacao | None:
        """A pergunta da vez (a primeira da fila): é a que o "sim" e o "não" falados respondem."""
        return self._aprovacoes[0] if self._aprovacoes else None

    async def _pedir_permissao(
        self, ferramenta: str, entrada: dict, contexto, chave: str, linha: Linha | None = None, origem: str = ""
    ) -> tuple[bool, bool]:
        """O Claude de uma linha quer fazer algo que pede permissão. Várias linhas podem pedir ao mesmo tempo: as
        perguntas entram numa fila, a da vez é dita (com o nome do projeto) e as outras esperam, com botões na tela."""
        clausula, detalhe = texto_fala.descrever_pedido(ferramenta, entrada)
        pergunta = f"Posso {clausula}?"
        falada = pergunta
        if ferramenta in texto_fala.FERRAMENTAS_DE_COMANDO and detalhe and detalhe not in clausula:
            falada += " O comando está na tela."
        if origem:  # um pedido do app (ex.: memória externa), não do que o usuário falou
            detalhe = f"[{origem}] {detalhe}".strip()
            falada = f"Para a {origem}: {falada}"
        id_ = uuid.uuid4().hex[:8]
        aprovacao = _Aprovacao(id_, self._loop.create_future(), pergunta, linha)
        aprovacao.falada = falada
        aprovacao.ferramenta = ferramenta
        aprovacao.criada = time.monotonic()
        espera_max = float(self.cfg.linhas.aprovacao_fila_max_min) * 60
        if espera_max > 0:
            aprovacao.espera = self._loop.call_later(espera_max, self._aprovacao_expirou, id_, "fila")
        self._emitir(
            ev.PedidoAprovacao(
                id_, pergunta, detalhe, ferramenta, chave,
                linha=linha.chave if linha else "", projeto=linha.nome if linha else "",
            )
        )
        self._inserir_aprovacao(aprovacao)
        try:
            return await aprovacao.futuro
        finally:
            if aprovacao in self._aprovacoes:  # a resposta foi cancelada por fora (interrupção): fecha o cartão
                self._resolver_aprovacao(id_, False, False, "parar")

    def _inserir_aprovacao(self, aprovacao: _Aprovacao) -> None:
        """Entra no fim da fila. Exceção: uma pergunta da linha em foco passa na frente da que ainda nem foi dita."""
        primeira = self._aprovacao
        if (
            primeira is not None
            and aprovacao.linha is self._foco
            and primeira.linha is not self._foco
            and not self._fala_da_pergunta_comecou(primeira)
        ):
            self._arbitro.remover(primeira.item_id)
            if primeira.vez is not None:
                primeira.vez.cancel()
                primeira.vez = None
            primeira.falada_em = None  # volta a ser uma pergunta que ainda vai ser dita, na sua vez
            self._aprovacoes.insert(0, aprovacao)
        else:
            self._aprovacoes.append(aprovacao)
        self._promover_aprovacao()
        self._atualizar_estado()
        if aprovacao.linha is not None:
            self._publicar_linha(aprovacao.linha)

    def _fala_da_pergunta_comecou(self, aprovacao: _Aprovacao) -> bool:
        """A pergunta já saiu da fila da voz (está sendo dita ou já foi)? Aí ela não pode ser ultrapassada."""
        return aprovacao.falada_em is not None and not any(i.id == aprovacao.item_id for i in self._arbitro.pendentes())

    def _promover_aprovacao(self) -> None:
        """A primeira da fila vira a pergunta da vez: é dita e começa a contar o tempo para você responder."""
        if not self._aprovacoes:
            self._aceitar_respostas_curtas(self._janela_ate)
            return
        da_vez = self._aprovacoes[0]
        self._aceitar_respostas_curtas(math.inf)  # "sim" e "não" são curtos demais para o corte normal
        if da_vez.falada_em is not None:
            return
        da_vez.falada_em = time.monotonic()
        tempo = float(self.cfg.claude.tempo_aprovacao_s)
        if tempo > 0:
            da_vez.vez = self._loop.call_later(tempo, self._aprovacao_expirou, da_vez.id, "vez")
        texto = da_vez.falada
        varias = len([l for l in self._linhas.todas() if l.aberta]) > 1
        if da_vez.linha is not None and varias and self.cfg.linhas.falar_nome_do_projeto:
            texto = f"No {da_vez.linha.nome}: {texto}"
        item = self._enfileirar_fala(None, texto, Tipo.APROVACAO, prefixar=False)
        da_vez.item_id = item.id
        self._som("ativou")
        self._emitir(ev.AprovacaoDaVez(da_vez.id))

    def _aprovacao_expirou(self, id_: str, motivo: str) -> None:
        if not any(a.id == id_ for a in self._aprovacoes):
            return
        self._resolver_aprovacao(id_, False, False, "tempo esgotado")
        if motivo == "vez":
            self._enfileirar_fala(None, "Como você não respondeu, eu recusei.", Tipo.SISTEMA, prefixar=False)

    def _resolver_aprovacao(self, id_: str, aprovado: bool, sempre: bool, por: str) -> None:
        """Responde uma permissão (qualquer uma da fila: a voz responde a da vez, o clique responde qualquer uma)."""
        atual = next((a for a in self._aprovacoes if a.id == id_), None)
        if atual is None:
            return
        era_da_vez = self._aprovacoes[0] is atual
        self._aprovacoes.remove(atual)
        for relogio in (atual.vez, atual.espera):
            if relogio is not None:
                relogio.cancel()
        if not atual.futuro.done():
            atual.futuro.set_result((bool(aprovado), bool(sempre)))
        self._arbitro.remover(atual.item_id)
        agora = time.monotonic()
        diagnostico.evento(
            "aprovacao", linha=atual.linha.nome if atual.linha else None, ferramenta=atual.ferramenta, por=por,
            aprovado=bool(aprovado), espera_vez_s=round((atual.falada_em or agora) - atual.criada, 3),
            resposta_s=round(agora - atual.falada_em, 3) if atual.falada_em else None, fila=len(self._aprovacoes) + 1,
        )
        self._emitir(ev.AprovacaoResolvida(id_, bool(aprovado), por, linha=atual.linha.chave if atual.linha else ""))
        if era_da_vez:
            self._parar_fala()  # corta a pergunta que ainda estava sendo dita
        self._som("ok" if aprovado else "erro")
        self._promover_aprovacao()
        self._atualizar_estado()
        if atual.linha is not None:
            self._publicar_linha(atual.linha)
    # ================================================================== voz do assistente
    def _sintetizar(self, frase: str):
        audio = self._motor_voz.sintetizar(frase)
        return audio, self._motor_voz.taxa

    def _parar_fala(self) -> None:
        if self._falando:
            self._fala_cancelada = True
            self._reprodutor.parar()

    async def _tocar_audio_falado(self, audio, taxa: int, texto: str) -> None:
        """Toca um áudio pronto (a saudação) como se fosse fala: dá para interromper e não vira eco."""
        async with self._trava_fala:
            self._fala_cancelada = False
            self._falando = True
            self._texto_falando = texto
            self._atualizar_estado()
            try:
                self._reprodutor.tocar(audio, taxa)
                while self._reprodutor.tocando and not self._fala_cancelada:
                    await asyncio.sleep(0.04)
            finally:
                if self._fala_cancelada:
                    self._reprodutor.parar()
                self._falando = False
                self._texto_falando = ""
                self._fim_ultima_fala = time.monotonic()
                self._ultimo_uso = self._fim_ultima_fala
                self._atualizar_estado()

    async def _falar(self, texto: str, se_livre: bool = False) -> None:
        texto = (texto or "").strip()
        if not texto or self._trava_fala is None:
            return
        if se_livre and (self._trava_fala.locked() or self._motor_voz is None):
            return  # narração de progresso só quando a voz já está pronta
        if not await self._garantir_voz():
            return
        async with self._trava_fala:
            self._fala_cancelada = False
            self._falando = True
            self._texto_falando = texto
            self._atualizar_estado()
            try:
                frases = texto_fala.agrupar_frases(texto_fala.dividir_frases(texto)) or [texto]
                proxima = self._loop.run_in_executor(self._executor_voz, self._sintetizar, frases[0])
                for i in range(len(frases)):
                    audio, taxa = await proxima
                    if i + 1 < len(frases):
                        proxima = self._loop.run_in_executor(self._executor_voz, self._sintetizar, frases[i + 1])
                    if self._fala_cancelada:
                        break
                    self._reprodutor.tocar(audio, taxa)
                    if i + 1 < len(frases):
                        self._reprodutor.silencio(_PAUSA_ENTRE_TRECHOS_S)  # o Kokoro corta o silêncio das pontas
                while self._reprodutor.tocando and not self._fala_cancelada:
                    await asyncio.sleep(0.04)
            except Exception:
                log.exception("Falha ao falar")
                self._emitir(ev.Aviso("Não consegui falar a resposta (veja o log).", "erro"))
            finally:
                if self._fala_cancelada:
                    self._reprodutor.parar()
                self._falando = False
                self._texto_falando = ""
                self._fim_ultima_fala = time.monotonic()
                self._ultimo_uso = self._fim_ultima_fala
                self._atualizar_estado()
