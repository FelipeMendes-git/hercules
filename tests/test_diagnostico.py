"""O modo diagnóstico: o que grava, o que não grava, o relatório e as marcações."""

import asyncio
import json
import logging
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assistente_local import config, diagnostico  # noqa: E402
from assistente_local import eventos as ev  # noqa: E402
from assistente_local.leitura import interpretar_marca  # noqa: E402
from assistente_local.ponte_claude import UsoContexto  # noqa: E402


@pytest.fixture(autouse=True)
def _sem_diagnostico_sobrando():
    diagnostico.desligar()
    yield
    diagnostico.desligar()


def _ler(arquivo):
    return [json.loads(l) for l in arquivo.read_text(encoding="utf-8").splitlines() if l.strip()]


def _rodar(cenario):
    asyncio.run(cenario())


def _cfg(**mudancas):
    cfg = config.Config()
    cfg.diagnostico.ligado = True
    for campo, valor in mudancas.items():
        setattr(cfg.diagnostico, campo, valor)
    return cfg


# ---------------------------------------------------------------------- gravação
def test_desligado_por_padrao_e_nao_grava_nada(tmp_path):
    assert config.Config().diagnostico.ligado is False
    assert not diagnostico.ligado()
    diagnostico.evento("qualquer", x=1)  # não faz nada e não levanta erro
    assert not (tmp_path / "diagnostico").exists()
    assert diagnostico.texto("segredo") is None


def test_ligar_grava_inicio_e_fim_e_cada_evento_na_hora(tmp_path):
    arquivo = diagnostico.ligar(tmp_path / "d")
    assert diagnostico.ligado() and arquivo.parent == tmp_path / "d" and arquivo.suffix == ".jsonl"
    diagnostico.evento("teste", a=1, b="dois", vazio=None)
    linhas = _ler(arquivo)  # já está no disco, sem esperar fechar
    assert [l["tipo"] for l in linhas] == ["inicio", "teste"]
    assert linhas[1]["a"] == 1 and linhas[1]["b"] == "dois" and "vazio" not in linhas[1]
    assert "t" in linhas[1] and "m" in linhas[1]
    diagnostico.desligar()
    assert not diagnostico.ligado() and _ler(arquivo)[-1]["tipo"] == "fim"
    diagnostico.evento("depois", x=1)  # desligado de novo: ignorado
    assert _ler(arquivo)[-1]["tipo"] == "fim"


def test_textos_so_entram_se_o_usuario_deixar(tmp_path):
    diagnostico.ligar(tmp_path / "d", textos=False)
    assert diagnostico.texto("arruma o login do kreux") is None
    diagnostico.desligar()
    diagnostico.ligar(tmp_path / "d2", textos=True)
    assert diagnostico.texto("arruma o login do kreux", limite=10) == "arruma o l"


def test_medir_grava_a_duracao_e_o_que_o_trecho_acrescentou(tmp_path):
    arquivo = diagnostico.ligar(tmp_path / "d")
    with diagnostico.medir("trecho", linha="x") as extras:
        extras["itens"] = 3
    registro = [l for l in _ler(arquivo) if l["tipo"] == "trecho"][0]
    assert registro["linha"] == "x" and registro["itens"] == 3 and registro["s"] >= 0


def test_avisos_e_erros_do_log_entram_no_registro(tmp_path):
    arquivo = diagnostico.ligar(tmp_path / "d")
    logging.getLogger("teste.diag").warning("algo estranho aconteceu")
    logging.getLogger("teste.diag").info("isto é só informação")
    diagnostico.desligar()
    logs = [l for l in _ler(arquivo) if l["tipo"] == "log"]
    assert len(logs) == 1 and logs[0]["nivel"] == "WARNING" and "estranho" in logs[0]["msg"]
    logging.getLogger("teste.diag").warning("depois de desligar não entra")
    assert len([l for l in _ler(arquivo) if l["tipo"] == "log"]) == 1


def test_log_detalhado_liga_e_desliga_com_o_app_rodando():
    from assistente_local import logs

    anterior = logging.getLogger().level
    try:
        logs.definir_detalhado(True)
        assert logging.getLogger().level == logging.DEBUG
        assert logging.getLogger("httpx").level == logging.WARNING  # as bibliotecas barulhentas seguem quietas
        logs.definir_detalhado(False)
        assert logging.getLogger().level == logging.INFO
    finally:
        logging.getLogger().setLevel(anterior)


