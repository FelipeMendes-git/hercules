"""Várias linhas de trabalho (um projeto cada) ao mesmo tempo."""

import asyncio
import time

from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto

from assistente_local import config
from assistente_local import eventos as ev
from assistente_local.controlador import NOME_AREA_LIVRE, prefixo_de_projeto
from assistente_local.linha import chave_da_linha


def _rodar(cenario):
    asyncio.run(cenario())


def test_dois_projetos_trabalham_ao_mesmo_tempo(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.4, fala="Site pronto."))
        fabrica.pontes["educai"].roteiros.append(Roteiro(atraso=0.0, fala="Educai pronto."))

        controlador._mandar_para_o_claude("arruma o menu", linha=site)
        controlador._mandar_para_o_claude("lista os testes", linha=educai)  # sem esperar o site
        await esperar(lambda: educai.pensando is False and fabrica.pontes["educai"].recebidos)
        assert site.pensando  # o site ainda trabalha
        assert not site.pendentes and not educai.pendentes  # nada foi para a fila de ninguém
        await esperar(lambda: not site.pensando)
        assert fabrica.pontes["site"].recebidos == ["arruma o menu"]
        assert fabrica.pontes["educai"].recebidos == ["lista os testes"]

    _rodar(cenario)


def test_fila_e_por_linha(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.3, acao="Edit"))
        controlador._mandar_para_o_claude("primeiro", linha=site)
        await esperar(lambda: site.pensando and site.turno_agiu)
        controlador._mandar_para_o_claude("segundo", linha=site)  # o site está ocupado: fila dele
        controlador._mandar_para_o_claude("outro assunto", linha=educai)  # o educai começa direto
        assert [t for _i, t in site.pendentes] == ["segundo"]
        assert not educai.pendentes and educai.pensando
        await esperar(lambda: not site.pensando and not site.pendentes and len(fabrica.pontes["site"].recebidos) == 2)
        assert fabrica.pontes["site"].recebidos == ["primeiro", "segundo"]

    _rodar(cenario)


def test_trocar_o_foco_nao_interrompe_a_linha_que_trabalha(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.3, fala="Terminei o site."))
        controlador._mandar_para_o_claude("faz o build", linha=site)
        await esperar(lambda: site.pensando)
        await controlador._trocar_projeto(projeto(controlador, "educai"), anunciar=False)
        assert controlador._foco is not site and controlador.projeto_atual.nome == "educai"
        assert site.pensando and not fabrica.pontes["site"].descansos
        await esperar(lambda: not site.pensando)
        fim = [e for e in eventos if isinstance(e, ev.FimResposta) and e.linha == site.chave]
        assert fim and not fim[0].interrompida

    _rodar(cenario)


def test_voltar_a_uma_linha_aberta_nao_mexe_na_sessao_dela(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.2))
        controlador._emitir(ev.FalaUsuario("começa algo", "voz", linha=site.chave))
        controlador._mandar_para_o_claude("começa algo", linha=site)
        await esperar(lambda: site.pensando)
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        sessao = fabrica.pontes["site"].sessao
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)  # volta ao site, que trabalha
        assert fabrica.pontes["site"].sessao == sessao  # não trocou de conversa no meio do turno
        carregadas = [e for e in eventos if isinstance(e, ev.ConversaCarregada) and e.linha == site.chave]
        assert any("começa algo" in str(x) for x in carregadas[-1].entradas)  # mostra o que já foi dito

    _rodar(cenario)


def test_limite_de_linhas_descansa_a_mais_antiga_ociosa(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.max_paralelas = 2
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)

    async def cenario():
        await preparar(controlador)
        linhas = []
        for nome in ("site", "educai", "kreux"):
            await controlador._preparar_projeto(projeto(controlador, nome), anunciar=False)
            linha = controlador._foco
            linhas.append(linha)
            fabrica.pontes[nome].roteiros.append(Roteiro())
            controlador._mandar_para_o_claude(f"pedido {nome}", linha=linha)
            await esperar(lambda l=linha: l.ponte.recebidos and not l.pensando)
            linha.ultimo_uso = time.monotonic() + len(linhas)  # ordem de uso
        conectadas = [n for n, p in fabrica.pontes.items() if p.conectado]
        assert len(conectadas) == 2 and "site" not in conectadas  # a mais antiga fechou o processo

    _rodar(cenario)


