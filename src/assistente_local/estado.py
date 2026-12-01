"""O que o app lembra entre execuções: o projeto atual e a conversa de cada projeto."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from . import caminhos

log = logging.getLogger(__name__)


def _chave(caminho: str) -> str:
    return os.path.normcase(os.path.abspath(caminho))


def _chave_do_nome(caminho: str) -> str:
    """As grafias aprendidas valem pelo NOME da pasta do projeto, não pelo caminho: "C:\\projetos\\kreux" no Windows e
    "/home/ana/projetos/kreux" no Linux são o mesmo projeto, e o que o app aprendeu num serve no outro."""
    partes = [p for p in re.split(r"[\\/]", (caminho or "").rstrip("\\/")) if p]
    return "nome:" + (partes[-1].casefold() if partes else "")


class Estado:
    def __init__(self, caminho: Path | None = None):
        self._caminho = caminho or caminhos.arquivo_estado()
        self._dados: dict = {"projeto_atual": "", "sessoes": {}, "apelidos": {}, "pedidos": {}}
        try:
            if self._caminho.is_file():
                lido = json.loads(self._caminho.read_text(encoding="utf-8"))
                if isinstance(lido, dict):
                    self._dados.update(lido)
        except (OSError, ValueError) as erro:
            log.warning("Não consegui ler %s: %s", self._caminho, erro)
        for campo in ("sessoes", "apelidos", "pedidos"):
            if not isinstance(self._dados.get(campo), dict):
                self._dados[campo] = {}

    @property
    def projeto_atual(self) -> str:
        return str(self._dados.get("projeto_atual") or "")

    @projeto_atual.setter
    def projeto_atual(self, caminho: str) -> None:
        self._dados["projeto_atual"] = caminho
        self._salvar()

    def sessao(self, caminho_projeto: str) -> str | None:
        return self._dados["sessoes"].get(_chave(caminho_projeto)) or None

    def guardar_sessao(self, caminho_projeto: str, sessao: str) -> None:
        if sessao and self._dados["sessoes"].get(_chave(caminho_projeto)) != sessao:
            self._dados["sessoes"][_chave(caminho_projeto)] = sessao
            self._salvar()

    def esquecer_sessao(self, caminho_projeto: str) -> None:
        if self._dados["sessoes"].pop(_chave(caminho_projeto), None):
            self._salvar()

    # ------------------------------------------------------------------ grafias aprendidas do nome de cada projeto
    def apelidos_aprendidos(self, caminho_projeto: str) -> list[str]:
        """Jeitos de escrever o nome do projeto que o reconhecimento de voz já errou e o usuário confirmou."""
        achados: list[str] = []
        for chave in (_chave_do_nome(caminho_projeto), _chave(caminho_projeto)):  # a segunda: arquivos de versões antigas
            lista = self._dados["apelidos"].get(chave, [])
            if isinstance(lista, list):
                achados += [str(a) for a in lista if str(a) not in achados]
        return achados

    def aprender_apelido(self, caminho_projeto: str, grafia: str, maximo: int = 12) -> bool:
        grafia = " ".join((grafia or "").split())
        if not grafia:
            return False
        atuais = self.apelidos_aprendidos(caminho_projeto)
        if any(a.casefold() == grafia.casefold() for a in atuais):
            return False
        atuais.append(grafia)
        self._dados["apelidos"][_chave_do_nome(caminho_projeto)] = atuais[-maximo:]
        self._dados["apelidos"].pop(_chave(caminho_projeto), None)  # a forma antiga (por caminho) foi absorvida
        self._salvar()
        return True

    def esquecer_apelido(self, caminho_projeto: str, grafia: str) -> None:
        atuais = self.apelidos_aprendidos(caminho_projeto)
        restantes = [a for a in atuais if a.casefold() != grafia.casefold()]
        if len(restantes) != len(atuais):
            self._dados["apelidos"].pop(_chave(caminho_projeto), None)
            if restantes:
                self._dados["apelidos"][_chave_do_nome(caminho_projeto)] = restantes
            else:
                self._dados["apelidos"].pop(_chave_do_nome(caminho_projeto), None)
            self._salvar()

    def esquecer_todos_os_apelidos(self) -> None:
        if self._dados["apelidos"]:
            self._dados["apelidos"] = {}
            self._salvar()

    # ------------------------------------------------------------------ últimos pedidos de cada projeto (assunto)
    def ultimos_pedidos(self, caminho_projeto: str) -> list[str]:
        lista = self._dados["pedidos"].get(_chave(caminho_projeto), [])
        return [str(p) for p in lista] if isinstance(lista, list) else []

    def guardar_pedido(self, caminho_projeto: str, texto: str, maximo: int = 20) -> None:
        texto = " ".join((texto or "").split())[:300]
        if not texto:
            return
        lista = self.ultimos_pedidos(caminho_projeto)
        lista.append(texto)
        self._dados["pedidos"][_chave(caminho_projeto)] = lista[-maximo:]
        self._salvar()

    def _salvar(self) -> None:
        try:
            self._caminho.parent.mkdir(parents=True, exist_ok=True)
            temporario = self._caminho.with_suffix(".tmp")
            temporario.write_text(json.dumps(self._dados, ensure_ascii=False, indent=2), encoding="utf-8")
            temporario.replace(self._caminho)
        except OSError as erro:
            log.warning("Não consegui salvar %s: %s", self._caminho, erro)
