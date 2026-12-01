import pytest

from assistente_local.leitura import PedidoDeLeitura, interpretar_leitura


@pytest.mark.parametrize(
    "frase, projeto",
    [
        ("O que o Kreux respondeu?", "kreux"),
        ("e o que a Enbala respondeu", "enbala"),
        ("o que o hércules disse", "hercules"),
        ("lê a resposta do Kreux", "kreux"),
        ("repete a última resposta da Enbala", "enbala"),
        ("tem resposta do Kreux?", "kreux"),
        ("tem alguma novidade do site", "site"),
    ],
)
def test_pedidos_de_resposta_de_um_projeto(frase, projeto):
    pedido = interpretar_leitura(frase)
    assert pedido == PedidoDeLeitura(projeto=projeto)


@pytest.mark.parametrize("frase", ["O Kreux terminou?", "o kreux já respondeu", "como está o Kreux"])
def test_perguntas_de_status_so_valem_se_ha_algo_guardado(frase):
    pedido = interpretar_leitura(frase)
    assert pedido is not None and pedido.so_se_tiver and pedido.projeto == "kreux"


@pytest.mark.parametrize("frase", ["o que chegou?", "O que eu perdi", "tem alguma resposta", "me atualiza"])
def test_todas_as_respostas_novas(frase):
    assert interpretar_leitura(frase) == PedidoDeLeitura(todas=True)


def test_sim_e_nao_so_valem_depois_do_resumo():
    assert interpretar_leitura("sim") is None  # sem respostas guardadas: é só um "sim"
    assert interpretar_leitura("sim", ha_retidas=True) == PedidoDeLeitura(ouvir_retidas=True)
    assert interpretar_leitura("pode ler", ha_retidas=True) == PedidoDeLeitura(ouvir_retidas=True)
    assert interpretar_leitura("agora não", ha_retidas=True) == PedidoDeLeitura(adiar_retidas=True)
    assert interpretar_leitura("depois", ha_retidas=True) == PedidoDeLeitura(adiar_retidas=True)
    assert interpretar_leitura("depois") is None


@pytest.mark.parametrize(
    "frase",
    [
        "arruma o login do Kreux",
        "explica o que o Kreux faz",
        "o que é o Kreux",
        "me diz o que respondeu o servidor depois de eu mandar a requisição de teste",
        "",
    ],
)
def test_outras_frases_vao_para_o_claude(frase):
    assert interpretar_leitura(frase) is None
