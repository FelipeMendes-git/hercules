"""O árbitro de fala: lógica pura (relógio injetado, sem áudio nem asyncio)."""

from assistente_local import config
from assistente_local.arbitro import JANELA_DE_FUSAO_S, NARRACAO_VALE_S, ArbitroDeFala, ItemDeFala, Tipo


class Relogio:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def passar(self, segundos):
        self.t += segundos


def _arbitro(**cfg):
    relogio = Relogio()
    linhas = config.Linhas()
    for campo, valor in cfg.items():
        setattr(linhas, campo, valor)
    return ArbitroDeFala(linhas, relogio), relogio


def _item(arbitro, relogio, linha, texto, tipo=Tipo.RESPOSTA, ordem=0, **campos):
    item = ItemDeFala(arbitro.novo_id(), linha, linha.upper() if linha else "", texto, tipo, relogio(), ordem, **campos)
    arbitro.enfileirar(item)
    return item


def _falar_tudo(arbitro, relogio, foco, ultima=""):
    """Tudo o que sairia, na ordem (deixando a janela de fusão passar)."""
    falas = []
    relogio.passar(JANELA_DE_FUSAO_S + 0.1)
    while (fala := arbitro.proximo(foco, ultima)) is not None:
        falas.append(fala.texto)
        ultima = fala.item.linha or ultima
    return falas


def test_prioridade_por_tipo():
    arbitro, relogio = _arbitro(resumir_a_partir_de=0)
    _item(arbitro, relogio, "a", "narrando", Tipo.NARRACAO)
    _item(arbitro, relogio, "b", "resposta de fundo", ordem=1)
    _item(arbitro, relogio, "a", "aviso", Tipo.AVISO_FUNDO)
    _item(arbitro, relogio, "a", "resposta do foco", ordem=2)
    _item(arbitro, relogio, "", "do app", Tipo.SISTEMA, prefixar=False)
    _item(arbitro, relogio, "", "posso?", Tipo.APROVACAO, prefixar=False)
    falas = _falar_tudo(arbitro, relogio, "a")
    assert falas[:3] == ["posso?", "do app", "resposta do foco"]
    assert falas[3] == "No B: resposta de fundo" and falas[4] == "aviso"


def test_mesma_linha_nao_inverte_mesmo_se_a_ordem_de_chegada_for_outra():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "b", "segunda", ordem=2)
    _item(arbitro, relogio, "b", "primeira", ordem=1)
    assert _falar_tudo(arbitro, relogio, "a") == ["No B: primeira", "No B: segunda"]


def test_janela_de_fusao_ordena_pelo_pedido_e_nao_pelo_termino():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "b", "terminou primeiro", ordem=2)
    assert arbitro.proximo("a") is None  # espera um pouquinho: pode chegar uma resposta de um pedido anterior
    relogio.passar(0.2)
    _item(arbitro, relogio, "c", "pedido mais antigo, terminou depois", ordem=1)
    relogio.passar(JANELA_DE_FUSAO_S)
    primeiro = arbitro.proximo("a")
    assert primeiro.item.ordem_turno == 1


def test_sistema_e_aprovacao_nao_esperam_a_fusao():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "", "agora", Tipo.SISTEMA, prefixar=False)
    assert arbitro.proximo("a").texto == "agora"


def test_prefixo_so_quando_nao_e_foco_ou_veio_depois_de_outra_linha():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "a", "do foco", ordem=1)
    relogio.passar(1)
    assert arbitro.proximo("a", "a").texto == "do foco"  # foco depois de foco: sem prefixo
    _item(arbitro, relogio, "a", "outra do foco", ordem=2)
    relogio.passar(1)
    assert arbitro.proximo("a", "b").texto == "No A: outra do foco"  # depois de outra linha: diz de quem é
    arbitro2, relogio2 = _arbitro(falar_nome_do_projeto=False)
    _item(arbitro2, relogio2, "b", "sem nome", ordem=1)
    relogio2.passar(1)
    assert arbitro2.proximo("a").texto == "sem nome"


