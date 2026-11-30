from assistente_local import eventos as ev
from assistente_local.historico import Historico


def _conversa(historico: Historico) -> None:
    historico.registrar_evento(ev.FalaUsuario("cria um PDF com o relatório"))
    historico.registrar_evento(ev.InicioResposta())
    historico.registrar_evento(ev.AcaoClaude("Escrevendo C:/x/relatorio.pdf", "Write"))
    historico.registrar_evento(ev.TextoClaude("Criei o arquivo `C:/x/relatorio.pdf`."))
    historico.registrar_evento(ev.FimResposta("Criei o relatório.", 3.2, 0.01, arquivos=["C:/x/relatorio.pdf"]))


def test_grava_e_retoma_pela_sessao(tmp_path):
    historico = Historico(tmp_path)
    assert historico.abrir("projeto", "C:/projeto", None) == []
    _conversa(historico)
    historico.associar_sessao("sessao-1")

    outro = Historico(tmp_path)  # como se o app tivesse sido reaberto
    entradas = outro.abrir("projeto", "C:/projeto", "sessao-1")
    tipos = [e["tipo"] for e in entradas]
    assert tipos == ["voce", "inicio_resposta", "acao", "claude", "fim"]
    assert entradas[-1]["arquivos"] == ["C:/x/relatorio.pdf"]


def test_conversa_nova_vai_para_outro_arquivo(tmp_path):
    historico = Historico(tmp_path)
    historico.abrir("projeto", "C:/projeto", None)
    _conversa(historico)
    primeiro = historico.arquivo_atual
    historico.abrir("projeto", "C:/projeto", None)
    assert historico.arquivo_atual is None  # só cria o arquivo na primeira mensagem
    historico.registrar_evento(ev.FalaUsuario("outra coisa"))
    assert historico.arquivo_atual != primeiro
    assert len(historico.listar()) == 2


def test_nada_e_gravado_sem_mensagens(tmp_path):
    historico = Historico(tmp_path)
    historico.abrir("projeto", "C:/projeto", None)
    historico.registrar_evento(ev.NivelMicrofone(0.5, False))
    assert historico.listar() == []


def test_exporta_markdown(tmp_path):
    historico = Historico(tmp_path)
    historico.abrir("projeto", "C:/projeto", None)
    _conversa(historico)
    texto = historico.exportar_markdown(historico.arquivo_atual)
    assert "**Você:** cria um PDF com o relatório" in texto
    assert "`C:/x/relatorio.pdf`" in texto
    assert "🔊 *Criei o relatório.*" in texto
    resumo = historico.listar()[0]
    assert resumo.titulo == "cria um PDF com o relatório"
    assert resumo.projeto == "projeto"


def test_barra_lateral_agrupa_por_projeto():
    from datetime import datetime
    from types import SimpleNamespace

    import pytest

    pytest.importorskip("PySide6")
    from assistente_local.interface.barra_lateral import agrupar_por_projeto

    def conversa(projeto, dia):
        return SimpleNamespace(projeto=projeto, caminho_projeto="", atualizado=datetime(2026, 11, dia))

    grupos = agrupar_por_projeto([conversa("a", 1), conversa("b", 20), conversa("a", 30), conversa("b", 2)])
    assert [(p, [c.atualizado.day for c in cs]) for p, cs in grupos] == [("a", [30, 1]), ("b", [20, 2])]


def test_nome_do_projeto_novo_nao_repete():
    import pytest

    pytest.importorskip("PySide6")
    from assistente_local.interface.barra_lateral import nome_do_projeto

    assert nome_do_projeto("/dev/site", set()) == "site"
    assert nome_do_projeto("/dev/site", {"Site"}) == "site (dev)"
    assert nome_do_projeto("/dev/site", {"site", "site (dev)"}) == "site 2"


def test_apagar_conversas_de_um_projeto(tmp_path):
    from assistente_local.historico import Historico

    historico = Historico(tmp_path / "conversas")
    for nome in ("a", "b"):
        historico.abrir(nome, str(tmp_path / nome), f"sessao-{nome}")
        historico.registrar({"tipo": "voce", "texto": nome})
    historico.abrir("a", str(tmp_path / "a"), "sessao-a")
    assert historico.apagar_projeto(str(tmp_path / "a")) == 1
    assert [r.projeto for r in historico.listar()] == ["b"]
    assert historico.arquivo_atual is None
    assert Historico(tmp_path / "conversas").abrir("a", str(tmp_path / "a"), "sessao-a") == []


def test_projeto_removido_sai_da_lista_sem_apagar_a_pasta(tmp_path):
    from assistente_local import config as cfgmod

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cfg = cfgmod.Config()
    cfg.projetos.pastas_raiz = [str(tmp_path)]
    cfg.projetos.lista = []
    cfg.projetos.removidos = [str(tmp_path / "a")]
    assert [p.nome for p in cfgmod.projetos_disponiveis(cfg)] == ["b"]
    assert (tmp_path / "a").is_dir()
