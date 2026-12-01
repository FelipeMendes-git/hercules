"""Renovação do contexto das linhas: ficha, limites, o que acontece com pedidos no meio e o histórico."""

import asyncio
import time

from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto

from assistente_local import config
from assistente_local import eventos as ev
from assistente_local.ficha import PROMPT_FICHA
from assistente_local.ponte_claude import UsoContexto


def _rodar(cenario):
    asyncio.run(cenario())


def _cfg(**mudancas):
    cfg = config.Config()
    for campo, valor in mudancas.items():
        setattr(cfg.linhas, campo, valor)
    return cfg


async def _linha(controlador, nome="site"):
    await preparar(controlador)
    await controlador._preparar_projeto(projeto(controlador, nome), anunciar=False)
    return controlador._foco


async def _um_turno(controlador, fabrica, linha, uso, texto="faz o checkout"):
    fabrica.pontes[linha.nome].uso = uso
    controlador._emitir(ev.FalaUsuario(texto, "voz", linha=linha.chave))
    controlador._mandar_para_o_claude(texto, linha=linha)
    await esperar(lambda: not linha.pensando and fabrica.pontes[linha.nome].recebidos)
    await esperar(lambda: not linha.renovando)


def test_abaixo_do_limite_nao_renova(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(30000, 200000, 15.0))
        assert site.tokens == 30000 and site.contexto_pct == 15.0  # mediu
        assert fabrica.pontes["site"].esquecidas == 0 and not fabrica.pontes["site"].internos

    _rodar(cenario)


def test_acima_do_limite_pede_o_resumo_fecha_a_sessao_e_a_proxima_conversa_comeca_com_a_ficha(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0))
        ponte = fabrica.pontes["site"]
        assert ponte.internos == [PROMPT_FICHA]  # pediu o resumo à sessão ainda quente
        assert ponte.esquecidas == 1 and ponte.sessao is not None or ponte.esquecidas == 1  # a sessão foi esquecida
        assert controlador._estado_salvo.sessao(site.projeto.caminho) is None
        renovada = [e for e in eventos if isinstance(e, ev.LinhaRenovada)]
        assert len(renovada) == 1 and renovada[0].motivo == "tamanho" and renovada[0].tokens_antes == 120000
        assert site.contexto_pct == 0.0 and site.tokens is None
        # o próximo pedido já vai com o resumo na frente
        ponte.uso = UsoContexto(5000, 200000, 2.0)
        controlador._mandar_para_o_claude("continua", linha=site)
        await esperar(lambda: len(ponte.recebidos) == 2 and not site.pensando)
        recebido = ponte.recebidos[1]
        assert recebido.startswith("(Contexto herdado")
        assert "Terminar o checkout." in recebido and "Usar Pix." in recebido and "src/checkout.py" in recebido
        assert "Testar o estorno." in recebido and recebido.endswith("continua")
        ficha = controlador._ficha_da(site)
        assert ficha.geracao == 1 and ficha.objetivo == "Terminar o checkout." and ficha.ultimo_pedido

    _rodar(cenario)


def test_o_historico_continua_no_mesmo_arquivo_com_um_marco(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0))
        resumos = [r for r in controlador.historico.listar() if r.projeto == "site"]
        assert len(resumos) == 1  # a conversa não se partiu em duas
        entradas = controlador.historico.ler(resumos[0].arquivo)
        assert any(e.get("tipo") == "marco" and "renovado" in e.get("texto", "") for e in entradas)

    _rodar(cenario)


