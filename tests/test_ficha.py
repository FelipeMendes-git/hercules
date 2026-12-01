import asyncio
import json

from assistente_local.ficha import (
    MAX_ARQUIVOS,
    Ficha,
    RepositorioDeFichas,
    atualizar_mecanica,
    mesclar_resumo_do_claude,
    renderizar_para_prompt,
)
from assistente_local.leitura import interpretar_renovacao
from assistente_local.ponte_claude import PonteClaude, UsoContexto


def test_atualizacao_mecanica_limita_arquivos_e_texto():
    ficha = Ficha(chave="k", projeto="kreux", caminho="C:/kreux")
    atualizar_mecanica(ficha, "arruma o login", ["a.py", "b.py"], "Feito. " * 400, mexeu=True)
    assert ficha.objetivo == "arruma o login" and ficha.ultimo_pedido == "arruma o login"
    assert ficha.arquivos == ["b.py", "a.py"] and ficha.alterada  # o mais recente primeiro
    assert len(ficha.ultima_resposta) <= 600
    atualizar_mecanica(ficha, "agora o logout", ["b.py"] + [f"x{i}.py" for i in range(40)], "", mexeu=False)
    assert ficha.arquivos[0] == "x39.py"  # o último arquivo mexido fica na frente
    assert len(ficha.arquivos) == MAX_ARQUIVOS and ficha.objetivo == "arruma o login"  # o objetivo não é trocado


def test_resumo_do_claude_preenche_as_quatro_secoes():
    ficha = Ficha(chave="k", arquivos=["velho.py"])
    mesclar_resumo_do_claude(
        ficha,
        "## Objetivo\nTerminar o checkout com Pix.\n\n## Decisões tomadas\n- Usar a API v2\n- Sem cartão por ora\n"
        "## Arquivos importantes\n- src/checkout.py: fluxo\n## Pendências\n1. Testar o estorno\n2) Documentar\n",
    )
    assert ficha.objetivo == "Terminar o checkout com Pix."
    assert ficha.decisoes == ["Usar a API v2", "Sem cartão por ora"]
    assert ficha.arquivos == ["src/checkout.py: fluxo", "velho.py"]
    assert ficha.pendencias == ["Testar o estorno", "Documentar"]


def test_resumo_fora_do_formato_vira_o_objetivo():
    ficha = Ficha(chave="k")
    mesclar_resumo_do_claude(ficha, "Estamos mexendo no login, falta o logout.")
    assert ficha.objetivo == "Estamos mexendo no login, falta o logout."
    mesclar_resumo_do_claude(ficha, "")
    assert ficha.objetivo == "Estamos mexendo no login, falta o logout."  # texto vazio não apaga


def test_render_cabe_no_limite_e_tem_o_essencial():
    ficha = Ficha(
        chave="k", projeto="kreux", objetivo="x" * 600, decisoes=["d" * 300] * 12,
        arquivos=[f"arq{i}.py" for i in range(25)], pendencias=["p" * 300] * 12, ultimo_pedido="y" * 400,
        ultima_resposta="z" * 600,
    )
    texto = renderizar_para_prompt(ficha)
    assert len(texto) <= 4500 and texto.startswith("(Contexto herdado")
    pequena = renderizar_para_prompt(Ficha(chave="k", projeto="kreux", objetivo="login"))
    assert "Objetivo: login" in pequena and "Pendências" not in pequena


def test_repositorio_grava_sem_risco_e_le_arquivo_antigo_ou_quebrado(tmp_path):
    repo = RepositorioDeFichas(tmp_path / "fichas")
    ficha = repo.ler("C:/proj/kreux", "kreux", "C:/proj/kreux")
    assert ficha.chave == "C:/proj/kreux" and ficha.geracao == 0
    ficha.objetivo, ficha.geracao = "login", 2
    repo.salvar(ficha)
    assert repo.ler("C:/proj/kreux").objetivo == "login" and repo.ler("C:/proj/kreux").geracao == 2
    assert repo.ler("C:/proj/outro").objetivo == ""  # cada linha tem a sua
    assert not list((tmp_path / "fichas").glob("*.tmp"))
    arquivo = next((tmp_path / "fichas").glob("*.json"))
    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    dados["campo_do_futuro"] = 1  # uma versão futura pode ter campos que esta não conhece
    arquivo.write_text(json.dumps(dados), encoding="utf-8")
    assert repo.ler("C:/proj/kreux").objetivo == "login"
    arquivo.write_text("{quebrado", encoding="utf-8")
    assert repo.ler("C:/proj/kreux").objetivo == ""  # arquivo ilegível: começa de novo, sem erro
    repo.apagar("C:/proj/kreux")
    assert not arquivo.exists()


def test_nome_do_arquivo_nao_muda_entre_execucoes():
    from assistente_local.ficha import _nome_de_arquivo

    assert _nome_de_arquivo("C:/proj/kreux") == _nome_de_arquivo("C:/proj/kreux")
    assert _nome_de_arquivo("C:/proj/kreux").startswith("kreux-")
    assert _nome_de_arquivo("C:/proj/kreux") != _nome_de_arquivo("C:/outro/kreux")


def test_pedidos_de_renovar_o_contexto():
    assert interpretar_renovacao("renova o contexto") == ""
    assert interpretar_renovacao("Pode renovar o contexto do Kreux") is None or interpretar_renovacao("renova o contexto do Kreux") == "kreux"
    assert interpretar_renovacao("limpa o contexto da Enbala") == "enbala"
    assert interpretar_renovacao("renova a conversa") == ""
    assert interpretar_renovacao("explica o contexto do projeto") is None
    assert interpretar_renovacao("") is None


class _ClienteFalso:
    def __init__(self, dados=None, erro=False):
        self.dados, self.erro = dados, erro

    async def get_context_usage(self):
        if self.erro:
            raise RuntimeError("sem conexão")
        return self.dados

    async def disconnect(self):
        pass


def test_ponte_mede_o_contexto_na_tarefa_dela_e_devolve_none_em_erro():
    from assistente_local import config

    async def cenario():
        ponte = PonteClaude(config.Claude(), None)
        assert await ponte.uso_de_contexto() is None  # nem iniciou
        await ponte.iniciar((None, "falso"))
        assert await ponte.uso_de_contexto() is None  # sem sessão aberta
        ponte._cliente = _ClienteFalso({"totalTokens": 84000, "maxTokens": 160000, "rawMaxTokens": 200000, "percentage": 52.5})
        assert await ponte.uso_de_contexto() == UsoContexto(84000, 160000, 52.5)
        ponte._cliente = _ClienteFalso({"totalTokens": 1000, "rawMaxTokens": 200000})  # sem porcentagem: calcula
        uso = await ponte.uso_de_contexto()
        assert uso.tokens == 1000 and round(uso.percentual, 2) == 0.5
        ponte._cliente = _ClienteFalso(erro=True)
        assert await ponte.uso_de_contexto() is None
        ponte.sessao = "abc"
        await ponte.esquecer_sessao()
        assert ponte.sessao is None and not ponte.conectado
        ponte.definir_nota("resumo")
        assert ponte._nota_proxima == "resumo"
        await ponte.fechar()

    asyncio.run(cenario())