def test_config_do_diagnostico_vai_e_volta(tmp_path):
    cfg = _cfg(gravar_textos=True, intervalo_amostra_s=5.0)
    arquivo = tmp_path / "config.toml"
    config.salvar(cfg, arquivo)
    lida = config.carregar(arquivo)
    assert lida.diagnostico.ligado and lida.diagnostico.gravar_textos and lida.diagnostico.intervalo_amostra_s == 5.0
    arquivo.write_text("[ativacao]\nnome = 'Hércules'\n", encoding="utf-8")
    assert config.carregar(arquivo).diagnostico.ligado is False  # configuração antiga: desligado


# ---------------------------------------------------------------------- dentro do controlador
def test_um_pedido_inteiro_deixa_os_tempos_de_cada_etapa(tmp_path, monkeypatch):
    controlador, _e, fabrica, falas = criar_controlador(tmp_path, monkeypatch, _cfg())
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        assert diagnostico.ligado()
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.05, fala="Pronto."))
        fabrica.pontes["site"].uso = UsoContexto(20000, 200000, 10.0)
        controlador._rascunho = ["lista os arquivos do projeto"]
        controlador._enviar_rascunho()
        await esperar(lambda: falas, limite=3.0)
        eventos = _ler(diagnostico.arquivo_atual())
        tipos = [e["tipo"] for e in eventos]
        assert {"inicio", "sessao", "foco", "pedido", "turno", "fala"} <= set(tipos)
        pedido = next(e for e in eventos if e["tipo"] == "pedido")
        assert pedido["motivo"] in ("foco", "geral") and pedido["decisao_ms"] >= 0 and pedido["chars"] == 28
        assert "texto" not in pedido  # os textos não são gravados por padrão
        turno = next(e for e in eventos if e["tipo"] == "turno")
        for campo in ("total_s", "abrir_s", "vaga_s", "primeiro_s", "sessao_aberta", "projeto", "acoes", "chars"):
            assert campo in turno, campo
        assert turno["projeto"] == "site" and turno["total_s"] >= 0.03 and not turno.get("erro")
        fala = next(e for e in eventos if e["tipo"] == "fala")
        assert fala["tipo_fala"] == "RESPOSTA" and fala["espera_s"] >= 0 and fala["ponta_a_ponta_s"] >= 0.03
        assert fala["cortada"] is False
        sessao = next(e for e in eventos if e["tipo"] == "sessao")
        assert sessao["max_paralelas"] == 3 and sessao["memoria_externa"] is False

    _rodar(cenario)


