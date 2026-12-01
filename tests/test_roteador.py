"""O roteador: para qual projeto vai um pedido falado (sem chamar nenhum modelo)."""

import time

import pytest

from assistente_local import config
from assistente_local.roteador import NOME_AREA_LIVRE, Roteador, prefixo_de_projeto
from assistente_local.vocabulario import Vocabulario, palavras


def _projetos(tmp_path):
    nomes = ["Kreux", "Enbala", "Hércules", "site"]
    for nome in nomes:
        (tmp_path / nome).mkdir(exist_ok=True)
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    return livre, [livre, *[config.Projeto(n, str(tmp_path / n)) for n in nomes]]


def _roteador(**mudancas):
    cfg = config.Linhas()
    for campo, valor in mudancas.items():
        setattr(cfg, campo, valor)
    return Roteador(cfg, Vocabulario())


def _nome(decisao):
    return decisao.projeto.nome if decisao.projeto else None


def test_marcador_explicito_remove_o_prefixo(tmp_path):
    livre, projetos = _projetos(tmp_path)
    d = _roteador().rotear("no projeto Kreux, arruma o login", projetos, projetos[4], livre)
    assert (_nome(d), d.texto, d.motivo) == ("Kreux", "arruma o login", "nome_dito")


def test_creus_vira_kreux(tmp_path):
    livre, projetos = _projetos(tmp_path)
    for fala in ("no Creus lista os arquivos", "para o projeto Kreus, lista os arquivos", "Cruz, lista os arquivos"):
        d = _roteador().rotear(fala, projetos, projetos[4], livre)
        assert _nome(d) == "Kreux", fala
        assert d.texto == "lista os arquivos"


def test_citacao_no_meio_corrige_a_grafia_e_mantem_a_frase(tmp_path):
    livre, projetos = _projetos(tmp_path)
    d = _roteador().rotear("o login do creus está quebrado", projetos, projetos[4], livre)
    assert (_nome(d), d.motivo) == ("Kreux", "citado")
    assert d.texto == "o login do Kreux está quebrado"


def test_so_o_nome_muda_o_foco(tmp_path):
    livre, projetos = _projetos(tmp_path)
    d = _roteador().rotear("Kreux.", projetos, projetos[4], livre)
    assert (_nome(d), d.texto, d.motivo) == ("Kreux", "", "nome_dito")


def test_sem_pista_vai_para_o_foco_ou_para_a_linha_geral(tmp_path):
    livre, projetos = _projetos(tmp_path)
    foco = projetos[2]  # Enbala
    d = _roteador().rotear("me explica como funciona o cache", projetos, foco, livre)
    assert (_nome(d), d.motivo) == ("Enbala", "foco")
    d = _roteador(sem_pista="geral").rotear("me explica como funciona o cache", projetos, foco, livre)
    assert (_nome(d), d.motivo) == (NOME_AREA_LIVRE, "geral")
    d = _roteador().rotear("me explica como funciona o cache", projetos, None, livre)
    assert _nome(d) == NOME_AREA_LIVRE  # ainda sem foco


def test_nome_parecido_demais_com_dois_projetos_vira_duvida(tmp_path):
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    projetos = [livre, config.Projeto("Kreux", str(tmp_path / "a")), config.Projeto("Creus", str(tmp_path / "b"))]
    d = _roteador().rotear("no kreus arruma o login", projetos, projetos[1], livre)
    assert d.motivo == "duvida" and d.projeto is None
    assert {c.projeto.nome for c in d.candidatos} == {"Kreux", "Creus"}


def test_nome_meio_parecido_pergunta_em_vez_de_chutar(tmp_path):
    livre, projetos = _projetos(tmp_path)
    d = _roteador(similaridade_nome_minima=0.95).rotear("no creu arruma o login", projetos, projetos[2], livre)
    assert d.motivo == "duvida"
    assert d.candidatos[0].projeto.nome == "Kreux" and d.candidatos[0].ouvido == "creu"
    assert d.candidatos[0].texto == "arruma o login"


def test_area_livre_so_e_alvo_se_for_o_padrao(tmp_path):
    livre, projetos = _projetos(tmp_path)
    d = _roteador().rotear("na área livre abre o navegador", projetos, projetos[1], livre)
    assert _nome(d) == "Kreux" or d.motivo == "foco"  # nunca roteia por citação para a Área livre
    assert d.motivo != "nome_dito" or _nome(d) != NOME_AREA_LIVRE


def test_aprendidas_somam_aos_apelidos(tmp_path):
    livre, projetos = _projetos(tmp_path)
    sem = Roteador(config.Linhas(), Vocabulario())
    com = Roteador(config.Linhas(), Vocabulario(), lambda p: ["marlin"] if p.nome == "Hércules" else [])
    foco = projetos[2]
    assert sem.rotear("no marlin roda os testes", projetos, foco, livre).motivo != "nome_dito"
    d = com.rotear("no marlin roda os testes", projetos, foco, livre)
    assert (_nome(d), d.texto) == ("Hércules", "roda os testes")


def test_apelido_do_projeto_na_config_vale(tmp_path):
    livre, projetos = _projetos(tmp_path)
    projetos[1].apelidos = ["a loja"]
    d = _roteador().rotear("na loja arruma o checkout", projetos, projetos[2], livre)
    assert (_nome(d), d.texto) == ("Kreux", "arruma o checkout")