def test_pedido_que_chega_durante_a_renovacao_espera_e_ja_usa_a_ficha(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        fabrica.pontes["site"].resumo_demora = 0.4
        fabrica.pontes["site"].uso = UsoContexto(120000, 200000, 60.0)
        controlador._mandar_para_o_claude("primeiro", linha=site)
        await esperar(lambda: site.renovando)
        controlador._mandar_para_o_claude("segundo", linha=site)  # chega no meio da renovação
        assert [t for _i, t in site.pendentes] == ["segundo"]
        await esperar(lambda: len(fabrica.pontes["site"].recebidos) == 2, limite=3.0)
        assert fabrica.pontes["site"].recebidos[1].startswith("(Contexto herdado")
        assert fabrica.pontes["site"].recebidos[1].endswith("segundo")

    _rodar(cenario)


def test_se_o_resumo_do_claude_falha_renova_mesmo_assim_com_a_ficha_do_app(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        fabrica.pontes["site"].resumo_falha = True
        await _um_turno(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0), "arruma o login")
        assert fabrica.pontes["site"].esquecidas == 1
        assert "arruma o login" in fabrica.pontes["site"].notas[-1]  # a ficha mecânica já tinha o último pedido

    _rodar(cenario)


def test_conversa_geral_renova_mais_cedo(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(controlador.projetos()[0], anunciar=False)  # a Área livre
        geral = controlador._foco
        await _um_turno(controlador, fabrica, geral, UsoContexto(70000, 200000, 35.0))
        assert fabrica.pontes[geral.nome].esquecidas == 1  # 35% já passa do limite de 30% da conversa geral

    _rodar(cenario)


def test_limites_zero_desligam_a_renovacao(tmp_path, monkeypatch):
    cfg = _cfg(renovar_acima_pct=0.0, renovar_inativa_min=0.0)
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(190000, 200000, 95.0))
        assert fabrica.pontes["site"].esquecidas == 0
        site.ultimo_uso = time.monotonic() - 99999
        assert not controlador._deve_renovar(site, "inativa") and not controlador._deve_renovar(site, "tamanho")

    _rodar(cenario)


def test_nunca_renova_conversa_pequena_nem_linha_ocupada(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        site.tokens, site.contexto_pct = 5000, 80.0  # muito cheia em %, mas pequena em tokens (modelo de janela curta)
        assert not controlador._deve_renovar(site, "tamanho")
        site.tokens = 120000
        assert controlador._deve_renovar(site, "tamanho")
        site.pendentes.append(("x", "pedido na fila"))
        assert not controlador._deve_renovar(site, "tamanho")  # renova antes de o pedido da fila começar, nunca no meio
        site.pendentes.clear()
        site.pensando = True
        assert not controlador._deve_renovar(site, "tamanho")
        site.pensando = False
        site.tokens = None
        assert not controlador._deve_renovar(site, "tamanho")  # sem medida, sem renovação

    _rodar(cenario)


def test_parada_muito_tempo_e_grande_abre_conversa_nova_ao_voltar(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(50000, 200000, 25.0), "monta o relatório")
        await site.ponte.descansar()  # o processo fechou por inatividade
        site.ultimo_uso = time.monotonic() - 2 * 3600  # e o cache já expirou
        controlador._mandar_para_o_claude("de volta", linha=site)
        await esperar(lambda: len(fabrica.pontes["site"].recebidos) == 2)
        assert fabrica.pontes["site"].esquecidas == 1
        assert fabrica.pontes["site"].recebidos[1].startswith("(Contexto herdado")
        assert not fabrica.pontes["site"].internos[1:]  # sem resumo do Claude: a sessão já estava fechada

    _rodar(cenario)


def test_parada_muito_tempo_mas_pequena_retoma_a_conversa_normalmente(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(8000, 200000, 4.0))
        await site.ponte.descansar()
        site.ultimo_uso = time.monotonic() - 2 * 3600
        controlador._mandar_para_o_claude("de volta", linha=site)
        await esperar(lambda: len(fabrica.pontes["site"].recebidos) == 2)
        assert fabrica.pontes["site"].esquecidas == 0
        assert fabrica.pontes["site"].recebidos[1] == "de volta"

    _rodar(cenario)


def test_renovar_a_pedido_pelo_menu_e_pela_voz(tmp_path, monkeypatch):
    controlador, _e, fabrica, falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        site = await _linha(controlador)
        await _um_turno(controlador, fabrica, site, UsoContexto(20000, 200000, 10.0))
        controlador.renovar_linha(site.chave)
        await esperar(lambda: fabrica.pontes["site"].esquecidas == 1)
        assert await controlador._tentar_renovar("renova o contexto do site")
        await esperar(lambda: fabrica.pontes["site"].esquecidas == 2)
        await esperar(lambda: any("foi renovado" in f for f in falas))
        assert not await controlador._tentar_renovar("renova o contexto do banana")  # projeto que não existe
        assert not await controlador._tentar_renovar("explica o que é contexto")

    _rodar(cenario)


def test_instrucao_de_subagentes_e_modelo_da_conversa_geral(tmp_path, monkeypatch):
    cfg = _cfg(modelo_linha_geral="claude-haiku-5-5")
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)
    livre = controlador._linhas.obter_ou_criar(controlador.projetos()[0])
    site = controlador._linhas.obter_ou_criar(projeto(controlador, "site"))
    assert controlador._cfg_claude_da(livre).modelo == "claude-haiku-5-5"
    assert controlador._cfg_claude_da(site).modelo == controlador.cfg.claude.modelo
    assert "subagentes" in controlador._instrucoes_do_app()
    controlador.cfg.linhas.subagentes_para_leitura = False
    assert controlador._instrucoes_do_app() == ""