def test_fila_vaga_aprovacao_e_renovacao_aparecem(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg.linhas.max_paralelas = 1
    controlador, _e, fabrica, falas = criar_controlador(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        site = controlador._foco
        # um turno longo com pedido na fila
        fabrica.pontes["site"].roteiros.append(Roteiro(atraso=0.3, acao="Edit", permissao=("Bash", {"command": "npm test"})))
        controlador._mandar_para_o_claude("primeiro", linha=site)
        await esperar(lambda: controlador._aprovacoes)
        controlador._mandar_para_o_claude("segundo", linha=site)
        controlador._resolver_aprovacao(controlador._aprovacao.id, True, False, "voz")
        await esperar(lambda: len(fabrica.pontes["site"].recebidos) == 2 and not site.pensando)
        # outro projeto precisa da vaga (max 1): o site descansa
        await controlador._preparar_projeto(projeto(controlador, "educai"), anunciar=False)
        educai = controlador._foco
        controlador._mandar_para_o_claude("terceiro", linha=educai)
        await esperar(lambda: fabrica.pontes["educai"].recebidos)
        # e uma renovação
        fabrica.pontes["educai"].uso = UsoContexto(120000, 200000, 60.0)
        controlador._mandar_para_o_claude("quarto", linha=educai)
        await esperar(lambda: fabrica.pontes["educai"].esquecidas == 1)
        eventos = _ler(diagnostico.arquivo_atual())
        por_tipo = {t: [e for e in eventos if e["tipo"] == t] for t in ("fila", "aprovacao", "vaga", "renovacao")}
        assert por_tipo["fila"] and por_tipo["fila"][0]["espera_s"] >= 0.1 and por_tipo["fila"][0]["itens"] == 1
        aprovacao = por_tipo["aprovacao"][0]
        assert aprovacao["por"] == "voz" and aprovacao["aprovado"] and aprovacao["resposta_s"] is not None
        assert any(v["acao"] == "descansou" and v["de"] == "site" for v in por_tipo["vaga"])
        renovacao = por_tipo["renovacao"][0]
        assert renovacao["motivo"] == "tamanho" and renovacao["tokens_antes"] == 120000 and renovacao["total_s"] >= 0
        assert renovacao["ok"] is True and "resumo_s" in renovacao
        turnos = [e for e in eventos if e["tipo"] == "turno"]
        assert any(t["atraso_s"] and t["atraso_s"] >= 0.1 for t in turnos)  # o pedido da fila esperou até o turno começar

    _rodar(cenario)


def test_textos_gravados_quando_o_usuario_pede(tmp_path, monkeypatch):
    controlador, _e, fabrica, falas = criar_controlador(tmp_path, monkeypatch, _cfg(gravar_textos=True))

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        controlador._rascunho = ["lista os arquivos"]
        controlador._enviar_rascunho()
        await esperar(lambda: falas, limite=3.0)
        pedido = next(e for e in _ler(diagnostico.arquivo_atual()) if e["tipo"] == "pedido")
        assert pedido["texto"] == "lista os arquivos"

    _rodar(cenario)


def test_pergunta_de_rota_e_registrada(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg.linhas.similaridade_nome_minima = 0.95
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        await controlador._preparar_projeto(projeto(controlador, "site"), anunciar=False)
        controlador._rascunho = ["no creu arruma o login"]
        controlador._enviar_rascunho()
        controlador._responder_rota(True)
        await esperar(lambda: fabrica.pontes.get("kreux") and fabrica.pontes["kreux"].recebidos)
        eventos = _ler(diagnostico.arquivo_atual())
        duvida = next(e for e in eventos if e["tipo"] == "rota_duvida")
        assert duvida["resposta"] == "sim" and duvida["projeto"] == "kreux"
        pedido = [e for e in eventos if e["tipo"] == "pedido"][0]
        assert pedido["motivo"] == "duvida" and pedido["candidatos"] == ["kreux"]

    _rodar(cenario)


def test_amostrador_mede_travadas_memoria_e_processos(tmp_path, monkeypatch):
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg(intervalo_amostra_s=1.0))
    monkeypatch.setattr("assistente_local.plataforma.processos_descendentes", lambda: [("claude.exe", 300.0), ("conhost.exe", 5.0)])
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 4.5)

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        tarefa = asyncio.create_task(controlador._amostrador_diagnostico())
        try:
            await esperar(lambda: any(e["tipo"] == "amostra" for e in _ler(diagnostico.arquivo_atual())), limite=4.0)
        finally:
            tarefa.cancel()
        amostra = next(e for e in _ler(diagnostico.arquivo_atual()) if e["tipo"] == "amostra")
        assert amostra["ram_livre_gib"] == 4.5 and amostra["procs"] == 1 and amostra["procs_mb"] == 300.0 and amostra["filhos"] == 2
        assert amostra["lag_p95_ms"] >= 0 and amostra["lag_max_ms"] >= amostra["lag_p95_ms"] and amostra["app_mb"] > 0

    _rodar(cenario)


def test_amostrador_enxerga_o_controlador_travado(tmp_path, monkeypatch):
    import time

    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg(intervalo_amostra_s=1.0))
    monkeypatch.setattr("assistente_local.plataforma.processos_descendentes", lambda: [])

    async def cenario():
        await preparar(controlador)
        controlador._aplicar_diagnostico()
        tarefa = asyncio.create_task(controlador._amostrador_diagnostico())
        await asyncio.sleep(0.2)
        time.sleep(0.8)  # código bloqueando o loop do controlador: é exatamente o gargalo que queremos achar
        try:
            await esperar(lambda: any(e["tipo"] == "amostra" for e in _ler(diagnostico.arquivo_atual())), limite=4.0)
        finally:
            tarefa.cancel()
        amostra = next(e for e in _ler(diagnostico.arquivo_atual()) if e["tipo"] == "amostra")
        assert amostra["lag_max_ms"] >= 500

    _rodar(cenario)