def test_trocar_o_foco_muda_quem_e_de_fundo():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "a", "a", ordem=2)
    _item(arbitro, relogio, "b", "b", ordem=1)
    relogio.passar(1)
    assert arbitro.proximo("a").item.linha == "a"  # a linha em foco primeiro, mesmo sendo do pedido mais novo
    assert arbitro.proximo("b").item.linha == "b"


def test_narracao_expira_e_some_se_a_resposta_ja_chegou():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "a", "estou lendo os arquivos", Tipo.NARRACAO)
    relogio.passar(NARRACAO_VALE_S + 1)
    assert arbitro.proximo("a") is None  # velha demais
    _item(arbitro, relogio, "a", "ainda lendo", Tipo.NARRACAO)
    _item(arbitro, relogio, "a", "resposta", ordem=1)
    relogio.passar(1)
    assert arbitro.proximo("a").texto == "resposta"
    assert arbitro.proximo("a") is None  # a narração da mesma linha foi descartada
    _item(arbitro, relogio, "b", "narração de outra linha", Tipo.NARRACAO)
    assert arbitro.proximo("a") is None  # só a linha em foco narra


def test_resumo_por_acumulo_retem_as_respostas():
    arbitro, relogio = _arbitro(resumir_a_partir_de=3)
    for i, nome in enumerate(("kreux", "enbala", "hercules"), start=1):
        _item(arbitro, relogio, nome, f"resposta {nome}", ordem=i)
    relogio.passar(1)
    fala = arbitro.proximo("site")
    assert fala.texto == "Terminaram o KREUX, o ENBALA e o HERCULES. Quer ouvir?"
    assert len(arbitro.retidos) == 3 and arbitro.pendentes() == []
    assert arbitro.liberar_retidos() == 3
    relogio.passar(1)
    assert arbitro.proximo("site").texto.endswith("resposta kreux")


def test_resumo_nao_conta_a_linha_em_foco_nem_liga_com_zero():
    arbitro, relogio = _arbitro(resumir_a_partir_de=2)
    _item(arbitro, relogio, "a", "do foco", ordem=1)
    _item(arbitro, relogio, "b", "de fundo", ordem=2)
    relogio.passar(1)
    assert arbitro.proximo("a").texto == "do foco" and not arbitro.retidos
    arbitro, relogio = _arbitro(resumir_a_partir_de=0)
    for i in range(5):
        _item(arbitro, relogio, f"l{i}", "x", ordem=i)
    relogio.passar(1)
    assert not arbitro.proximo("a").item.interno


def test_pausado_nao_devolve_nada_e_retomar_volta():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "", "oi", Tipo.SISTEMA, prefixar=False)
    arbitro.pausar()
    assert arbitro.proximo("a") is None
    arbitro.retomar()
    assert arbitro.proximo("a").texto == "oi"


def test_limpar_tudo_ou_so_uma_linha_e_muda_a_geracao():
    arbitro, relogio = _arbitro()
    _item(arbitro, relogio, "a", "a", ordem=1)
    _item(arbitro, relogio, "b", "b", ordem=2)
    antes = arbitro.geracao
    arbitro.limpar("a")
    assert [i.linha for i in arbitro.pendentes()] == ["b"] and arbitro.geracao == antes + 1
    arbitro.limpar()
    assert arbitro.pendentes() == []


def test_resposta_cortada_pode_voltar_mas_aviso_e_narracao_nao():
    arbitro, relogio = _arbitro()
    resposta = _item(arbitro, relogio, "a", "r", ordem=1)
    narracao = _item(arbitro, relogio, "a", "n", Tipo.NARRACAO)
    arbitro.limpar()
    arbitro.reenfileirar(resposta)
    arbitro.reenfileirar(narracao)
    assert [i.texto for i in arbitro.pendentes()] == ["r"]
