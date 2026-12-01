"""Comandos de música e volume que o próprio app resolve, sem passar pelo Claude.

A música é controlada pelo painel de mídia do Windows (o mesmo das teclas de mídia), escolhendo o
app que está tocando: o YouTube Music no navegador, o Spotify... Nada de janela em primeiro plano,
então dá para usar com um jogo em tela cheia. O volume é o geral do Windows (teclas de volume).

No Linux a música vai pelo MPRIS (``playerctl``), que o Spotify, o VLC e os navegadores (YouTube
Music etc.) publicam, e o volume pelo PipeWire (``wpctl``) ou PulseAudio (``pactl``), com o
``amixer`` como último recurso.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import shutil
import subprocess
import sys
from datetime import datetime, timezone

from .ativacao import normalizar

log = logging.getLogger(__name__)

PROXIMA, ANTERIOR, PAUSAR, TOCAR, AUMENTAR, DIMINUIR = "proxima", "anterior", "pausar", "tocar", "aumentar", "diminuir"

_VERBOS = {
    PROXIMA: {"pula", "pular", "pule", "passa", "passar", "passe", "avanca", "avancar", "avance", "adianta",
              "adiantar", "adiante", "proxima", "proximo", "seguinte", "troca", "trocar", "troque", "muda", "mudar",
              "mude"},
    ANTERIOR: {"volta", "voltar", "volte", "anterior", "retorna", "retornar", "retorne"},
    PAUSAR: {"pausa", "pausar", "pause", "para", "parar", "pare"},
    TOCAR: {"toca", "tocar", "toque", "continua", "continuar", "continue", "solta", "soltar", "solte",
            "despausa", "despausar", "play", "retoma", "retomar", "retome"},
    AUMENTAR: {"aumenta", "aumentar", "aumente", "sobe", "subir", "suba", "alto", "aumentando"},
    DIMINUIR: {"abaixa", "abaixar", "abaixe", "baixa", "baixar", "baixe", "diminui", "diminuir", "diminua",
               "baixo", "abaixando"},
}
_MUSICA = {"musica", "musicas", "faixa", "som", "cancao", "video", "playlist"}
_VOLUME = {"volume", "som", "musica", "audio"}
_ENCHIMENTO = {"por", "favor", "o", "a", "e", "ai", "ok", "okay", "agora", "ja", "pra", "mim", "me", "pro",
               "da", "de", "do", "um", "uma", "pouco", "pouquinho", "ae", "mais", "essa", "esta", "isso", "outra",
               "tocando", "ta", "que", "pode", "vai", "muito", "bastante", "bem", "nessa", "no", "na"}
_MUITO = {"muito", "bastante", "bem"}
_POUCO = {"pouco", "pouquinho"}


def interpretar_midia(texto: str) -> tuple[str, int] | None:
    """("proxima", 1), ("aumentar", 5)... ou None quando a frase não é só um comando de música/volume.

    Só vale quando a frase inteira é o comando ("próxima música", "abaixa o volume"), como a palavra de
    parar: "o volume da reunião estava alto" é conversa e segue o caminho normal.
    """
    palavras = normalizar(texto).split()
    if not palavras or len(palavras) > 7:
        return None
    if palavras[0] == "para" and len(palavras) > 1 and palavras[1] not in {"a", "o"} | _MUSICA:
        return None  # "para de falar", "para com isso": não é pausar a música
    # "para" só é verbo no começo ("para a música"); no meio é preposição ("volume para baixo").
    restantes = [p for i, p in enumerate(palavras) if p not in _ENCHIMENTO and not (p == "para" and i > 0)]
    if not restantes or len(restantes) > 3:
        return None
    verbos = [acao for acao, formas in _VERBOS.items() if any(p in formas for p in restantes)]
    objetos = set(restantes)
    if "tocar" in objetos and ANTERIOR in verbos:  # "volta a tocar"
        return TOCAR, 1
    if set(verbos) == {TOCAR, PROXIMA}:  # "toca a próxima"
        verbos = [PROXIMA]
    if len(verbos) != 1:
        return None
    acao = verbos[0]
    formas = set().union(*(_VERBOS[v] for v in _VERBOS if v in (acao, TOCAR)))
    sobra = [p for p in restantes if p not in formas and p not in _MUSICA and p not in _VOLUME]
    if sobra:
        return None  # sobrou palavra que não é de comando: é outra coisa
    if acao in (AUMENTAR, DIMINUIR):
        if not objetos & _VOLUME:
            return None
        passos = 10 if set(palavras) & _MUITO else 2 if set(palavras) & _POUCO else 5
        return acao, passos
    if not objetos & _MUSICA and not (acao == PROXIMA and restantes[0] in {"proxima", "proximo"} and len(restantes) == 1):
        return None
    return acao, 1


# Pedidos de música que precisam do Claude (procurar e tocar uma faixa no Spotify ou no YouTube Music): não são
# comandos simples como "pausa", mas também não devem esperar o projeto em que o usuário está trabalhando.
_VERBOS_DE_TOCAR = {"toca", "toque", "tocar", "tocando"}  # "toca X" já é pedido de música por si só
_VERBOS_DE_COLOCAR = {"coloca", "coloque", "colocar", "poe", "ponha", "bota", "bote", "reproduz", "reproduza", "busca",
                      "procura", "procure", "abre", "abra"}
_PALAVRAS_DE_MUSICA = {"musica", "musicas", "cancao", "faixa", "playlist", "album", "spotify", "youtube", "som", "disco",
                       "banda", "cantor", "cantora", "clipe"}
_PALAVRAS_DE_CODIGO = {"arquivo", "arquivos", "pasta", "codigo", "funcao", "teste", "testes", "commit", "projeto",
                       "servidor", "tela", "botao", "banco", "api", "script", "build", "deploy", "branch", "erro",
                       "bug", "log", "logs", "terminal", "comando", "pagina", "componente", "rota", "tabela",
                       "documento", "readme", "config", "configuracao", "lib", "pacote", "modulo", "classe"}


def eh_pedido_de_musica(texto: str) -> bool:
    """A frase pede para tocar algo ("toque a música CLT", "coloca uma música no Spotify", "quero ouvir Djavan")?

    Conservador: na dúvida, é um pedido comum (segue para o projeto). "Toca" sozinho já basta, a não ser que a frase
    fale de código; "coloca/põe/bota" só valem junto de uma palavra de música.
    """
    palavras = normalizar(texto).split()
    if not palavras or len(palavras) > 18:
        return False
    conjunto = set(palavras)
    nome_de_musica = bool(conjunto & _PALAVRAS_DE_MUSICA)
    de_codigo = bool(conjunto & _PALAVRAS_DE_CODIGO)
    inicio = palavras[:3]
    if palavras[0] in {"quero", "queria", "vou", "vamos"} and any(p in {"ouvir", "escutar"} for p in palavras[1:3]):
        return not de_codigo or nome_de_musica
    if palavras[0] in {"ouve", "ouca", "escuta", "escute"} and nome_de_musica:
        return True
    if any(p in _VERBOS_DE_TOCAR for p in inicio):
        return nome_de_musica or not de_codigo
    if any(p in _VERBOS_DE_COLOCAR for p in inicio):
        return nome_de_musica and not (de_codigo and not conjunto & {"musica", "musicas", "spotify", "playlist", "youtube"})
    return False


# ------------------------------------------------------------------ execução
_VK_VOLUME = {AUMENTAR: 0xAF, DIMINUIR: 0xAE}  # cada toque muda 2% do volume do Windows
_VK_MIDIA = {PROXIMA: 0xB0, ANTERIOR: 0xB1, PAUSAR: 0xB3, TOCAR: 0xB3}
_KEYEVENTF_KEYUP = 0x0002


def _tecla(vk: int, vezes: int = 1) -> None:
    usuario = ctypes.windll.user32
    for _ in range(vezes):
        usuario.keybd_event(vk, 0, 0, 0)
        usuario.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


async def _sessao_midia(acao: str):
    """A sessão de mídia certa: a que está tocando (ou, para tocar, a pausada mais recente)."""
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Gerente
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status

    gerente = await Gerente.request_async()
    sessoes = list(gerente.get_sessions())
    tocando = [s for s in sessoes if s.get_playback_info().playback_status == Status.PLAYING]
    if tocando:
        return tocando[0]
    if acao in (TOCAR, ANTERIOR, PROXIMA):
        pausadas = [s for s in sessoes if s.get_playback_info().playback_status == Status.PAUSED]
        atual = gerente.get_current_session()
        if atual is not None and atual in pausadas:
            return atual
        if pausadas:
            return pausadas[0]
    return gerente.get_current_session()


# Os players (YouTube Music, Spotify...) usam o "voltar" para recomeçar a música quando ela já passou
# dos primeiros segundos; só o segundo toque vai para a anterior.
_RECOMECA_APOS_S = 3.0


def _segundos_tocados(sessao) -> float | None:
    """Em que ponto a música está agora (None se o app não informa)."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status

        linha = sessao.get_timeline_properties()
        if not linha.end_time.total_seconds():
            return None
        posicao = linha.position.total_seconds()
        if sessao.get_playback_info().playback_status == Status.PLAYING:  # a posição é a da última atualização
            posicao += max(0.0, (datetime.now(timezone.utc) - linha.last_updated_time).total_seconds())
        return posicao
    except Exception:
        return None