def test_ligar_e_desligar_pela_configuracao_com_o_app_rodando(tmp_path, monkeypatch):
    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, config.Config())
    assert not diagnostico.ligado()
    controlador.cfg.diagnostico.ligado = True
    controlador._aplicar_diagnostico()
    assert diagnostico.ligado() and diagnostico.arquivo_atual().parent == tmp_path / "dados" / "diagnostico"
    assert logging.getLogger().level == logging.DEBUG
    controlador.cfg.diagnostico.ligado = False
    controlador._aplicar_diagnostico()
    assert not diagnostico.ligado() and logging.getLogger().level == logging.INFO


# ---------------------------------------------------------------------- marcações
def test_frases_para_marcar_um_momento():
    assert interpretar_marca("marca isso") == ""
    assert interpretar_marca("Marca esse momento.") == ""
    assert interpretar_marca("anota um problema: demorou muito para responder") == "demorou muito para responder"
    assert interpretar_marca("marque isso como lento") == "lento"
    assert interpretar_marca("arruma o login") is None
    assert interpretar_marca("marca o item da lista") is None
    assert interpretar_marca("") is None


def test_marcar_so_funciona_com_o_diagnostico_ligado(tmp_path, monkeypatch):
    controlador, eventos, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, config.Config())

    async def cenario():
        await preparar(controlador)
        assert not await controlador._tentar_marcar("marca isso")  # desligado: é um pedido comum
        controlador.cfg.diagnostico.ligado = True
        controlador._aplicar_diagnostico()
        assert await controlador._tentar_marcar("anota um problema: a resposta demorou")
        assert not await controlador._tentar_marcar("explica o código")
        marca = next(e for e in _ler(diagnostico.arquivo_atual()) if e["tipo"] == "marca")
        assert marca["nota"] == "a resposta demorou"
        assert any(isinstance(e, ev.Aviso) and "marcado" in e.mensagem for e in eventos)
        controlador.marcar_momento("pelo menu")  # fora do loop de eventos: usa o loop do controlador
        await asyncio.sleep(0.05)
        assert sum(1 for e in _ler(diagnostico.arquivo_atual()) if e["tipo"] == "marca") == 2

    _rodar(cenario)


# ---------------------------------------------------------------------- relatório
def _evento(t, m, tipo, **campos):
    return {"t": f"2026-12-01T10:{int(m // 60):02d}:{int(m % 60):02d}.000", "m": float(m), "tipo": tipo, **campos}


def _gravar(arquivo, eventos):
    arquivo.write_text("\n".join(json.dumps(e) for e in eventos) + "\n", encoding="utf-8")


def _dia_bom():
    e = [_evento(0, 0, "inicio")]
    for i in range(10):
        m = 10 + i * 20
        e += [
            _evento(0, m, "stt", estagio="leve", tempo_s=0.2, audio_s=1.5),
            _evento(0, m + 0.3, "stt", estagio="preciso", tempo_s=0.8, audio_s=3.0),
            _evento(0, m + 1, "pedido", motivo="nome_dito" if i % 2 else "foco", decisao_ms=1.2, projeto="kreux"),
            _evento(0, m + 2, "turno", projeto="kreux", linha="k", total_s=6.0, abrir_s=0.0, vaga_s=0.0, primeiro_s=2.0,
                    sessao_aberta=False, acoes=3, custo=0.05),
            _evento(0, m + 3, "fala", tipo_fala="RESPOSTA", espera_s=0.5, duracao_s=3.0, ponta_a_ponta_s=5.0, cortada=False),
        ]
    e += [_evento(0, 100, "amostra", lag_p95_ms=20, lag_max_ms=80, ram_livre_gib=6.0, procs=2, procs_mb=900, app_mb=700, conectadas=2)]
    return e


