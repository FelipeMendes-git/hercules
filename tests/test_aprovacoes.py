"""A fila de permissões: várias linhas pedindo ao mesmo tempo, uma pergunta da vez, respostas por voz ou clique."""

import asyncio

from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto
from test_envio import _fala, _ReconhecedorFalso

from assistente_local import config
from assistente_local import eventos as ev

PEDIDO = ("Bash", {"command": "npm test"})


def _rodar(cenario):
    asyncio.run(cenario())


def _voz(controlador, monkeypatch):
    """Anota o que a voz diria (a fila da voz roda de verdade; só o áudio é trocado)."""
    falas = []

    async def falar(texto, se_livre=False):
        falas.append(texto)

    monkeypatch.setattr(controlador, "_falar", falar)
    return falas


async def _duas_linhas_pedindo(controlador, fabrica, foco="site"):
    await preparar(controlador)
    await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
    site = controlador._foco
    await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
    educai = controlador._foco
    if foco == "site":
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
    for nome in ("site", "educai"):
        fabrica.pontes[nome].roteiros.append(Roteiro(permissao=PEDIDO))
    controlador._mandar_para_o_claude("a", linha=site)
    await esperar(lambda: len(controlador._aprovacoes) == 1)
    controlador._mandar_para_o_claude("b", linha=educai)
    await esperar(lambda: len(controlador._aprovacoes) == 2)
    return site, educai


def test_a_pergunta_da_vez_leva_o_nome_do_projeto_e_a_outra_espera(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)
    falas = _voz(controlador, monkeypatch)

    async def cenario():
        site, educai = await _duas_linhas_pedindo(controlador, fabrica)
        await esperar(lambda: falas, limite=2.0)
        assert falas == ["No site: Posso rodar o comando npm test?"]
        da_vez = [e for e in eventos if isinstance(e, ev.AprovacaoDaVez)]
        assert len(da_vez) == 1 and da_vez[0].id == controlador._aprovacoes[0].id
        assert controlador._calcular_estado()[0] is ev.Estado.APROVACAO
        estados = {e.nome: e.estado for e in eventos if isinstance(e, ev.LinhaMudou)}
        assert estados.get("site") == "aprovacao"

    _rodar(cenario)


def test_sim_por_voz_responde_so_a_da_vez_e_a_proxima_e_dita(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)
    falas = _voz(controlador, monkeypatch)
    controlador._reconhecedor = reconhecedor = _ReconhecedorFalso()

    async def cenario():
        site, educai = await _duas_linhas_pedindo(controlador, fabrica)
        primeira, segunda = controlador._aprovacoes
        await esperar(lambda: len(falas) == 1, limite=2.0)  # a pergunta da vez foi dita
        reconhecedor.ouvidos = ["Sim."]
        await controlador._tratar_fala(_fala())
        assert controlador._aprovacoes == [segunda]  # só a primeira foi respondida
        await esperar(lambda: len(falas) == 2, limite=2.0)
        assert falas[1] == "No educai: Posso rodar o comando npm test?"
        reconhecedor.ouvidos = ["Não."]
        await controlador._tratar_fala(_fala())
        await esperar(lambda: not controlador._aprovacoes)
        await esperar(lambda: not site.pensando and not educai.pensando)
        resultados = sorted(p for pontes in fabrica.pontes.values() for p in pontes.permissoes)
        assert resultados == [(False, False), (True, False)]

    _rodar(cenario)


def test_clique_responde_qualquer_cartao_da_fila(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)
    _voz(controlador, monkeypatch)

    async def cenario():
        await _duas_linhas_pedindo(controlador, fabrica)
        primeira, segunda = controlador._aprovacoes
        controlador._resolver_aprovacao(segunda.id, True, False, "janela")  # a que NÃO é a da vez
        assert controlador._aprovacoes == [primeira]  # a da vez continua a mesma
        resolvida = [e for e in eventos if isinstance(e, ev.AprovacaoResolvida)]
        assert len(resolvida) == 1 and resolvida[0].id == segunda.id and resolvida[0].por == "janela"
        controlador._resolver_aprovacao(primeira.id, False, False, "janela")
        await esperar(lambda: not controlador._aprovacoes and not any(p.ocupado for p in fabrica.pontes.values()))

    _rodar(cenario)