def test_sem_vitima_a_linha_espera_a_vaga_e_comeca_depois(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.max_paralelas = 1
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.3, fala="Site ok."))
        controlador._mandar_para_o_claude("trabalho longo", linha=site)
        await esperar(lambda: site.pensando)
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        controlador._mandar_para_o_claude("meu pedido", linha=educai)
        await esperar(lambda: educai.aguardando_vaga)
        assert not fabrica.pontes["educai"].recebidos
        await esperar(lambda: fabrica.pontes["educai"].recebidos)  # o site terminou e abriu a vaga
        assert fabrica.pontes["educai"].recebidos == ["meu pedido"]
        assert not fabrica.pontes["site"].conectado  # com 1 linha só, o site fechou para dar lugar

    _rodar(cenario)


def test_memoria_baixa_nao_abre_outra_linha_enquanto_ha_ociosa(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 0.2)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        controlador._mandar_para_o_claude("a", linha=site)
        await esperar(lambda: fabrica.pontes["site"].recebidos and not site.pensando)
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        controlador._mandar_para_o_claude("b", linha=controlador._foco)
        await esperar(lambda: fabrica.pontes["educai"].recebidos)
        assert not fabrica.pontes["site"].conectado  # liberou memória para a nova

    _rodar(cenario)


def test_mesma_pasta_mesma_linha(tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    site = projeto(controlador, "site")
    outra_grafia = config.Projeto("Site", str(tmp_path / "dev" / "site" / ".." / "site"))
    assert controlador._linhas.obter_ou_criar(site) is controlador._linhas.obter_ou_criar(outra_grafia)
    assert chave_da_linha(site.caminho) == chave_da_linha(outra_grafia.caminho)


def test_palavra_de_parar_interrompe_todas_e_o_botao_so_o_foco(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        for nome in ("site", "educai"):
            fabrica.pontes[nome].roteiros.append(Roteiro(atraso=5.0))
        controlador._mandar_para_o_claude("longo", linha=site)
        controlador._mandar_para_o_claude("longo", linha=educai)
        await esperar(lambda: fabrica.pontes["site"].ocupado and fabrica.pontes["educai"].ocupado)
        await controlador._parar_tudo(linha=educai)  # o botão Parar: só o foco
        await esperar(lambda: not educai.pensando)
        assert site.pensando
        await controlador._parar_tudo()  # a palavra de parar: todas
        await esperar(lambda: not site.pensando)

    _rodar(cenario)


def test_aprovacoes_de_duas_linhas_formam_uma_fila_e_nao_se_misturam(tmp_path, monkeypatch):
    controlador, eventos, fabrica, falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        pedido = ("Bash", {"command": "npm test"})
        fabrica.pontes["site"].roteiros.append(Roteiro(permissao=pedido))
        fabrica.pontes["educai"].roteiros.append(Roteiro(permissao=pedido))
        controlador._mandar_para_o_claude("a", linha=site)
        controlador._mandar_para_o_claude("b", linha=educai)
        await esperar(lambda: len(controlador._aprovacoes) == 2)
        primeira, segunda = controlador._aprovacoes
        assert controlador._aprovacao is primeira  # a da vez é a primeira da fila
        assert {primeira.linha, segunda.linha} == {site, educai}
        pedidos = [e for e in eventos if isinstance(e, ev.PedidoAprovacao)]
        assert len(pedidos) == 2 and {p.projeto for p in pedidos} == {"site", "educai"}
        controlador._resolver_aprovacao(primeira.id, True, False, "teste")
        assert controlador._aprovacao is segunda  # agora é a vez da outra
        controlador._resolver_aprovacao(segunda.id, False, False, "teste")
        await esperar(lambda: not site.pensando and not educai.pensando)
        assert sorted(p for pontes in fabrica.pontes.values() for p in pontes.permissoes) == [(False, False), (True, False)]

    _rodar(cenario)

def test_resposta_de_fundo_leva_o_nome_do_projeto_e_marca_nova(tmp_path, monkeypatch):
    controlador, eventos, fabrica, falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)  # foco no educai
        fabrica.pontes["site"].roteiros.append(Roteiro(fala="Build pronto."))
        controlador._mandar_para_o_claude("faz o build", linha=site)
        await esperar(lambda: falas)
        assert falas[-1] == "No site: Build pronto."
        muda = [e for e in eventos if isinstance(e, ev.LinhaMudou) and e.chave == site.chave]
        assert any(e.resposta_nova for e in muda)  # marcou "resposta nova" enquanto esperava a vez de falar
        await esperar(lambda: not site.resposta_nova)  # depois de ouvida, deixa de ser nova
        assert not muda[-1].resposta_nova or not site.resposta_nova

    _rodar(cenario)


def test_ao_focar_a_linha_a_resposta_nova_vira_lida(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.fundo_ao_terminar = "silencio"
    controlador, _eventos, fabrica, falas = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        controlador._mandar_para_o_claude("faz o build", linha=site)
        await esperar(lambda: site.resposta_nova)
        assert falas == []
        await controlador._trocar_projeto(projeto(controlador, "site"), anunciar=False)
        assert not site.resposta_nova

    _rodar(cenario)


def test_fundo_ao_terminar_avisar_e_silencio(tmp_path, monkeypatch):
    for modo, esperado in (("avisar", ["site respondeu."]), ("silencio", [])):
        cfg = config.Config()
        cfg.linhas.fundo_ao_terminar = modo
        controlador, _eventos, fabrica, falas = criar_controlador(tmp_path / modo, monkeypatch, cfg)

        async def cenario():
            await preparar(controlador)
            await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
            site = controlador._foco
            await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
            controlador._mandar_para_o_claude("x", linha=site)
            await esperar(lambda: not site.pensando and fabrica.pontes["site"].recebidos)
            await asyncio.sleep(0.6)  # a voz só decide a cada 0,1 s, e respostas esperam 0,4 s por outra que venha junto
            assert falas == esperado

        _rodar(cenario)


def test_historico_grava_cada_linha_no_seu_arquivo(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(fala="Resposta do site."))
        fabrica.pontes["educai"].roteiros.append(Roteiro(fala="Resposta do educai."))
        controlador._emitir(ev.FalaUsuario("pedido do site", "voz", linha=site.chave))
        controlador._mandar_para_o_claude("pedido do site", linha=site)
        controlador._emitir(ev.FalaUsuario("pedido do educai", "voz", linha=educai.chave))
        controlador._mandar_para_o_claude("pedido do educai", linha=educai)
        await esperar(lambda: not site.pensando and not educai.pensando and fabrica.pontes["educai"].recebidos)
        resumos = {r.projeto: r for r in controlador.historico.listar()}
        assert set(resumos) == {"site", "educai"}
        textos = {nome: str(controlador.historico.ler(r.arquivo)) for nome, r in resumos.items()}
        assert "Resposta do site." in textos["site"] and "Resposta do educai." not in textos["site"]
        assert "Resposta do educai." in textos["educai"] and "pedido do site" not in textos["educai"]

    _rodar(cenario)


def test_ferramenta_enviar_para_projeto_nao_muda_o_foco_e_a_outra_linha_responde(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        ferramentas = site.ponte  # a ponte falsa não tem ferramentas: usa as do app direto
        from assistente_local.controlador import _FerramentasDoApp

        app = _FerramentasDoApp(controlador, site)
        texto, erro = await app.enviar_para_projeto("kreux", "roda os testes")
        assert not erro
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert fabrica.pontes["kreux"].recebidos == ["roda os testes"]
        assert controlador._foco is site and ferramentas is site.ponte

    _rodar(cenario)


def test_trocar_projeto_pela_ferramenta_foca_na_hora(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        from assistente_local.controlador import _FerramentasDoApp

        app = _FerramentasDoApp(controlador, controlador._foco)
        texto, erro = await app.trocar_projeto("educai", "lista os arquivos")
        assert not erro
        await esperar(lambda: fabrica.pontes.get("educai") and fabrica.pontes["educai"].recebidos)
        assert controlador.projeto_atual.nome == "educai"
        assert fabrica.pontes["educai"].recebidos == ["lista os arquivos"]

    _rodar(cenario)


def test_projeto_removido_fecha_a_linha(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        await controlador._retirar_projeto(site.projeto.caminho, apagar_conversas=False)
        assert controlador._linhas.obter(site.projeto) is None and fabrica.pontes["site"].fechada
        assert any(isinstance(e, ev.LinhaFechada) and e.chave == site.chave for e in eventos)

    _rodar(cenario)


def test_linha_parada_descansa_sozinha(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.descansar_inativa_min = 1.0
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        controlador._ultimo_uso = time.monotonic()
        site.ultimo_uso = time.monotonic() - 120
        await controlador._garantir_vaga(site)
        fabrica.pontes["site"]._conectado = True
        await controlador._descansar_linhas_paradas()
        assert not fabrica.pontes["site"].conectado

    _rodar(cenario)


def test_um_so_projeto_se_comporta_como_antes(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.max_paralelas = 1
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        assert fabrica.pontes["site"].conectado
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        assert fabrica.pontes["educai"].conectado and not fabrica.pontes["site"].conectado

    _rodar(cenario)


def test_prefixo_de_projeto(tmp_path):
    projetos = [
        config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre")),
        config.Projeto("kreux", str(tmp_path / "kreux")),
        config.Projeto("Segundo Cérebro", str(tmp_path / "sc")),
        config.Projeto("site", str(tmp_path / "site")),
    ]
    achado, pedido = prefixo_de_projeto("no projeto kreux, arruma o login", projetos)
    assert achado.nome == "kreux" and pedido == "arruma o login"
    achado, pedido = prefixo_de_projeto("No site lista os arquivos", projetos)
    assert achado.nome == "site" and pedido == "lista os arquivos"
    achado, pedido = prefixo_de_projeto("para o segundo cerebro, anota isso", projetos)
    assert achado.nome == "Segundo Cérebro" and pedido == "anota isso"
    achado, pedido = prefixo_de_projeto("no projeto kreux", projetos)
    assert achado.nome == "kreux" and pedido == ""  # só o nome: muda o foco
    # não é projeto nenhum: o pedido fica como está
    assert prefixo_de_projeto("no meu computador abre o navegador", projetos) == (None, "no meu computador abre o navegador")
    assert prefixo_de_projeto("lista os arquivos", projetos) == (None, "lista os arquivos")
    assert prefixo_de_projeto("na área de trabalho tem um arquivo", projetos)[0] is None  # nunca a Área livre
    assert prefixo_de_projeto("", projetos) == (None, "")


def test_pedido_falado_com_projeto_vai_para_a_linha_dele(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        controlador._rascunho = ["no projeto kreux arruma o login"]
        controlador._enviar_rascunho()
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert fabrica.pontes["kreux"].recebidos == ["arruma o login"]  # sem a citação
        assert controlador.projeto_atual.nome == "site"  # o foco continua onde estava
        fala = [e for e in eventos if isinstance(e, ev.FalaUsuario)][-1]
        assert fala.texto == "arruma o login" and fala.linha == chave_da_linha(projeto(controlador, "kreux").caminho)

    _rodar(cenario)


def test_config_linhas_vai_e_volta_pelo_toml_e_config_antiga_carrega(tmp_path):
    cfg = config.Config()
    cfg.linhas.max_paralelas = 2
    cfg.linhas.fundo_ao_terminar = "avisar"
    cfg.memoria_externa.skill = "segundo-cerebro"
    arquivo = tmp_path / "config.toml"
    config.salvar(cfg, arquivo)
    lida = config.carregar(arquivo)
    assert lida.linhas.max_paralelas == 2 and lida.linhas.fundo_ao_terminar == "avisar"
    assert lida.memoria_externa.skill == "segundo-cerebro" and lida.memoria_externa.ligada is False
    arquivo.write_text("[ativacao]\nnome = 'Hércules'\n", encoding="utf-8")  # sem as seções novas
    antiga = config.carregar(arquivo)
    assert antiga.linhas.max_paralelas == 3 and antiga.linhas.fundo_ao_terminar == "falar"