def test_relatorio_de_um_periodo_bom_so_tem_elogios(tmp_path):
    arquivo = tmp_path / "2026-12-01_10-00-00.jsonl"
    _gravar(arquivo, _dia_bom())
    texto = diagnostico.resumir([arquivo])
    assert texto.startswith("# Relatório do diagnóstico")
    assert "10 pedidos" in texto and "10 turnos" in texto and "US$ 0.50" in texto
    assert "## O que foi bem" in texto and "## O que melhorar" in texto
    assert "O app começa a responder logo depois do pedido." in texto
    assert "Sempre sobrou memória" in texto and "O app não travou" in texto
    assert "Nada fora do normal" in texto
    assert "| Turno inteiro do Claude | 10 | 6.0 s |" in texto
    assert "nome dito antes do pedido: 5" in texto


def test_relatorio_aponta_os_gargalos_com_sugestao(tmp_path):
    eventos = _dia_bom()
    eventos += [
        _evento(0, 200 + i, "fala", tipo_fala="RESPOSTA", espera_s=9.0, duracao_s=2.0, ponta_a_ponta_s=30.0, cortada=True)
        for i in range(10)
    ]
    eventos += [_evento(0, 300 + i, "amostra", lag_p95_ms=400, lag_max_ms=3000, ram_livre_gib=0.7, procs=3, procs_mb=2500) for i in range(3)]
    eventos += [_evento(0, 320 + i, "pedido", motivo="duvida", decisao_ms=2.0) for i in range(8)]
    eventos += [_evento(0, 330 + i, "rota_duvida", resposta="sim", projeto="kreux") for i in range(8)]
    eventos += [_evento(0, 340 + i, "turno", projeto="enbala", linha="e", total_s=40.0, abrir_s=9.0, vaga_s=5.0, primeiro_s=8.0,
                        sessao_aberta=True, acoes=0, erro="falhou", interrompido=True) for i in range(8)]
    eventos += [_evento(0, 360, "memoria", motivo="tamanho", total_s=30, ok=False, erro="a skill falhou")]
    eventos += [_evento(0, 361, "log", nivel="ERROR", nome="assistente_local.x", msg="Falha ao fazer algo")] * 3
    arquivo = tmp_path / "2026-12-01_10-00-00.jsonl"
    _gravar(arquivo, eventos)
    texto = diagnostico.resumir([arquivo])
    melhorar = texto.split("## O que melhorar")[1]
    assert "Demora entre o pedido e a primeira fala" in melhorar
    assert "O controlador do app travou" in melhorar and "3000 ms" in melhorar
    assert "A memória livre chegou a 0.7 GiB" in melhorar
    assert "Muitas dúvidas de projeto" in melhorar
    assert "Respostas esperando a voz ficar livre" in melhorar
    assert "das falas foram cortadas" in melhorar
    assert "terminaram com erro" in melhorar and "foram interrompidos" in melhorar
    assert "memória externa falharam" in melhorar and "a skill falhou" in melhorar
    assert "precisaram abrir a sessão antes" in melhorar
    assert "3× [ERROR] assistente_local.x: Falha ao fazer algo" in texto  # agrupa o que se repete
    assert "perguntas \"é o X?\": 8 (você confirmou em 8)" in texto
    assert "Esperar vaga para abrir o Claude Code" in texto


def test_relatorio_mostra_o_que_aconteceu_em_volta_das_marcas(tmp_path):
    eventos = _dia_bom()
    eventos.append(_evento(0, 52.5, "marca", nota="essa resposta demorou demais"))
    eventos.append(_evento(0, 600, "marca"))  # sem nota e sem nada em volta
    arquivo = tmp_path / "2026-12-01_10-00-00.jsonl"
    _gravar(arquivo, eventos)
    texto = diagnostico.resumir([arquivo])
    secao = texto.split("## Momentos que você marcou")[1].split("## ")[0]
    assert "essa resposta demorou demais" in secao and "turno de kreux: 6.0 s" in secao
    assert "(sem nota)" in secao


def test_relatorio_sem_registros_e_com_arquivo_quebrado(tmp_path):
    assert "Nenhum registro encontrado" in diagnostico.resumir([])
    quebrado = tmp_path / "a.jsonl"
    quebrado.write_text('{"tipo": "inicio", "t": "2026-12-01T10:00:00", "m": 0}\nisto não é json\n[1,2]\n', encoding="utf-8")
    assert "# Relatório do diagnóstico" in diagnostico.resumir([quebrado])