def test_pergunta_da_linha_em_foco_passa_na_frente_da_que_ainda_nao_foi_dita(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador, arbitro=False)  # a voz não roda: nenhuma pergunta chega a ser dita
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco  # o foco
        for nome in ("site", "educai"):
            fabrica.pontes[nome].roteiros.append(Roteiro(permissao=PEDIDO))
        controlador._mandar_para_o_claude("a", linha=site)
        await esperar(lambda: len(controlador._aprovacoes) == 1)
        controlador._mandar_para_o_claude("b", linha=educai)
        await esperar(lambda: len(controlador._aprovacoes) == 2)
        assert controlador._aprovacao.linha is educai  # o foco ultrapassou a que nem tinha sido dita
        assert controlador._aprovacoes[1].linha is site

    _rodar(cenario)


def test_pergunta_ja_dita_nao_e_roubada(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)
    _voz(controlador, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        for nome in ("site", "educai"):
            fabrica.pontes[nome].roteiros.append(Roteiro(permissao=PEDIDO))
        controlador._mandar_para_o_claude("a", linha=site)
        await esperar(lambda: len(controlador._aprovacoes) == 1)
        await asyncio.sleep(0.4)  # a pergunta do site já foi dita
        controlador._mandar_para_o_claude("b", linha=educai)
        await esperar(lambda: len(controlador._aprovacoes) == 2)
        assert controlador._aprovacao.linha is site

    _rodar(cenario)


def test_tempo_para_responder_conta_a_partir_da_vez(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.claude.tempo_aprovacao_s = 0.3
    controlador, _eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch, cfg)
    falas = _voz(controlador, monkeypatch)

    async def cenario():
        await _duas_linhas_pedindo(controlador, fabrica)
        primeira, segunda = controlador._aprovacoes
        assert segunda.vez is None  # ainda não é a vez dela: o relógio não começou
        await esperar(lambda: controlador._aprovacoes == [segunda], limite=2.0)  # a primeira expirou (recusada)
        assert segunda.vez is not None
        await esperar(lambda: not controlador._aprovacoes, limite=2.0)
        await esperar(lambda: "Como você não respondeu, eu recusei." in falas, limite=2.0)
        resultados = [p for pontes in fabrica.pontes.values() for p in pontes.permissoes]
        assert resultados == [(False, False), (False, False)]

    _rodar(cenario)


def test_cartao_que_espera_muito_na_fila_e_recusado(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.aprovacao_fila_max_min = 0.005  # 0,3 s
    cfg.claude.tempo_aprovacao_s = 60
    controlador, _eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch, cfg)
    _voz(controlador, monkeypatch)

    async def cenario():
        await _duas_linhas_pedindo(controlador, fabrica)
        await esperar(lambda: not controlador._aprovacoes, limite=3.0)  # as duas passaram do prazo máximo na fila

    _rodar(cenario)


def test_palavra_de_parar_nega_todas_e_o_botao_so_as_da_linha(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)
    _voz(controlador, monkeypatch)

    async def cenario():
        site, educai = await _duas_linhas_pedindo(controlador, fabrica)
        await controlador._parar_tudo(linha=educai)
        assert [a.linha for a in controlador._aprovacoes] == [site]
        await controlador._parar_tudo()
        assert not controlador._aprovacoes
        resolvidas = [e for e in eventos if isinstance(e, ev.AprovacaoResolvida)]
        assert len(resolvidas) == 2 and all(e.por == "parar" and not e.aprovado for e in resolvidas)

    _rodar(cenario)


def test_linha_com_permissao_pendente_nao_e_descansada_para_dar_vaga(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.max_paralelas = 1
    controlador, _eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)
    _voz(controlador, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(permissao=PEDIDO))
        controlador._mandar_para_o_claude("a", linha=site)
        await esperar(lambda: controlador._aprovacoes)
        assert site.ocupada and controlador._linhas.vitima_para_vaga() is None
        controlador._resolver_aprovacao(controlador._aprovacao.id, True, False, "teste")

    _rodar(cenario)


def test_interrupcao_da_linha_fecha_o_cartao_pendente(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _ = criar_controlador(tmp_path, monkeypatch)
    _voz(controlador, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(permissao=PEDIDO))
        controlador._mandar_para_o_claude("a", linha=site)
        await esperar(lambda: controlador._aprovacoes)
        await controlador._parar_tudo(linha=site)
        assert not controlador._aprovacoes
        assert any(isinstance(e, ev.AprovacaoResolvida) and e.por == "parar" for e in eventos)

    _rodar(cenario)