async def pausar_o_que_toca() -> int:
    """Pausa todo app que está tocando agora (para uma música nova não tocar junto). Devolve quantos pausou.

    Diferente de ``executar(PAUSAR)``, nunca cai na tecla de mídia: ela alterna tocar/pausar e, sem nada
    tocando, faria o contrário do que se quer."""
    if sys.platform != "win32":
        return 1 if await asyncio.to_thread(_executar_linux, PAUSAR, 1) else 0
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Gerente
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status

        gerente = await Gerente.request_async()
        pausados = 0
        for sessao in gerente.get_sessions():
            if sessao.get_playback_info().playback_status == Status.PLAYING and await sessao.try_pause_async():
                pausados += 1
                log.info("Música: pausei %s antes de tocar outra.", sessao.source_app_user_model_id)
        return pausados
    except Exception:
        log.exception("Não consegui pausar o que estava tocando.")
        return 0


async def executar(acao: str, passos: int = 1) -> bool:
    """Faz o comando. True se deu certo (ou pelo menos a tecla foi mandada)."""
    if sys.platform != "win32":
        return await asyncio.to_thread(_executar_linux, acao, passos)
    if acao in _VK_VOLUME:
        _tecla(_VK_VOLUME[acao], passos)
        return True
    try:
        sessao = await _sessao_midia(acao)
        if sessao is None:
            log.info("Nenhum app tocando música para %s.", acao)
            return False
        metodo = {
            PROXIMA: sessao.try_skip_next_async,
            ANTERIOR: sessao.try_skip_previous_async,
            PAUSAR: sessao.try_pause_async,
            TOCAR: sessao.try_play_async,
        }[acao]
        if acao == ANTERIOR:
            tocado = _segundos_tocados(sessao)
            if tocado is not None and tocado > _RECOMECA_APOS_S:  # o 1º toque só recomeçaria esta música
                await metodo()
                await asyncio.sleep(0.4)
        ok = bool(await metodo())
        log.info("Música: %s em %s (%s).", acao, sessao.source_app_user_model_id, "ok" if ok else "recusado")
        return ok
    except ImportError:
        log.warning("Pacotes winrt ausentes: usando as teclas de mídia.")
    except Exception:
        log.exception("Falha no painel de mídia do Windows: usando as teclas de mídia.")
    _tecla(_VK_MIDIA[acao])
    return True