def test_gerar_relatorio_salva_o_arquivo_e_usa_so_o_mais_recente_por_padrao(tmp_path):
    pasta = tmp_path / "d"
    pasta.mkdir()
    _gravar(pasta / "2026-12-01_09-00-00.jsonl", [_evento(0, 0, "inicio"), _evento(0, 1, "pedido", motivo="foco", decisao_ms=1)])
    _gravar(pasta / "2026-12-01_10-00-00.jsonl", _dia_bom())
    texto, destino = diagnostico.gerar_relatorio(False, pasta)
    assert destino is not None and destino.exists() and destino.suffix == ".md" and "10 pedidos" in texto
    tudo, _ = diagnostico.gerar_relatorio(True, pasta)
    assert "11 pedidos" in tudo and "2 sessão(ões)" in tudo
    sem_registros, nenhum = diagnostico.gerar_relatorio(False, tmp_path / "vazia")
    assert nenhum is None and "Nenhum registro" in sem_registros


def test_relatorio_pela_linha_de_comando(tmp_path, capsys):
    pasta = tmp_path / "d"
    pasta.mkdir()
    _gravar(pasta / "2026-12-01_10-00-00.jsonl", _dia_bom())
    assert diagnostico.main(["--pasta", str(pasta)]) == 0
    saida = capsys.readouterr().out
    assert "# Relatório do diagnóstico" in saida and "relatório salvo em" in saida


def test_percentis_e_estatistica():
    from assistente_local.diagnostico import Estatistica

    e = Estatistica([1.0, 2.0, 3.0, 4.0, 100.0])
    assert e.n == 5 and e.mediana == 3.0 and e.maximo == 100.0 and 4.0 <= e.p95 <= 100.0
    vazio = Estatistica([])
    assert vazio.n == 0 and vazio.p95 == 0.0 and vazio.maximo == 0.0


# ---------------------------------------------------------------------- interface
@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_aba_do_diagnostico_na_configuracao_e_relatorio_pelo_botao(app, tmp_path, monkeypatch):
    from assistente_local.interface import configuracoes
    from assistente_local.interface.configuracoes import DialogoConfiguracoes

    monkeypatch.setenv("ASSISTENTE_LOCAL_DADOS", str(tmp_path / "dados"))
    dialogo = DialogoConfiguracoes(config.Config())
    assert not dialogo._diag_ligado.isChecked() and not dialogo._diag_textos.isChecked()
    dialogo._diag_ligado.setChecked(True)
    dialogo._diag_textos.setChecked(True)
    dialogo._diag_intervalo.setValue(20)
    novo = dialogo.resultado()
    assert novo.diagnostico.ligado and novo.diagnostico.gravar_textos and novo.diagnostico.intervalo_amostra_s == 20.0

    dialogo._gerar_relatorio(False)  # ainda sem registros
    assert "Ainda não há registros" in dialogo._diag_situacao.text()
    pasta = diagnostico.pasta_registros()
    pasta.mkdir(parents=True)
    _gravar(pasta / "2026-12-01_10-00-00.jsonl", _dia_bom())
    abertos = []
    monkeypatch.setattr(configuracoes.acoes, "abrir", lambda caminho: abertos.append(caminho))
    dialogo._gerar_relatorio(False)
    assert abertos and abertos[0].endswith(".md") and "Relatório salvo" in dialogo._diag_situacao.text()
    monkeypatch.setattr(configuracoes.QMessageBox, "question", lambda *a, **k: configuracoes.QMessageBox.StandardButton.Yes)
    dialogo._apagar_registros()
    assert diagnostico.arquivos_de_registro() == [] and not list(pasta.glob("relatorio-*.md"))


def test_janela_mostra_que_o_diagnostico_esta_ligado(app, tmp_path, monkeypatch):
    from assistente_local.interface.janela import JanelaPrincipal

    controlador, _e, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg())
    janela = JanelaPrincipal(controlador.cfg, controlador)
    assert "diagnóstico ligado" in janela.windowTitle()
    assert janela._acoes_marcar and all(not a.isVisible() is False for a in janela._acoes_marcar)
    janela.cfg.diagnostico.ligado = False
    janela._atualizar_diagnostico()
    assert "diagnóstico" not in janela.windowTitle() and all(not a.isVisible() for a in janela._acoes_marcar)
