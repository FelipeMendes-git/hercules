"""O roteador dentro do controlador: pedido falado vai para a linha certa, pergunta na dúvida e aprende grafias."""

import asyncio

from ajudas_linhas import criar_controlador, esperar, preparar, projeto
from test_envio import _fala, _ReconhecedorFalso

from assistente_local import config
from assistente_local import eventos as ev
from assistente_local.estado import Estado
from assistente_local.linha import chave_da_linha


def _rodar(cenario):
    asyncio.run(cenario())


def _falar_pedido(controlador, texto):
    controlador._rascunho = [texto]
    controlador._enviar_rascunho()


def test_creus_chega_ao_kreux_com_o_texto_limpo(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creus lista os arquivos")
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert fabrica.pontes["kreux"].recebidos == ["lista os arquivos"]
        assert controlador.projeto_atual.nome == "site"  # o foco não mudou

    _rodar(cenario)


def test_nome_citado_no_meio_chega_com_a_grafia_certa(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "o login do creus está quebrado")
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert fabrica.pontes["kreux"].recebidos == ["o login do kreux está quebrado"]

    _rodar(cenario)


def test_so_o_nome_do_projeto_muda_o_foco(tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "Creus")
        await esperar(lambda: controlador.projeto_atual.nome == "kreux")

    _rodar(cenario)


def _com_duvida(tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.linhas.similaridade_nome_minima = 0.95  # só o nome exato convence; o resto vira pergunta
    return criar_controlador(tmp_path, monkeypatch, cfg)


def test_na_duvida_pergunta_sim_envia_e_aprende_a_grafia(tmp_path, monkeypatch):
    controlador, eventos, fabrica, falas = _com_duvida(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creu arruma o login")
        assert controlador._rota_pendente is not None and not fabrica.pontes.get("kreux")
        assert controlador._calcular_estado()[0] is ev.Estado.APROVACAO
        await esperar(lambda: "É o kreux?" in falas)
        controlador._responder_rota(True)
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert fabrica.pontes["kreux"].recebidos == ["arruma o login"]
        assert controlador._estado_salvo.apelidos_aprendidos(projeto(controlador, "kreux").caminho) == ["creu"]
        # na próxima vez, a grafia aprendida já convence sozinha
        _falar_pedido(controlador, "no creu roda os testes")
        assert controlador._rota_pendente is None
        await esperar(lambda: len(fabrica.pontes["kreux"].recebidos) == 2)

    _rodar(cenario)


def test_na_duvida_nao_cai_no_foco_e_nao_aprende(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = _com_duvida(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creu arruma o login")
        controlador._responder_rota(False)  # não é o kreux e não há outro candidato: a linha em foco
        await esperar(lambda: fabrica.pontes["site"].recebidos)
        assert fabrica.pontes["site"].recebidos == ["no creu arruma o login"]
        assert controlador._estado_salvo.apelidos_aprendidos(projeto(controlador, "kreux").caminho) == []

    _rodar(cenario)


def test_sem_resposta_o_pedido_vai_para_o_foco(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = _com_duvida(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creu arruma o login")
        controlador._rota_sem_resposta(controlador._rota_pendente.id)
        await esperar(lambda: fabrica.pontes["site"].recebidos)
        assert controlador._rota_pendente is None

    _rodar(cenario)


def test_resposta_falada_sim_resolve_a_pergunta(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = _com_duvida(tmp_path, monkeypatch)
    controlador._reconhecedor = reconhecedor = _ReconhecedorFalso()

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creu arruma o login")
        reconhecedor.ouvidos = ["Sim."]
        await controlador._tratar_fala(_fala())
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        assert controlador._rota_pendente is None

    _rodar(cenario)


def test_falar_outra_coisa_no_lugar_do_sim_manda_o_pedido_ao_foco(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = _com_duvida(tmp_path, monkeypatch)
    controlador._reconhecedor = reconhecedor = _ReconhecedorFalso()

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creu arruma o login")
        reconhecedor.ouvidos = ["Lista os testes que falharam por favor"]
        await controlador._tratar_fala(_fala())
        await esperar(lambda: fabrica.pontes["site"].recebidos)
        assert controlador._rota_pendente is None
        assert fabrica.pontes["site"].recebidos[0] == "no creu arruma o login"

    _rodar(cenario)


def test_palavra_de_parar_cancela_a_pergunta(tmp_path, monkeypatch):
    controlador, _eventos, fabrica, _falas = _com_duvida(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creu arruma o login")
        await controlador._parar_tudo()
        assert controlador._rota_pendente is None
        await asyncio.sleep(0.05)
        assert not fabrica.pontes["site"].recebidos and not fabrica.pontes.get("kreux")

    _rodar(cenario)


def test_dica_do_whisper_leva_os_nomes_certos_dos_projetos(tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    dica = controlador._dica()
    assert "kreux" in dica and "educai" in dica and "site" in dica


def test_resolver_projeto_por_som_e_por_grafia_aprendida(tmp_path, monkeypatch):
    controlador, _eventos, _fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    assert controlador._resolver_projeto("o creus").nome == "kreux"
    assert controlador._resolver_projeto("banana") is None
    controlador._estado_salvo.aprender_apelido(projeto(controlador, "educai").caminho, "escola")
    assert controlador._resolver_projeto("a escola").nome == "educai"


def test_estado_guarda_grafias_e_pedidos_e_le_arquivo_antigo(tmp_path):
    caminho = tmp_path / "estado.json"
    estado = Estado(caminho)
    assert estado.aprender_apelido("C:/proj/kreux", "creus") is True
    assert estado.aprender_apelido("C:/proj/kreux", "Creus") is False  # já sabe (sem diferença de caixa)
    estado.guardar_pedido("C:/proj/kreux", "arruma o login")
    de_novo = Estado(caminho)
    assert de_novo.apelidos_aprendidos("C:/proj/kreux") == ["creus"]
    assert de_novo.ultimos_pedidos("C:/proj/kreux") == ["arruma o login"]
    de_novo.esquecer_apelido("C:/proj/kreux", "CREUS")
    assert Estado(caminho).apelidos_aprendidos("C:/proj/kreux") == []
    caminho.write_text('{"projeto_atual": "x", "sessoes": {"a": "b"}}', encoding="utf-8")  # sem as chaves novas
    antigo = Estado(caminho)
    assert antigo.projeto_atual == "x" and antigo.apelidos_aprendidos("C:/proj/kreux") == []
    for i in range(30):
        antigo.guardar_pedido("C:/p", f"pedido {i}")
    assert len(antigo.ultimos_pedidos("C:/p")) == 20 and antigo.ultimos_pedidos("C:/p")[-1] == "pedido 29"


def test_musica_nao_passa_pelo_roteador(tmp_path, monkeypatch):
    from assistente_local import midia

    controlador, _eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)
    chamado = []

    async def executar(acao, passos):
        chamado.append(acao)
        return True

    monkeypatch.setattr(midia, "executar", executar)

    async def cenario():
        await preparar(controlador)
        assert await controlador._tentar_midia("pausa a música")
        assert chamado and not any(p.recebidos for p in fabrica.pontes.values())

    _rodar(cenario)


def test_chave_da_linha_do_kreux_bate_com_a_fala_roteada(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _falas = criar_controlador(tmp_path, monkeypatch)

    async def cenario():
        await preparar(controlador)
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        _falar_pedido(controlador, "no creus lista os arquivos")
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        fala = [e for e in eventos if isinstance(e, ev.FalaUsuario)][-1]
        assert fala.linha == chave_da_linha(projeto(controlador, "kreux").caminho)

    _rodar(cenario)