# ------------------------------------------------------------------ Linux
def _rodar(*argumentos: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(list(argumentos), capture_output=True, text=True, timeout=5)
    except Exception as erro:
        log.debug("%s falhou: %s", argumentos[0], erro)
        return None


def _volume_linux(acao: str, passos: int) -> bool:
    porcento = max(1, passos * 2)  # mesmo passo das teclas de volume do Windows (2% por toque)
    sinal = "+" if acao == AUMENTAR else "-"
    if shutil.which("wpctl"):
        argumentos = ["wpctl", "set-volume"] + (["-l", "1.0"] if acao == AUMENTAR else [])
        r = _rodar(*argumentos, "@DEFAULT_AUDIO_SINK@", f"{porcento}%{sinal}")
        if r is not None and r.returncode == 0:
            return True
    if shutil.which("pactl"):
        r = _rodar("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{sinal}{porcento}%")
        if r is not None and r.returncode == 0:
            return True
    if shutil.which("amixer"):
        r = _rodar("amixer", "-q", "-D", "default", "sset", "Master", f"{porcento}%{sinal}")
        if r is not None and r.returncode == 0:
            return True
    log.warning("Não consegui mudar o volume: instale o wireplumber (wpctl) ou o pulseaudio-utils (pactl).")
    return False


def _player_linux(acao: str) -> str | None:
    """O player certo: o que está tocando (ou, para tocar/voltar/pular, o pausado)."""
    r = _rodar("playerctl", "-l")
    if r is None or r.returncode != 0:
        return None
    players = [linha.strip() for linha in r.stdout.splitlines() if linha.strip()]
    estados: dict[str, str] = {}
    for player in players:
        status = _rodar("playerctl", "-p", player, "status")
        estados[player] = status.stdout.strip() if status is not None and status.returncode == 0 else ""
    tocando = [p for p in players if estados[p] == "Playing"]
    if tocando:
        return tocando[0]
    if acao in (TOCAR, ANTERIOR, PROXIMA):
        pausados = [p for p in players if estados[p] == "Paused"]
        if pausados:
            return pausados[0]
    return players[0] if players else None


def _executar_linux(acao: str, passos: int) -> bool:
    if acao in (AUMENTAR, DIMINUIR):
        return _volume_linux(acao, passos)
    if not shutil.which("playerctl"):
        log.warning("Instale o playerctl para controlar a música (sudo apt install playerctl).")
        return False
    player = _player_linux(acao)
    if player is None:
        log.info("Nenhum app tocando música para %s.", acao)
        return False
    comando = {PROXIMA: "next", ANTERIOR: "previous", PAUSAR: "pause", TOCAR: "play"}[acao]
    if acao == ANTERIOR:
        posicao = _rodar("playerctl", "-p", player, "position")
        try:
            tocado = float(posicao.stdout.strip()) if posicao is not None and posicao.returncode == 0 else None
        except ValueError:
            tocado = None
        if tocado is not None and tocado > _RECOMECA_APOS_S:  # o 1º toque só recomeçaria esta música
            _rodar("playerctl", "-p", player, comando)
            import time

            time.sleep(0.4)
    r = _rodar("playerctl", "-p", player, comando)
    ok = r is not None and r.returncode == 0
    log.info("Música: %s em %s (%s).", acao, player, "ok" if ok else "recusado")
    return ok
