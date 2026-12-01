"""A voz com várias linhas: ordem, sem atropelo, pausa quando você fala e leitura do que ficou guardado."""

import asyncio

from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto

from assistente_local import config
from assistente_local import eventos as ev


def _rodar(cenario):
    asyncio.run(cenario())


def _voz_com_duracao(controlador, monkeypatch, duracao=0.05):
    """Troca o _falar por uma voz que demora um pouco e anota quando começou e terminou (para ver atropelos)."""
    registro = {"falas": [], "ao_mesmo_tempo": 0, "maximo": 0, "cortar": False}

    async def falar(texto, se_livre=False):
        async with controlador._trava_fala:
            registro["ao_mesmo_tempo"] += 1
            registro["maximo"] = max(registro["maximo"], registro["ao_mesmo_tempo"])
            registro["falas"].append(texto)
            controlador._fala_cancelada = False
            await asyncio.sleep(duracao)
            if registro["cortar"]:
                controlador._fala_cancelada = True
                registro["cortar"] = False
            registro["ao_mesmo_tempo"] -= 1

    monkeypatch.setattr(controlador, "_falar", falar)
    return registro


async def _tres_linhas(controlador):
    await preparar(controlador)
    linhas = {}
    for nome in ("site", "educai", "kreux"):
        await controlador._preparar_projeto(projeto(controlador, nome), anunciar=False)
        linhas[nome] = controlador._foco
    await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)  # foco no site
    return linhas


