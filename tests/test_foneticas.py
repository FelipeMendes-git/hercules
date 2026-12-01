import pytest

from assistente_local.foneticas import chave_fonetica, similaridade_fonetica

LIMIAR = 0.72


@pytest.mark.parametrize(
    "falado, nome",
    [
        ("Creus", "Kreux"),
        ("Kreus", "Kreux"),
        ("Crews", "Kreux"),
        ("Cruz", "Kreux"),
        ("Enbala", "Enbala"),
        ("em bala", "Enbala"),
        ("embala", "Enbala"),
        ("Hercules", "Hércules"),
        ("Erkules", "Hércules"),
        ("segundo cerebro", "Segundo Cérebro"),
        ("segundo cérebro", "Segundo Cérebro"),
        ("Assistente Local", "assistenteLocal"),
    ],
)
def test_mesmo_nome_falado_de_outro_jeito(falado, nome):
    assert similaridade_fonetica(falado, nome) >= LIMIAR


@pytest.mark.parametrize(
    "falado, nome",
    [
        ("Kreux", "Enbala"),
        ("Kreux", "Hércules"),
        ("Enbala", "Hércules"),
        ("site", "Kreux"),
        ("educai", "Enbala"),
    ],
)
def test_nomes_diferentes_nao_se_confundem(falado, nome):
    assert similaridade_fonetica(falado, nome) < LIMIAR


def test_propriedades_basicas():
    assert similaridade_fonetica("kreux", "kreux") == 1.0
    assert similaridade_fonetica("", "kreux") == 0.0
    assert similaridade_fonetica("kreux", "") == 0.0
    assert similaridade_fonetica("creus", "kreux") == pytest.approx(similaridade_fonetica("kreux", "creus"))


def test_o_x_gera_leituras_diferentes():
    assert len(chave_fonetica("kreux")) == 3  # xícara, táxi, "s" no fim
    assert len(chave_fonetica("site")) == 1
    assert chave_fonetica("   ") == []


def test_cedilha_e_som_de_s():
    assert chave_fonetica("caça") == chave_fonetica("cassa")
