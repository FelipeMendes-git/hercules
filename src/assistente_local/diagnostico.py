"""Modo diagnóstico: registra o que acontece (e quanto demora) para achar gargalos e ver o que ficou bom.

Ligado, o app grava uma linha por acontecimento em ``dados/diagnostico/<data e hora>.jsonl`` (pedido roteado, turno
de cada projeto, fala, permissão, renovação, uso de memória, travadas do app...) e deixa o log detalhado. Desligado,
tudo aqui custa quase nada (uma checagem). O relatório é gerado a partir desses arquivos:

    .venv\\Scripts\\python -m assistente_local.diagnostico            # relatório do último período
    .venv\\Scripts\\python -m assistente_local.diagnostico --tudo     # de todos os arquivos
"""

from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from . import caminhos

log = logging.getLogger(__name__)


# ====================================================================== gravação
class _Registro:
    def __init__(self) -> None:
        self._trava = threading.Lock()
        self._arquivo: Path | None = None
        self._saida = None
        self.textos = False  # grava também o começo do que foi falado/pedido (desligado: só tamanhos)
        self._captura: CapturaDeLog | None = None

    @property
    def ligado(self) -> bool:
        return self._saida is not None

    def ligar(self, pasta: Path | None = None, textos: bool = False) -> Path:
        with self._trava:
            self.textos = bool(textos)
            if self._saida is not None:
                return self._arquivo  # já ligado
            pasta = pasta or pasta_registros()
            pasta.mkdir(parents=True, exist_ok=True)
            self._arquivo = pasta / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.jsonl"
            self._saida = open(self._arquivo, "a", encoding="utf-8")  # noqa: SIM115
            self._captura = CapturaDeLog()
            logging.getLogger().addHandler(self._captura)
        self.evento("inicio", textos=self.textos)
        return self._arquivo

    def desligar(self) -> None:
        if not self.ligado:
            return
        self.evento("fim")
        with self._trava:
            if self._captura is not None:
                logging.getLogger().removeHandler(self._captura)
                self._captura = None
            try:
                self._saida.close()
            except OSError:
                pass
            self._saida = None

    def evento(self, tipo: str, **campos: Any) -> None:
        saida = self._saida
        if saida is None:
            return
        linha = {"t": datetime.now().isoformat(timespec="milliseconds"), "m": round(time.monotonic(), 3), "tipo": tipo}
        linha.update({k: v for k, v in campos.items() if v is not None})
        try:
            texto = json.dumps(linha, ensure_ascii=False, default=str)
            with self._trava:
                if self._saida is not None:
                    self._saida.write(texto + "\n")
                    self._saida.flush()
        except (OSError, ValueError, TypeError):
            pass  # o diagnóstico nunca pode atrapalhar o app

    @property
    def arquivo(self) -> Path | None:
        return self._arquivo


