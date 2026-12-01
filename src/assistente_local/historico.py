"""Histórico das conversas.

Cada conversa vira um arquivo ``.jsonl`` (uma linha por mensagem) em
``dados/conversas/<projeto>/<data e hora>.jsonl``. A primeira linha descreve a conversa
(projeto, pasta e sessão do Claude Code). Assim o app mostra de novo a conversa quando
você volta a ela, e a janela "Conversas" lista todas, com opção de exportar como texto.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import caminhos
from . import eventos as ev
from .linha import chave_da_linha

log = logging.getLogger(__name__)


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _nome_de_pasta(nome: str) -> str:
    return re.sub(r'[<>:"/\\|?*\s]+', "_", nome).strip("._") or "projeto"


@dataclass
class ResumoConversa:
    arquivo: Path
    projeto: str
    caminho_projeto: str
    sessao: str | None
    inicio: datetime
    titulo: str
    mensagens: int
    atualizado: datetime  # última mensagem gravada


@dataclass
class _Conversa:
    """Uma conversa aberta (uma por linha de trabalho): o arquivo e o cabeçalho que será gravado nele."""

    arquivo: Path | None = None
    cabecalho: dict = field(default_factory=dict)


class Historico:
    def __init__(self, pasta: Path | None = None):
        self.pasta = pasta or (caminhos.pasta_dados() / "conversas")
        self.pasta.mkdir(parents=True, exist_ok=True)
        self._arquivo_indice = self.pasta / "indice.json"
        self._indice: dict[str, str] = self._ler_indice()
        self._trava = threading.Lock()
        self._abertas: dict[str, _Conversa] = {}  # chave da linha -> conversa aberta
        self._foco = ""  # chave da linha que recebe os eventos sem `linha`
        self._resumos: dict[Path, tuple[tuple[int, int], ResumoConversa]] = {}  # não relê o que não mudou

    # ------------------------------------------------------------------ conversas abertas (uma por linha)
    @property
    def arquivo_atual(self) -> Path | None:
        """O arquivo da conversa da linha em foco."""
        conversa = self._abertas.get(self._foco)
        return conversa.arquivo if conversa else None

    def definir_foco(self, chave: str) -> None:
        with self._trava:
            self._foco = chave

    def abrir(
        self, projeto: str, caminho_projeto: str, sessao: str | None, linha: str | None = None, focar: bool = True
    ) -> list[dict]:
        """Passa a gravar na conversa desta sessão (ou numa nova) e devolve o que já estava salvo.

        Cada linha de trabalho (projeto) tem a sua conversa aberta ao mesmo tempo; ``focar`` diz se esta
        passa a receber os eventos sem ``linha``.
        """
        chave = linha or chave_da_linha(caminho_projeto)
        conversa = _Conversa(
            None,
            {
                "tipo": "conversa",
                "projeto": projeto,
                "caminho_projeto": caminho_projeto,
                "sessao": sessao,
                "inicio": _agora(),
            },
        )
        with self._trava:
            if sessao and sessao in self._indice:
                arquivo = self.pasta / self._indice[sessao]
                if arquivo.is_file():
                    conversa.arquivo = arquivo
            self._abertas[chave] = conversa
            if focar or not self._foco:
                self._foco = chave
        if conversa.arquivo is None:
            return []  # o arquivo só é criado na primeira mensagem
        return [e for e in self.ler(conversa.arquivo) if e.get("tipo") not in ("conversa", "sessao")]

    def entradas(self, chave: str) -> list[dict]:
        """O que já está salvo na conversa aberta desta linha (sem reabrir nem criar nada)."""
        conversa = self._abertas.get(chave)
        if conversa is None or conversa.arquivo is None:
            return []
        return [e for e in self.ler(conversa.arquivo) if e.get("tipo") not in ("conversa", "sessao")]

    def fechar(self, chave: str) -> None:
        with self._trava:
            self._abertas.pop(chave, None)
            if self._foco == chave:
                self._foco = ""

    def associar_sessao(self, sessao: str | None, linha: str = "") -> None:
        if not sessao:
            return
        with self._trava:
            conversa = self._abertas.get(linha or self._foco)
            if conversa is None:
                return
            if conversa.cabecalho.get("sessao") == sessao and (conversa.arquivo is None or sessao in self._indice):
                return
            conversa.cabecalho["sessao"] = sessao
            if conversa.arquivo is not None:
                self._escrever(conversa, {"t": _agora(), "tipo": "sessao", "sessao": sessao})
                self._indexar(conversa, sessao)

    def registrar(self, entrada: dict, linha: str = "") -> None:
        with self._trava:
            conversa = self._abertas.get(linha or self._foco)
            if conversa is None or not conversa.cabecalho:
                return
            if conversa.arquivo is None:
                conversa.arquivo = self._novo_arquivo(conversa)
                self._escrever(conversa, conversa.cabecalho)
                if conversa.cabecalho.get("sessao"):
                    self._indexar(conversa, conversa.cabecalho["sessao"])
            self._escrever(conversa, {"t": _agora(), **entrada})

    def registrar_evento(self, evento: object) -> None:
        """Grava o que importa de cada evento do controlador, na conversa da linha dele."""
        linha = getattr(evento, "linha", "") or ""
        if isinstance(evento, ev.FalaUsuario):
            self.registrar({"tipo": "voce", "texto": evento.texto, "origem": evento.origem}, linha)
        elif isinstance(evento, ev.InicioResposta):
            self.registrar({"tipo": "inicio_resposta"}, linha)
        elif isinstance(evento, ev.TextoClaude):
            self.registrar({"tipo": "claude", "texto": evento.texto}, linha)
        elif isinstance(evento, ev.AcaoClaude):
            self.registrar({"tipo": "acao", "texto": evento.descricao, "ferramenta": evento.ferramenta}, linha)
        elif isinstance(evento, ev.FimResposta):
            self.registrar(
                {
                    "tipo": "fim",
                    "fala": evento.fala,
                    "duracao": round(evento.duracao_s, 1),
                    "custo": evento.custo_usd,
                    "erro": evento.erro,
                    "interrompida": evento.interrompida,
                    "arquivos": evento.arquivos,
                },
                linha,
            )
        elif isinstance(evento, ev.PedidoAprovacao):
            self.registrar(
                {"tipo": "pedido", "id": evento.id, "pergunta": evento.pergunta, "detalhe": evento.detalhe}, linha
            )
        elif isinstance(evento, ev.AprovacaoResolvida):
            self.registrar(
                {"tipo": "resposta_pedido", "id": evento.id, "aprovado": evento.aprovado, "por": evento.por}, linha
            )
        elif isinstance(evento, ev.Aviso) and evento.nivel == "erro":
            self.registrar({"tipo": "aviso", "texto": evento.mensagem, "nivel": "erro"})
        elif isinstance(evento, ev.LinhaRenovada):
            self.registrar({"tipo": "marco", "texto": f"Contexto renovado ({evento.motivo})"}, evento.chave)

    # ------------------------------------------------------------------ consulta
    def listar(self) -> list[ResumoConversa]:
        resumos = []
        for arquivo in self.pasta.glob("*/*.jsonl"):
            try:
                info = arquivo.stat()
            except OSError:
                continue
            marca = (info.st_mtime_ns, info.st_size)
            salvo = self._resumos.get(arquivo)
            if salvo is not None and salvo[0] == marca:
                resumos.append(salvo[1])
                continue
            entradas = self.ler(arquivo)
            if not entradas or entradas[0].get("tipo") != "conversa":
                continue
            cabecalho = entradas[0]
            sessao = cabecalho.get("sessao")
            for entrada in entradas:
                if entrada.get("tipo") == "sessao":
                    sessao = entrada.get("sessao") or sessao
            falas = [e for e in entradas if e.get("tipo") == "voce"]
            titulo = (falas[0].get("texto", "") if falas else "(sem mensagens)").strip()
            try:
                inicio = datetime.fromisoformat(cabecalho.get("inicio", ""))
            except ValueError:
                inicio = datetime.fromtimestamp(info.st_mtime)
            resumo = ResumoConversa(
                arquivo,
                cabecalho.get("projeto", arquivo.parent.name),
                cabecalho.get("caminho_projeto", ""),
                sessao,
                inicio,
                titulo[:140],
                sum(1 for e in entradas if e.get("tipo") in ("voce", "fim")),
                datetime.fromtimestamp(info.st_mtime),
            )
            self._resumos[arquivo] = (marca, resumo)
            resumos.append(resumo)
        return sorted(resumos, key=lambda r: r.inicio, reverse=True)

    def apagar_projeto(self, caminho_projeto: str) -> int:
        """Apaga as conversas salvas deste projeto (só as conversas: a pasta dele fica como está)."""

        def chave(caminho: str) -> str:
            return os.path.normcase(os.path.abspath(caminho))

        alvos = [
            r.arquivo for r in self.listar() if r.caminho_projeto and chave(r.caminho_projeto) == chave(caminho_projeto)
        ]
        apagadas = 0
        with self._trava:
            for arquivo in alvos:
                try:
                    arquivo.unlink()
                except OSError as erro:
                    log.warning("Não consegui apagar %s: %s", arquivo, erro)
                    continue
                apagadas += 1
                self._resumos.pop(arquivo, None)
                for conversa in self._abertas.values():
                    if conversa.arquivo == arquivo:
                        conversa.arquivo = None  # a próxima mensagem cria um arquivo novo
            self._indice = {s: a for s, a in self._indice.items() if (self.pasta / a).is_file()}
            self._salvar_indice()
        return apagadas

    @staticmethod
    def ler(arquivo: Path) -> list[dict]:
        entradas = []
        try:
            with open(arquivo, encoding="utf-8") as leitura:
                for linha in leitura:
                    linha = linha.strip()
                    if not linha:
                        continue
                    try:
                        entradas.append(json.loads(linha))
                    except ValueError:
                        continue
        except OSError as erro:
            log.warning("Não consegui ler %s: %s", arquivo, erro)
        return entradas

    def exportar_markdown(self, arquivo: Path) -> str:
        entradas = self.ler(arquivo)
        cabecalho = entradas[0] if entradas and entradas[0].get("tipo") == "conversa" else {}
        try:
            data = datetime.fromisoformat(cabecalho.get("inicio", "")).strftime("%d/%m/%Y %H:%M")
        except ValueError:
            data = ""
        linhas = [f"# Conversa · {cabecalho.get('projeto', '')} · {data}".rstrip(" ·"), ""]
        pedidos: dict[str, dict] = {}
        for entrada in entradas:
            tipo = entrada.get("tipo")
            if tipo == "voce":
                linhas += [f"**Você:** {entrada.get('texto', '')}", ""]
            elif tipo == "claude":
                linhas += ["**Claude:**", "", entrada.get("texto", ""), ""]
            elif tipo == "acao":
                linhas.append(f"> {entrada.get('texto', '')}")
            elif tipo == "fim":
                if entrada.get("erro"):
                    linhas += [f"*Erro: {entrada['erro']}*", ""]
                if entrada.get("fala"):
                    linhas += [f"🔊 *{entrada['fala']}*", ""]
                for caminho in entrada.get("arquivos") or []:
                    linhas.append(f"- `{caminho}`")
                linhas.append("")
            elif tipo == "pedido":
                pedidos[entrada.get("id", "")] = entrada
            elif tipo == "resposta_pedido":
                pedido = pedidos.pop(entrada.get("id", ""), {})
                resultado = "aprovado" if entrada.get("aprovado") else "negado"
                linhas += [f"*Permissão: {pedido.get('pergunta', '')} → {resultado}*", ""]
            elif tipo == "aviso":
                linhas += [f"*{entrada.get('texto', '')}*", ""]
        return "\n".join(linhas).strip() + "\n"

    # ------------------------------------------------------------------ arquivos
    def _novo_arquivo(self, conversa: _Conversa) -> Path:
        pasta = self.pasta / _nome_de_pasta(conversa.cabecalho.get("projeto", "projeto"))
        pasta.mkdir(parents=True, exist_ok=True)
        base = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        arquivo = pasta / f"{base}.jsonl"
        contador = 2
        while arquivo.exists():
            arquivo = pasta / f"{base}_{contador}.jsonl"
            contador += 1
        return arquivo

    def _escrever(self, conversa: _Conversa, entrada: dict) -> None:
        try:
            with open(conversa.arquivo, "a", encoding="utf-8") as saida:
                saida.write(json.dumps(entrada, ensure_ascii=False) + "\n")
        except OSError as erro:
            log.warning("Não consegui gravar a conversa em %s: %s", conversa.arquivo, erro)

    def _ler_indice(self) -> dict[str, str]:
        try:
            if self._arquivo_indice.is_file():
                dados = json.loads(self._arquivo_indice.read_text(encoding="utf-8"))
                if isinstance(dados, dict):
                    return {str(k): str(v) for k, v in dados.items()}
        except (OSError, ValueError) as erro:
            log.warning("Não consegui ler o índice das conversas: %s", erro)
        return {}

    def _indexar(self, conversa: _Conversa, sessao: str) -> None:
        if conversa.arquivo is None:
            return
        self._indice[sessao] = os.path.relpath(conversa.arquivo, self.pasta)
        self._salvar_indice()

    def _salvar_indice(self) -> None:
        try:
            temporario = self._arquivo_indice.with_suffix(".tmp")
            temporario.write_text(json.dumps(self._indice, ensure_ascii=False, indent=1), encoding="utf-8")
            temporario.replace(self._arquivo_indice)
        except OSError as erro:
            log.warning("Não consegui salvar o índice das conversas: %s", erro)