def _vocabulario(tmp_path, nomes_e_textos):
    vocab = Vocabulario()
    projetos = []
    for nome, readme, arquivos in nomes_e_textos:
        pasta = tmp_path / nome
        pasta.mkdir()
        (pasta / "README.md").write_text(readme, encoding="utf-8")
        for arquivo in arquivos:
            (pasta / arquivo).write_text("x", encoding="utf-8")
        projeto = config.Projeto(nome, str(pasta))
        vocab.atualizar(str(pasta), nome)
        projetos.append(projeto)
    return vocab, projetos


def test_assunto_escolhe_o_projeto_com_margem(tmp_path):
    vocab, projetos = _vocabulario(
        tmp_path,
        [
            ("loja", "# Loja virtual\nCheckout, carrinho e pagamento com cartão.", ["checkout.py", "carrinho.py"]),
            ("diario", "# Diário\nNotas pessoais, humor e hábitos.", ["habitos.py", "humor.py"]),
            ("blog", "# Blog\nPostagens e comentários.", ["postagens.py"]),
        ],
    )
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    roteador = Roteador(config.Linhas(), vocab)
    d = roteador.rotear("o carrinho não está somando o checkout direito", [livre, *projetos], projetos[1], livre)
    assert (_nome(d), d.motivo) == ("loja", "assunto")
    d = roteador.rotear("registra o meu humor de hoje", [livre, *projetos], projetos[0], livre)
    assert (_nome(d), d.motivo) == ("diario", "assunto")


def test_assunto_sem_margem_vira_duvida_e_sem_vocabulario_vai_ao_foco(tmp_path):
    vocab, projetos = _vocabulario(
        tmp_path,
        [("a", "# A\nRelatórios financeiros mensais.", []), ("b", "# B\nRelatórios financeiros anuais.", [])],
    )
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    # "relatórios financeiros" só serve para dizer "é de finanças": nos dois projetos, então vale ~0 (palavra comum)
    d = Roteador(config.Linhas(), vocab).rotear("gera os relatórios financeiros", [livre, *projetos], projetos[0], livre)
    assert d.motivo in ("foco", "duvida")
    d = Roteador(config.Linhas(rotear_por_assunto=False), vocab).rotear(
        "gera os relatórios mensais", [livre, *projetos], projetos[1], livre
    )
    assert (_nome(d), d.motivo) == ("b", "foco")


def test_continuacao_curta_nunca_roteia_por_assunto(tmp_path):
    vocab, projetos = _vocabulario(
        tmp_path, [("loja", "# Loja\nCheckout.", ["checkout.py"]), ("diario", "# Diário\nHumor.", ["humor.py"])]
    )
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    roteador = Roteador(config.Linhas(), vocab)
    for fala in ("sim", "continua", "pode seguir", "e agora?", "não"):
        d = roteador.rotear(fala, [livre, *projetos], projetos[1], livre)
        assert (_nome(d), d.motivo) == ("diario", "foco"), fala


def test_pedidos_recentes_entram_no_assunto(tmp_path):
    vocab, projetos = _vocabulario(tmp_path, [("a", "# A", []), ("b", "# B", [])])
    vocab.registrar_pedido(projetos[0].caminho, "ajusta o relatório de vendas trimestral")
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    d = Roteador(config.Linhas(), vocab).rotear("revisa o relatório de vendas", [livre, *projetos], projetos[1], livre)
    assert (_nome(d), d.motivo) == ("a", "assunto")


def test_vocabulario_ignora_lixo_e_nao_quebra_sem_pasta(tmp_path):
    pasta = tmp_path / "proj"
    (pasta / "node_modules" / "lib").mkdir(parents=True)
    (pasta / "node_modules" / "lib" / "segredo.js").write_text("x")
    (pasta / "src").mkdir()
    (pasta / "src" / "pagamento.py").write_text("x")
    vocab = Vocabulario()
    vocab.atualizar(str(pasta), "proj")
    vocab.atualizar(str(tmp_path / "nao-existe"), "fantasma")  # não levanta erro
    notas = vocab.pontuar_todos("pagamento e segredo", [str(pasta), str(tmp_path / "nao-existe")])
    assert notas[str(pasta)] > 0 and notas[str(tmp_path / "nao-existe")] == 0


def test_palavras_tira_acento_stopwords_e_separa_camelcase():
    assert palavras("O meuLogin está Ótimo, com 123 itens") == ["meu", "login", "otimo", "itens"]


def test_roteamento_e_rapido_com_muitos_projetos(tmp_path):
    projetos = [config.Projeto(f"projeto{i}", str(tmp_path / f"p{i}")) for i in range(40)]
    livre = config.Projeto(NOME_AREA_LIVRE, str(tmp_path / "livre"))
    roteador = Roteador(config.Linhas(), Vocabulario())
    inicio = time.perf_counter()
    for _ in range(20):
        roteador.rotear("no projeto17 arruma o login do usuário na tela inicial", [livre, *projetos], projetos[0], livre)
    assert (time.perf_counter() - inicio) / 20 < 0.05


@pytest.mark.parametrize("texto", ["", "   "])
def test_texto_vazio_nao_quebra(tmp_path, texto):
    livre, projetos = _projetos(tmp_path)
    d = _roteador().rotear(texto, projetos, projetos[1], livre)
    assert d.texto.strip() == ""


def test_prefixo_de_projeto_atalho(tmp_path):
    livre, projetos = _projetos(tmp_path)
    achado, pedido = prefixo_de_projeto("para o hercules, anota isso", projetos)
    assert achado.nome == "Hércules" and pedido == "anota isso"