class CapturaDeLog(logging.Handler):
    """Copia avisos e erros do log do app para o registro do diagnóstico (para entrarem no relatório)."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            _registro.evento("log", nivel=record.levelname, nome=record.name, msg=record.getMessage()[:300])
        except Exception:  # noqa: BLE001
            pass


_registro = _Registro()


def pasta_registros() -> Path:
    return caminhos.pasta_dados() / "diagnostico"


def ligar(pasta: Path | None = None, textos: bool = False) -> Path:
    return _registro.ligar(pasta, textos)


def desligar() -> None:
    _registro.desligar()


def ligado() -> bool:
    return _registro.ligado


def arquivo_atual() -> Path | None:
    return _registro.arquivo if _registro.ligado else None


def evento(tipo: str, **campos: Any) -> None:
    """Registra um acontecimento (não faz nada com o diagnóstico desligado)."""
    if _registro._saida is not None:
        _registro.evento(tipo, **campos)


def texto(valor: str, limite: int = 80) -> str | None:
    """O começo do texto, só se o usuário deixou gravar textos; senão None (o campo nem é gravado)."""
    return (valor or "")[:limite] if _registro.textos else None


@contextmanager
def medir(tipo: str, **campos: Any) -> Iterator[dict[str, Any]]:
    """Mede um trecho: grava um evento com ``s`` (segundos) e o que o trecho puser no dicionário devolvido."""
    extras: dict[str, Any] = {}
    inicio = time.perf_counter()
    try:
        yield extras
    finally:
        evento(tipo, s=round(time.perf_counter() - inicio, 4), **campos, **extras)


def arquivos_de_registro(pasta: Path | None = None) -> list[Path]:
    pasta = pasta or pasta_registros()
    return sorted(pasta.glob("*.jsonl")) if pasta.is_dir() else []


# ====================================================================== relatório
def _ler(arquivos: list[Path]) -> list[dict]:
    eventos: list[dict] = []
    for arquivo in arquivos:
        try:
            with open(arquivo, encoding="utf-8") as leitura:
                for linha in leitura:
                    linha = linha.strip()
                    if not linha:
                        continue
                    try:
                        dado = json.loads(linha)
                    except ValueError:
                        continue
                    if isinstance(dado, dict) and "tipo" in dado:
                        dado["_arquivo"] = arquivo.name
                        eventos.append(dado)
        except OSError:
            continue
    return eventos


def _percentil(valores: list[float], p: float) -> float:
    ordenados = sorted(valores)
    if not ordenados:
        return 0.0
    posicao = (len(ordenados) - 1) * p
    baixo = int(posicao)
    alto = min(baixo + 1, len(ordenados) - 1)
    return ordenados[baixo] + (ordenados[alto] - ordenados[baixo]) * (posicao - baixo)


class Estatistica:
    def __init__(self, valores: list[float]) -> None:
        self.valores = [v for v in valores if v is not None]
        self.n = len(self.valores)
        self.mediana = statistics.median(self.valores) if self.valores else 0.0
        self.p95 = _percentil(self.valores, 0.95)
        self.maximo = max(self.valores) if self.valores else 0.0
        self.soma = sum(self.valores)


def _nums(eventos: list[dict], tipo: str, campo: str, **filtro: Any) -> list[float]:
    return [
        float(e[campo])
        for e in eventos
        if e["tipo"] == tipo and campo in e and all(e.get(k) == v for k, v in filtro.items())
    ]


def _segundos(valor: float) -> str:
    return f"{valor * 1000:.0f} ms" if valor < 1 else f"{valor:.1f} s"


# Cada regra: (id, limite, o que significa passar do limite, o que tentar). Medidas em segundos, salvo dito.
_LIMITES = {
    "ponta_a_ponta": 12.0,
    "abrir": 5.0,
    "vaga": 2.0,
    "fila": 20.0,
    "fala_espera": 3.0,
    "travada_p95_ms": 150.0,
    "travada_max_ms": 1500.0,
    "ram_livre_gib": 1.5,
    "duvida": 0.20,
    "stt_preciso": 3.0,
    "decisao_ms": 50.0,
    "renovacao": 30.0,
    "aprovacao": 60.0,
    "corte": 0.30,
}


def _linhas_de_tabela(titulo: str, estat: Estatistica, unidade: str = "s") -> str | None:
    if not estat.n:
        return None
    if unidade == "ms":
        f = lambda v: f"{v:.0f} ms"  # noqa: E731
    else:
        f = _segundos
    return f"| {titulo} | {estat.n} | {f(estat.mediana)} | {f(estat.p95)} | {f(estat.maximo)} |"


def resumir(arquivos: list[Path]) -> str:
    """O relatório em Markdown: números, o que foi bem e o que precisa melhorar."""
    eventos = _ler(arquivos)
    if not eventos:
        return "# Relatório do diagnóstico\n\nNenhum registro encontrado. Ligue o modo diagnóstico em ⚙ → Diagnóstico e use o app.\n"
    eventos.sort(key=lambda e: (e["t"], e["m"]))
    inicio, fim = eventos[0]["t"], eventos[-1]["t"]
    sessoes = [e for e in eventos if e["tipo"] == "inicio"]
    por_tipo = Counter(e["tipo"] for e in eventos)
    sessoes_info = [e for e in eventos if e["tipo"] == "sessao"]

    turnos = [e for e in eventos if e["tipo"] == "turno"]
    falas = [e for e in eventos if e["tipo"] == "fala"]
    pedidos = [e for e in eventos if e["tipo"] == "pedido"]
    amostras = [e for e in eventos if e["tipo"] == "amostra"]
    linhas_vistas = {e.get("linha") for e in turnos if e.get("linha")}
    custo = sum(float(e.get("custo") or 0) for e in turnos)

    stats = {
        "stt_leve": Estatistica(_nums(eventos, "stt", "tempo_s", estagio="leve")),
        "stt_preciso": Estatistica(_nums(eventos, "stt", "tempo_s", estagio="preciso")),
        "decisao": Estatistica([float(e["decisao_ms"]) for e in pedidos if "decisao_ms" in e]),
        "fila": Estatistica(_nums(eventos, "fila", "espera_s")),
        "atraso": Estatistica(_nums(eventos, "turno", "atraso_s")),
        "abrir": Estatistica(_nums(eventos, "turno", "abrir_s")),
        "vaga": Estatistica(_nums(eventos, "turno", "vaga_s")),
        "primeiro": Estatistica(_nums(eventos, "turno", "primeiro_s")),
        "turno": Estatistica(_nums(eventos, "turno", "total_s")),
        "ponta": Estatistica(_nums(eventos, "fala", "ponta_a_ponta_s")),
        "fala_espera": Estatistica(_nums(eventos, "fala", "espera_s")),
        "fala_duracao": Estatistica(_nums(eventos, "fala", "duracao_s")),
        "aprov_vez": Estatistica(_nums(eventos, "aprovacao", "espera_vez_s")),
        "aprov_resp": Estatistica(_nums(eventos, "aprovacao", "resposta_s")),
        "renovacao": Estatistica(_nums(eventos, "renovacao", "total_s")),
        "memoria": Estatistica(_nums(eventos, "memoria", "total_s")),
    }
    travadas_p95 = Estatistica([float(e["lag_p95_ms"]) for e in amostras if "lag_p95_ms" in e])
    travadas_max = Estatistica([float(e["lag_max_ms"]) for e in amostras if "lag_max_ms" in e])
    ram = Estatistica([float(e["ram_livre_gib"]) for e in amostras if "ram_livre_gib" in e])
    procs = Estatistica([float(e["procs"]) for e in amostras if "procs" in e])
    procs_mb = Estatistica([float(e["procs_mb"]) for e in amostras if "procs_mb" in e])
    app_mb = Estatistica([float(e["app_mb"]) for e in amostras if "app_mb" in e])
    conectadas = Estatistica([float(e["conectadas"]) for e in amostras if "conectadas" in e])

    motivos = Counter(e.get("motivo", "?") for e in pedidos)
    pedidos_de_musica = [e for e in eventos if e["tipo"] == "pedido_musica"]
    entradas_na_fila = [e for e in eventos if e["tipo"] == "fila_entrada"]
    musica_na_fila = [e for e in entradas_na_fila if e.get("musica")]
    projetos_conhecidos = [e.get("projetos") for e in sessoes_info if e.get("projetos") is not None]
    duvidas = [e for e in eventos if e["tipo"] == "rota_duvida"]
    duvidas_sim = sum(1 for e in duvidas if e.get("resposta") == "sim")
    n_pedidos = max(1, len(pedidos))
    taxa_duvida = len(duvidas) / n_pedidos
    cortadas = sum(1 for e in falas if e.get("cortada"))
    taxa_corte = cortadas / max(1, len(falas))
    frias = [e for e in turnos if e.get("sessao_aberta")]
    erros_turno = [e for e in turnos if e.get("erro")]
    interrompidos = sum(1 for e in turnos if e.get("interrompido"))
    vagas = Counter(e.get("acao", "?") for e in eventos if e["tipo"] == "vaga")
    renovacoes = [e for e in eventos if e["tipo"] == "renovacao"]
    registros = [e for e in eventos if e["tipo"] == "memoria"]
    registros_ruins = [e for e in registros if not e.get("ok", True)]

    L: list[str] = ["# Relatório do diagnóstico", ""]
    L.append(f"Período: {inicio[:16].replace('T', ' ')} → {fim[:16].replace('T', ' ')} · {len(sessoes)} sessão(ões) · "
             f"{len(arquivos)} arquivo(s)")
    L.append(
        f"{len(pedidos)} pedidos falados/digitados · {len(turnos)} turnos do Claude em {len(linhas_vistas)} projeto(s) · "
        f"{len(falas)} falas do app · custo somado dos turnos: US$ {custo:.2f}"
    )
    L.append("")

    # ---------------------------------------------------------------- tempos
    L += ["## Tempos", "", "| Medida | Quantas | Mediana | 95% ficam abaixo de | Maior |", "|---|---|---|---|---|"]
    tabela = [
        ("Reconhecimento: modelo leve (procurar o nome)", stats["stt_leve"], "s"),
        ("Reconhecimento: modelo preciso (transcrever)", stats["stt_preciso"], "s"),
        ("Decidir para qual projeto vai o pedido", stats["decisao"], "ms"),
        ("Pedido esperando na fila do projeto", stats["fila"], "s"),
        ("Do pedido até o turno começar", stats["atraso"], "s"),
        ("Abrir a conversa do projeto (só na 1ª vez)", stats["abrir"], "s"),
        ("Esperar vaga para abrir o Claude Code", stats["vaga"], "s"),
        ("Do envio até o Claude fazer a primeira coisa", stats["primeiro"], "s"),
        ("Turno inteiro do Claude", stats["turno"], "s"),
        ("Resposta esperando a voz ficar livre", stats["fala_espera"], "s"),
        ("Do pedido até o app começar a falar", stats["ponta"], "s"),
        ("Duração das falas", stats["fala_duracao"], "s"),
        ("Permissão esperando a vez de ser perguntada", stats["aprov_vez"], "s"),
        ("Permissão: da pergunta até a sua resposta", stats["aprov_resp"], "s"),
        ("Renovar o contexto de um projeto", stats["renovacao"], "s"),
        ("Registrar na memória externa", stats["memoria"], "s"),
        ("Travadas do app (atraso do controlador)", travadas_p95, "ms"),
    ]
    linhas = [t for t in (_linhas_de_tabela(nome, est, un) for nome, est, un in tabela) if t]
    L += linhas or ["| (sem dados ainda) | | | | |"]
    L.append("")

    # ---------------------------------------------------------------- roteamento
    L += ["## Para onde foi cada pedido", ""]
    if pedidos:
        rotulos = {
            "foco": "projeto em foco (sem pista)", "geral": "conversa geral", "nome_dito": "nome dito antes do pedido",
            "citado": "nome citado no meio da frase", "assunto": "adivinhado pelo assunto", "duvida": "ficou em dúvida",
            "teclado": "digitado na janela",
        }
        for motivo, n in motivos.most_common():
            L.append(f"- {rotulos.get(motivo, motivo)}: {n} ({n / n_pedidos:.0%})")
        if pedidos_de_musica:
            L.append(f"- pedidos de música (conversa própria, sem esperar o projeto): {len(pedidos_de_musica)}")
        if duvidas:
            L.append(f"- perguntas \"é o X?\": {len(duvidas)} (você confirmou em {duvidas_sim})")
    else:
        L.append("Nenhum pedido registrado.")
    L.append("")

    # ---------------------------------------------------------------- recursos
    L += ["## Memória e processos", ""]
    if amostras:
        L.append(f"- Memória livre do computador: mínimo {ram.valores and min(ram.valores):.1f} GiB, mediana {ram.mediana:.1f} GiB")
        if procs.n:
            L.append(f"- Processos do Claude Code abertos: até {procs.maximo:.0f} ao mesmo tempo, ocupando até {procs_mb.maximo:.0f} MB")
        if conectadas.n:
            L.append(f"- Linhas com o Claude Code aberto: até {conectadas.maximo:.0f}")
        if app_mb.n:
            L.append(f"- Memória do próprio app: mediana {app_mb.mediana:.0f} MB, máxima {app_mb.maximo:.0f} MB")
    else:
        L.append("Sem amostras de recursos.")
    if vagas:
        L.append("- Vagas: " + ", ".join(f"{n}× {a}" for a, n in vagas.most_common()))
    L.append(f"- Renovações de contexto: {len(renovacoes)}" + (f" · registros na memória externa: {len(registros)}" if registros else ""))
    L.append("")

    # ---------------------------------------------------------------- marcações
    marcas = [e for e in eventos if e["tipo"] == "marca"]
    if marcas:
        L += ["## Momentos que você marcou", ""]
        for marca in marcas:
            hora = marca["t"][11:19]
            L.append(f"- **{hora}** {marca.get('nota') or '(sem nota)'}")
            vizinhos = [
                e for e in eventos
                if e["tipo"] in ("turno", "fala", "log", "pedido") and abs(e["m"] - marca["m"]) <= 30
            ]
            for v in vizinhos[:6]:
                L.append(f"  - {v['t'][11:19]} {_descrever(v)}")
        L.append("")

    # ---------------------------------------------------------------- avisos e erros
    registros_log = [e for e in eventos if e["tipo"] == "log"]
    if registros_log or erros_turno:
        L += ["## Avisos e erros", ""]
        for (nivel, nome, msg), n in Counter((e.get("nivel"), e.get("nome"), e.get("msg", "")[:140]) for e in registros_log).most_common(12):
            L.append(f"- {n}× [{nivel}] {nome}: {msg}")
        for e in erros_turno[:5]:
            L.append(f"- turno com erro em {e.get('projeto', '?')}: {str(e.get('erro'))[:140]}")
        L.append("")

    # ---------------------------------------------------------------- avaliação
    bem: list[str] = []
    ruim: list[str] = []

    def julgar(estat: Estatistica, limite: float, bom: str, mau: str, sugestao: str, usar_p95: bool = True, unidade: str = "s") -> None:
        if not estat.n:
            return
        valor = estat.p95 if usar_p95 else estat.mediana
        if valor <= limite:
            bem.append(bom)
        else:
            f = (lambda v: f"{v:.0f} ms") if unidade == "ms" else _segundos
            ruim.append(f"**{mau}** (95% ficam abaixo de {f(valor)}; limite de conforto {f(limite)}). {sugestao}")

    julgar(stats["ponta"], _LIMITES["ponta_a_ponta"], "O app começa a responder logo depois do pedido.",
           "Demora entre o pedido e a primeira fala",
           "Olhe qual etapa pesa: o Claude (primeira coisa), abrir a sessão, esperar vaga ou a voz ocupada.")
    julgar(stats["abrir"], _LIMITES["abrir"], "Abrir a conversa de um projeto é rápido.",
           "Abrir a conversa de um projeto demora",
           "Deixe mais linhas abertas (⚙ → Linhas → Projetos ao mesmo tempo) e aumente o tempo para descansar um projeto parado.")
    julgar(stats["vaga"], _LIMITES["vaga"], "Quase nunca falta vaga para abrir o Claude Code.",
           "Esperar vaga para abrir o Claude Code",
           "Aumente \"Projetos ao mesmo tempo\" se a memória deixar, ou diminua a memória livre mínima.")
    julgar(stats["fila"], _LIMITES["fila"], "Pedidos não ficam presos atrás de turnos longos.",
           "Pedidos esperando muito na fila de um projeto",
           "Um turno longo segura os pedidos seguintes do mesmo projeto: considere dividir o trabalho ou falar de outro projeto.")
    julgar(stats["fala_espera"], _LIMITES["fala_espera"], "A voz não fica congestionada.",
           "Respostas esperando a voz ficar livre",
           "Muitas respostas juntas: use \"resumir quando acumular\" ou o modo \"só avisar\" para projetos em segundo plano.")
    julgar(stats["stt_preciso"], _LIMITES["stt_preciso"], "O reconhecimento de voz é rápido.",
           "Reconhecimento de voz lento",
           "Confira se a placa de vídeo está sendo usada (⚙ → Reconhecimento) ou use um modelo menor.")
    julgar(stats["decisao"], _LIMITES["decisao_ms"], "Decidir o projeto de cada pedido é instantâneo.",
           "Decidir o projeto está lento", "Muitos projetos grandes: reduza as pastas em ⚙ → Projetos.", unidade="ms")
    julgar(stats["renovacao"], _LIMITES["renovacao"], "Renovar o contexto é rápido.",
           "Renovar o contexto demora", "O resumo do Claude está lento: desligue a memória externa nesse momento ou renove mais cedo.")
    julgar(stats["aprov_resp"], _LIMITES["aprovacao"], "As permissões são respondidas rápido.",
           "Demora para responder permissões",
           "Se são muitas, troque o modo de permissões (⚙ → Claude) para algo que pergunte menos.")
    if travadas_p95.n:
        if travadas_p95.p95 <= _LIMITES["travada_p95_ms"] and travadas_max.maximo <= _LIMITES["travada_max_ms"]:
            bem.append("O app não travou: o controlador respondeu sem atrasos perceptíveis.")
        else:
            ruim.append(
                f"**O controlador do app travou** (atraso típico {travadas_p95.p95:.0f} ms, pior {travadas_max.maximo:.0f} ms). "
                "É um gargalo dentro do app: veja os eventos próximos dos picos no arquivo .jsonl (tipo \"amostra\")."
            )
    if ram.n:
        if min(ram.valores) >= _LIMITES["ram_livre_gib"]:
            bem.append(f"Sempre sobrou memória (mínimo {min(ram.valores):.1f} GiB livres).")
        else:
            ruim.append(
                f"**A memória livre chegou a {min(ram.valores):.1f} GiB.** Diminua \"Projetos ao mesmo tempo\" ou o tempo "
                "para descansar um projeto parado, ou feche outros programas."
            )
    if pedidos:
        if taxa_duvida <= _LIMITES["duvida"]:
            bem.append("O app quase sempre acerta para qual projeto vai o pedido." if motivos else "")
        else:
            ruim.append(
                f"**Muitas dúvidas de projeto** ({taxa_duvida:.0%} dos pedidos). Cadastre as grafias que o reconhecimento "
                "erra em ⚙ → Linhas, ou fale o nome do projeto mais perto do começo da frase."
            )
    if falas:
        if taxa_corte <= _LIMITES["corte"]:
            bem.append("As falas raramente são cortadas.")
        else:
            ruim.append(f"**{taxa_corte:.0%} das falas foram cortadas** (você falou por cima ou parou). Respostas muito longas?")
    if turnos and not erros_turno:
        bem.append("Nenhum turno do Claude terminou com erro.")
    elif erros_turno:
        ruim.append(f"**{len(erros_turno)} turno(s) terminaram com erro** (veja \"Avisos e erros\").")
    if interrompidos and turnos and interrompidos / len(turnos) > 0.3:
        ruim.append(f"**{interrompidos} turnos foram interrompidos** ({interrompidos / len(turnos):.0%}): pedidos mudando de ideia no meio?")
    if registros_ruins:
        ruim.append(f"**{len(registros_ruins)} registro(s) na memória externa falharam**: {registros_ruins[0].get('erro', '')}.")
    elif registros:
        bem.append("A memória externa registrou sem falhas.")
    if frias and len(frias) / max(1, len(turnos)) > 0.35 and len(turnos) >= 6:
        ruim.append(
            f"**{len(frias)} de {len(turnos)} turnos precisaram abrir a sessão antes** (cada abertura soma segundos): "
            "os projetos estão descansando antes de você voltar a eles."
        )
    if projetos_conhecidos and max(projetos_conhecidos) == 0:
        ruim.append(
            "**O app não conhece nenhum projeto seu**, então o roteador só enxerga a Área livre e todo pedido cai no "
            "projeto em foco. Em ⚙ → Projetos, adicione a pasta onde ficam os seus projetos (por exemplo C:\\projetos)."
        )
    if musica_na_fila:
        espera = max(float(e.get("ocupada_ha_s") or 0) for e in musica_na_fila)
        ruim.append(
            f"**{len(musica_na_fila)} pedido(s) de música ficaram na fila** atrás de um projeto ocupado (até {_segundos(espera)} "
            "esperando). Música deveria ir para a conversa própria: confira ⚙ → Linhas."
        )
    if entradas_na_fila:
        ocupadas = [float(e["ocupada_ha_s"]) for e in entradas_na_fila if e.get("ocupada_ha_s") is not None]
        if len(entradas_na_fila) >= 3 and ocupadas and max(ocupadas) > 60:
            ruim.append(
                f"**{len(entradas_na_fila)} pedidos entraram na fila** de um projeto já ocupado (um turno chegou a "
                f"{_segundos(max(ocupadas))}). Para algo urgente, fale de outro projeto: cada um trabalha em paralelo."
            )
    bem = [b for b in bem if b]

    L += ["## O que foi bem", ""] + ([f"- {b}" for b in bem] or ["- (sem dados suficientes para dizer)"]) + [""]
    L += ["## O que melhorar", ""] + ([f"- {r}" for r in ruim] or ["- Nada fora do normal nos números deste período."]) + [""]
    L += ["---", f"Eventos lidos: {len(eventos)} · " + ", ".join(f"{t} {n}" for t, n in por_tipo.most_common(8)), ""]
    return "\n".join(L)


def _descrever(e: dict) -> str:
    tipo = e["tipo"]
    if tipo == "turno":
        return f"turno de {e.get('projeto', '?')}: {_segundos(float(e.get('total_s', 0)))}" + (" (erro)" if e.get("erro") else "")
    if tipo == "fala":
        return f"fala ({e.get('tipo_fala', '?')}) esperou {_segundos(float(e.get('espera_s', 0)))}"
    if tipo == "pedido":
        return f"pedido roteado ({e.get('motivo', '?')}) para {e.get('projeto', '?')}"
    if tipo == "log":
        return f"[{e.get('nivel')}] {e.get('msg', '')[:100]}"
    return tipo


def gerar_relatorio(tudo: bool = False, pasta: Path | None = None) -> tuple[str, Path | None]:
    """O texto do relatório e o arquivo onde ele foi salvo (ao lado dos registros)."""
    arquivos = arquivos_de_registro(pasta)
    if not tudo and arquivos:
        arquivos = arquivos[-1:]
    texto_relatorio = resumir(arquivos)
    destino = None
    if arquivos:
        destino = (pasta or pasta_registros()) / f"relatorio-{datetime.now():%Y-%m-%d_%H-%M-%S}.md"
        try:
            destino.write_text(texto_relatorio, encoding="utf-8")
        except OSError:
            destino = None
    return texto_relatorio, destino


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m assistente_local.diagnostico", description="Relatório do modo diagnóstico")
    parser.add_argument("--tudo", action="store_true", help="junta todos os arquivos (o padrão é só o mais recente)")
    parser.add_argument("--pasta", type=Path, default=None, help="pasta dos registros (padrão: dados/diagnostico)")
    args = parser.parse_args(argv)
    relatorio, destino = gerar_relatorio(args.tudo, args.pasta)
    try:  # o console do Windows costuma ser cp1252 e não escreve "→" nem acentos de todo jeito
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    print(relatorio)
    if destino:
        print(f"\n(relatório salvo em {destino})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