def test_respostas_quase_juntas_saem_na_ordem_dos_pedidos_sem_atropelo(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        fabrica.pontes["educai"].roteiros.append(Roteiro(atraso=0.25, fala="Educai pronto."))
        fabrica.pontes["kreux"].roteiros.append(Roteiro(atraso=0.1, fala="Kreux pronto."))
        controlador._mandar_para_o_claude("a", linha=linhas["educai"])  # pedido 1, termina depois
        controlador._mandar_para_o_claude("b", linha=linhas["kreux"])  # pedido 2, termina antes
        await esperar(lambda: len(voz["falas"]) == 2, limite=3.0)
        assert voz["falas"] == ["No educai: Educai pronto.", "No kreux: Kreux pronto."] or voz["falas"] == [
            "No kreux: Kreux pronto.",
            "No educai: Educai pronto.",
        ]
        assert voz["maximo"] == 1  # nunca duas ao mesmo tempo

    _rodar(cenario)


def test_resposta_do_foco_fala_antes_da_de_fundo(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        fabrica.pontes["kreux"].roteiros.append(Roteiro(fala="Kreux pronto."))
        fabrica.pontes["site"].roteiros.append(Roteiro(fala="Site pronto."))
        controlador._mandar_para_o_claude("a", linha=linhas["kreux"])
        controlador._mandar_para_o_claude("b", linha=linhas["site"])  # o foco
        await esperar(lambda: len(voz["falas"]) == 2, limite=3.0)
        assert voz["falas"][0].endswith("Site pronto.")

    _rodar(cenario)


def test_voce_falando_pausa_a_fila_e_depois_ela_continua(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        controlador._gravando = True  # você está falando
        controlador._mandar_para_o_claude("a", linha=linhas["kreux"])
        await esperar(lambda: fabrica.pontes["kreux"].recebidos)
        await asyncio.sleep(0.8)
        assert voz["falas"] == []  # ninguém fala por cima de você
        controlador._gravando = False
        await esperar(lambda: voz["falas"], limite=2.0)

    _rodar(cenario)


def test_fala_cortada_por_voce_volta_inteira_depois(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch)
    voz["cortar"] = True  # a primeira fala é cortada no meio

    async def cenario():
        linhas = await _tres_linhas(controlador)
        fabrica.pontes["kreux"].roteiros.append(Roteiro(fala="Resposta importante."))
        controlador._mandar_para_o_claude("a", linha=linhas["kreux"])
        await esperar(lambda: len(voz["falas"]) == 2, limite=3.0)
        assert voz["falas"][0] == voz["falas"][1] == "No kreux: Resposta importante."

    _rodar(cenario)


def test_a_linha_segue_para_o_proximo_pedido_sem_esperar_a_fala_acabar(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch, duracao=1.0)  # uma fala bem longa

    async def cenario():
        linhas = await _tres_linhas(controlador)
        site = linhas["site"]
        fabrica.pontes["site"].roteiros.extend([Roteiro(fala="Primeira."), Roteiro(fala="Segunda.")])
        controlador._mandar_para_o_claude("um", linha=site)
        await esperar(lambda: voz["falas"], limite=2.0)  # começou a falar a primeira resposta
        controlador._mandar_para_o_claude("dois", linha=site)
        await esperar(lambda: len(fabrica.pontes["site"].recebidos) == 2, limite=0.8)  # não esperou a fala (1 s)
        assert voz["maximo"] == 1

    _rodar(cenario)


def test_modo_avisar_e_depois_o_que_o_kreux_respondeu(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.fundo_ao_terminar = "avisar"
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        kreux = linhas["kreux"]
        fabrica.pontes["kreux"].roteiros.append(Roteiro(fala="Os testes passaram todos."))
        controlador._mandar_para_o_claude("roda os testes", linha=kreux)
        await esperar(lambda: voz["falas"], limite=3.0)
        assert voz["falas"] == ["kreux respondeu."]  # só o aviso, não a resposta
        assert kreux.resposta_nova and kreux.fala_guardada == "Os testes passaram todos."
        assert await controlador._tentar_leitura("O que o Creus respondeu?")  # pelo som, sem chamar o Claude
        await esperar(lambda: len(voz["falas"]) == 2, limite=3.0)
        assert voz["falas"][1].endswith("Os testes passaram todos.")
        await esperar(lambda: not kreux.resposta_nova)
        assert fabrica.pontes["kreux"].recebidos == ["roda os testes"]  # a leitura não foi para o Claude

    _rodar(cenario)


def test_o_que_chegou_le_todas_as_novas_em_ordem(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.fundo_ao_terminar = "silencio"
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        fabrica.pontes["educai"].roteiros.append(Roteiro(fala="Educai ok."))
        fabrica.pontes["kreux"].roteiros.append(Roteiro(fala="Kreux ok."))
        controlador._mandar_para_o_claude("a", linha=linhas["educai"])
        await esperar(lambda: linhas["educai"].resposta_nova)
        controlador._mandar_para_o_claude("b", linha=linhas["kreux"])
        await esperar(lambda: linhas["kreux"].resposta_nova)
        assert voz["falas"] == []
        assert await controlador._tentar_leitura("o que chegou?")
        await esperar(lambda: len(voz["falas"]) == 2, limite=3.0)
        assert voz["falas"] == ["No educai: Educai ok.", "No kreux: Kreux ok."]
        assert await controlador._tentar_leitura("o que chegou?")  # nada novo agora
        await esperar(lambda: len(voz["falas"]) == 3, limite=3.0)
        assert voz["falas"][2] == "Não tem nada novo."

    _rodar(cenario)


def test_leitura_de_projeto_que_ainda_trabalha_ou_nao_respondeu(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        assert await controlador._tentar_leitura("o que o educai respondeu")
        await esperar(lambda: voz["falas"], limite=2.0)
        assert voz["falas"] == ["Ainda não tenho resposta do educai."]
        assert not await controlador._tentar_leitura("o que o banana respondeu")  # projeto desconhecido: é para o Claude
        assert not await controlador._tentar_leitura("como está o educai")  # nada guardado: pergunta normal
        fabrica.pontes["kreux"].roteiros.append(Roteiro(atraso=0.5))
        controlador._mandar_para_o_claude("a", linha=linhas["kreux"])
        await esperar(lambda: fabrica.pontes["kreux"].ocupado)
        assert await controlador._tentar_leitura("o que o kreux respondeu")
        await esperar(lambda: len(voz["falas"]) == 2, limite=2.0)
        assert voz["falas"][1] == "O kreux ainda está trabalhando."

    _rodar(cenario)


def test_resumo_quando_muitas_respostas_e_sim_para_ouvir(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.resumir_a_partir_de = 2
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        fabrica.pontes["educai"].roteiros.append(Roteiro(fala="Educai ok."))
        fabrica.pontes["kreux"].roteiros.append(Roteiro(fala="Kreux ok."))
        controlador._gravando = True  # você está falando: as respostas se acumulam
        controlador._mandar_para_o_claude("a", linha=linhas["educai"])
        controlador._mandar_para_o_claude("b", linha=linhas["kreux"])
        await esperar(lambda: len(controlador._arbitro.pendentes()) == 2)
        controlador._gravando = False
        await esperar(lambda: voz["falas"], limite=3.0)
        assert voz["falas"][0] == "Terminaram o educai e o kreux. Quer ouvir?"
        assert len(controlador._arbitro.retidos) == 2
        assert await controlador._tentar_leitura("sim")
        await esperar(lambda: len(voz["falas"]) == 3, limite=3.0)
        assert voz["falas"][1:] == ["No educai: Educai ok.", "No kreux: Kreux ok."]

    _rodar(cenario)


def test_palavra_de_parar_limpa_a_fila_de_fala_mas_a_resposta_fica_no_historico(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    voz = _voz_com_duracao(controlador, monkeypatch)

    async def cenario():
        linhas = await _tres_linhas(controlador)
        controlador._gravando = True
        controlador._emitir(ev.FalaUsuario("a", "voz", linha=linhas["kreux"].chave))
        controlador._mandar_para_o_claude("a", linha=linhas["kreux"])
        await esperar(lambda: controlador._arbitro.pendentes())
        await controlador._parar_tudo()
        controlador._gravando = False
        await asyncio.sleep(0.7)
        assert voz["falas"] == [] and not controlador._arbitro.pendentes()
        historico = controlador.historico.listar()
        assert any("Pronto." in str(controlador.historico.ler(r.arquivo)) for r in historico)

    _rodar(cenario)
