"""O assunto de cada projeto: palavras que costumam aparecer nele, para adivinhar para onde vai um pedido.

Sem chamar nenhum modelo: lê o que é barato (nomes de arquivos e pastas, o começo do README, o nome e a
descrição do package.json / pyproject.toml, os últimos pedidos) e compara por palavras em comum, dando mais peso
às palavras raras (uma palavra que existe em todos os projetos não ajuda a decidir).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
import tomllib
from collections import deque
from pathlib import Path
from typing import Iterable

from .ativacao import normalizar

log = logging.getLogger(__name__)

_IGNORAR = frozenset(
    {"node_modules", ".git", ".venv", "venv", "dist", "build", "__pycache__", ".next", ".idea", ".vscode", "target",
     "coverage", ".pytest_cache", ".mypy_cache", "site-packages"}
)
_PARADAS = frozenset(
    """a o as os um uma uns umas de do da dos das em no na nos nas por para pra pro com sem sobre entre que se e ou mas
    como mais menos muito muita ja nao sim ele ela eles elas eu voce vc me te lhe isso isto esse essa esses essas este
    esta estes estas aqui ali la ai ser estar ter fazer faz faca fazendo feito pode pedir quero queria preciso precisa
    favor agora depois antes ainda tambem so apenas tudo todo toda todos todas cada outro outra outros outras mesmo
    mesma coisa coisas algo alguma algum nada bom boa dia tarde noite arquivo arquivos pasta pastas projeto projetos
    abre abrir mostra mostrar lista listar roda rodar executa executar cria criar muda mudar ajusta ajustar arruma
    arrumar conserta consertar corrige corrigir olha ver veja diz dizer fala falar explica explicar le ler escreve
    escrever salva salvar apaga apagar procura procurar acha achar teste testes codigo app the and for with""".split()
)
_PALAVRA = re.compile(r"[a-z0-9]+")
_TAMANHO_MIN = 3
_RECENTES = 20  # pedidos lembrados por projeto
_VALIDADE_S = 600.0  # quanto tempo o que foi lido do disco vale


def palavras(texto: str) -> list[str]:
    """As palavras com sentido do texto: minúsculas, sem acento, sem as comuns demais. "meuApp" vira "meu", "app"."""
    separado = re.sub(r"([a-z])([A-Z])", r"\1 \2", texto or "")
    return [
        p
        for p in _PALAVRA.findall(normalizar(separado))
        if len(p) >= _TAMANHO_MIN and not p.isdigit() and p not in _PARADAS
    ]


class _Ficha:
    """Tudo o que se sabe sobre as palavras de um projeto."""

    def __init__(self) -> None:
        self.do_disco: dict[str, float] = {}
        self.lido_em = 0.0
        self.pedidos: deque[list[str]] = deque(maxlen=_RECENTES)


class Vocabulario:
    def __init__(self) -> None:
        self._fichas: dict[str, _Ficha] = {}

    # ------------------------------------------------------------------ leitura do disco (rodar fora do loop)
    def atualizar(self, caminho: str, nome: str = "", apelidos: Iterable[str] = (), forcar: bool = False) -> None:
        """Lê (de novo, se já passou a validade) o que o disco diz sobre o projeto. Nunca levanta erro."""
        ficha = self._fichas.setdefault(_chave(caminho), _Ficha())
        agora = time.monotonic()
        if not forcar and ficha.do_disco and agora - ficha.lido_em < _VALIDADE_S:
            return
        pesos: dict[str, float] = {}

        def somar(textos: Iterable[str], peso: float) -> None:
            for texto in textos:
                for palavra in palavras(texto):
                    pesos[palavra] = max(pesos.get(palavra, 0.0), peso)

        try:
            somar([nome, *apelidos, Path(caminho).name], 2.0)
            somar(_nomes_de_arquivos(caminho), 1.0)
            somar(_textos_de_documentacao(caminho), 1.0)
        except Exception as erro:  # noqa: BLE001
            log.debug("Não consegui ler o vocabulário de %s: %s", caminho, erro)
        ficha.do_disco = pesos
        ficha.lido_em = agora

    def registrar_pedido(self, caminho: str, texto: str) -> None:
        ficha = self._fichas.setdefault(_chave(caminho), _Ficha())
        encontradas = palavras(texto)
        if encontradas:
            ficha.pedidos.append(encontradas)

    def lembrar_pedidos(self, caminho: str, pedidos: Iterable[str]) -> None:
        """Os últimos pedidos que o app guardou entre uma execução e outra."""
        for pedido in pedidos:
            self.registrar_pedido(caminho, pedido)

    # ------------------------------------------------------------------ pontuação
    def pontuar_todos(self, texto: str, caminhos: Iterable[str]) -> dict[str, float]:
        """Nota do texto para cada projeto (mais alta = mais combina). Palavras em todos os projetos valem ~0."""
        caminhos = list(caminhos)
        dos_pedidos = set(palavras(texto))
        if not dos_pedidos or not caminhos:
            return {c: 0.0 for c in caminhos}
        vocabularios = {c: self._vocabulario(c) for c in caminhos}
        total = len(caminhos)
        notas: dict[str, float] = {}
        for caminho, vocab in vocabularios.items():
            nota = 0.0
            for palavra in dos_pedidos:
                peso = vocab.get(palavra)
                if peso is None:
                    continue
                em_quantos = sum(1 for v in vocabularios.values() if palavra in v)
                raridade = math.log((total + 1) / em_quantos) if total > 1 else 1.0
                nota += peso * raridade
            notas[caminho] = nota
        return notas

    def _vocabulario(self, caminho: str) -> dict[str, float]:
        ficha = self._fichas.get(_chave(caminho))
        if ficha is None:
            return {}
        vocab = dict(ficha.do_disco)
        for pedido in ficha.pedidos:
            for palavra in pedido:
                vocab[palavra] = max(vocab.get(palavra, 0.0), 1.5)
        return vocab


def _chave(caminho: str) -> str:
    return os.path.normcase(os.path.abspath(caminho))


def _nomes_de_arquivos(raiz: str, profundidade: int = 2, limite: int = 400) -> list[str]:
    """Nomes de pastas e arquivos (sem extensão) até a profundidade, ignorando o que é lixo de ferramenta."""
    achados: list[str] = []
    fila = [(raiz, 0)]
    while fila and len(achados) < limite:
        pasta, nivel = fila.pop(0)
        try:
            with os.scandir(pasta) as itens:
                for item in itens:
                    if item.name in _IGNORAR or item.name.startswith("."):
                        continue
                    achados.append(Path(item.name).stem)
                    if item.is_dir(follow_symlinks=False) and nivel + 1 < profundidade:
                        fila.append((item.path, nivel + 1))
                    if len(achados) >= limite:
                        break
        except OSError:
            continue
    return achados


def _textos_de_documentacao(raiz: str) -> list[str]:
    textos: list[str] = []
    base = Path(raiz)
    for nome in ("README.md", "README.rst", "README.txt", "README", "readme.md"):
        arquivo = base / nome
        if arquivo.is_file():
            try:
                with open(arquivo, encoding="utf-8", errors="ignore") as leitura:
                    textos.append(" ".join(leitura.readline() for _ in range(40)))
            except OSError:
                pass
            break
    pacote = base / "package.json"
    if pacote.is_file():
        try:
            dados = json.loads(pacote.read_text(encoding="utf-8", errors="ignore"))
            textos += [str(dados.get("name", "")), str(dados.get("description", ""))]
        except (OSError, ValueError):
            pass
    pyproject = base / "pyproject.toml"
    if pyproject.is_file():
        try:
            projeto = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="ignore")).get("project", {})
            textos += [str(projeto.get("name", "")), str(projeto.get("description", ""))]
        except (OSError, ValueError):
            pass
    return textos
