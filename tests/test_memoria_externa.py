"""A memória externa: o agente de cada linha chama a skill do usuário para registrar o contexto."""

import asyncio
from pathlib import Path

from ajudas_linhas import Roteiro, criar_controlador, esperar, preparar, projeto

from assistente_local import config
from assistente_local import eventos as ev
from assistente_local.memoria_externa import (
    INSTRUCAO_PADRAO,
    achar_skills,
    interpretar_resposta,
    libera_o_motivo,
    montar_instrucao,
    permitido_no_registro,
)
from assistente_local.ponte_claude import PonteClaude, UsoContexto


def _rodar(cenario):
    asyncio.run(cenario())


def _cfg(**mudancas):
    cfg = config.Config()
    cfg.memoria_externa.ligada = True
    cfg.memoria_externa.skill = "segundo-cerebro"
    for campo, valor in mudancas.items():
        setattr(cfg.memoria_externa, campo, valor)
    return cfg


# ---------------------------------------------------------------------- partes puras
def test_instrucao_padrao_leva_skill_projeto_pasta_e_motivo():
    m = config.MemoriaExterna(ligada=True, skill="segundo-cerebro")
    texto = montar_instrucao(m, "kreux", "C:/dev/kreux", "tamanho")
    assert 'skill "segundo-cerebro"' in texto and '"kreux" (C:/dev/kreux)' in texto
    assert "ficou grande" in texto and "{" not in texto
    assert INSTRUCAO_PADRAO.count("{") == 4


def test_instrucao_personalizada_e_chaves_soltas():
    m = config.MemoriaExterna(skill="s", instrucao="Guarda {projeto} com a skill {skill}.")
    assert montar_instrucao(m, "kreux", "C:/k", "manual") == "Guarda kreux com a skill s."
    m.instrucao = "Use {nao_existe} ou { solta"
    assert montar_instrucao(m, "kreux", "C:/k", "manual") == "Use {nao_existe} ou { solta"  # não quebra


def test_quando_registrar_respeita_as_escolhas_e_o_manual_sempre_vale():
    assert libera_o_motivo(["renovar", "fechar_app"], "tamanho") and libera_o_motivo(["renovar"], "inativa")
    assert not libera_o_motivo(["fechar_app"], "tamanho")
    assert libera_o_motivo(["fechar_app"], "fechar_app") and not libera_o_motivo(["renovar"], "fechar_app")
    assert libera_o_motivo(["linha_inativa"], "linha_inativa") and not libera_o_motivo([], "linha_inativa")
    assert libera_o_motivo([], "manual")


def test_interpretar_resposta_da_skill():
    ok = interpretar_resposta("registrado: Projetos/Kreux")
    assert ok.ok and ok.destino == "Projetos/Kreux" and not ok.nada
    assert interpretar_resposta('Registrado: "Decisões/2026-11-30 - login.md".\n').destino == "Decisões/2026-11-30 - login.md"
    assert interpretar_resposta("Pronto, fiz tudo.\n**registrado em** global").destino == "global"
    assert interpretar_resposta("nada a registrar").nada
    assert interpretar_resposta("Nada novo para registrar.").nada
    assert interpretar_resposta("").ok is False and interpretar_resposta("bla bla").ok is False


def _skill(base: Path, pasta: str, nome: str | None = None):
    destino = base / pasta
    destino.mkdir(parents=True)
    cabecalho = f"---\nname: {nome}\ndescription: x\n---\n" if nome else "sem frontmatter\n"
    (destino / "SKILL.md").write_text(cabecalho + "# corpo", encoding="utf-8")


def test_achar_skills_nas_pastas_de_sempre(tmp_path):
    casa = tmp_path / "casa"
    _skill(casa / ".claude" / "skills", "segundo-cerebro", "segundo-cerebro")
    _skill(casa / ".claude" / "skills", "pasta-diferente", "nome-no-frontmatter")
    _skill(casa / ".claude" / "skills", "sem-cabecalho")
    _skill(casa / ".claude" / "skills" / "synced" / "36e613f1-uuid", "outra", "synced-skill")
    _skill(casa / ".claude" / "plugins" / "x" / "skills", "do-plugin", "plugin:do-plugin")
    projeto_dir = tmp_path / "proj"
    _skill(projeto_dir / ".claude" / "skills", "so-deste-projeto", "so-deste-projeto")
    achadas = achar_skills([str(projeto_dir), str(tmp_path / "nao-existe")], home=casa)
    assert {"segundo-cerebro", "nome-no-frontmatter", "sem-cabecalho", "synced-skill", "plugin:do-plugin"} <= set(achadas)
    assert "so-deste-projeto" in achadas and all(p.name == "SKILL.md" for p in achadas.values())
    assert achar_skills(home=tmp_path / "vazio") == {}  # sem pastas, sem erro


def test_so_arquivos_dentro_das_pastas_e_a_propria_skill_passam_sem_perguntar(tmp_path):
    projeto_dir, cofre, fora = tmp_path / "proj", tmp_path / "cofre", tmp_path / "fora"
    for pasta in (projeto_dir, cofre, fora):
        pasta.mkdir()
    raizes = [str(projeto_dir), str(cofre)]
    ok = lambda ferramenta, entrada, skill="segundo-cerebro": permitido_no_registro(ferramenta, entrada, raizes, skill)  # noqa: E731
    assert ok("Write", {"file_path": str(cofre / "Decisões" / "nota.md")})
    assert ok("Edit", {"file_path": str(projeto_dir / "docs" / "a.md")})
    assert ok("Read", {"file_path": str(cofre / "Índice.md")}) and ok("Glob", {"pattern": "*.md"})
    assert ok("Glob", {"pattern": "*.md", "path": str(cofre)})
    assert not ok("Write", {"file_path": str(fora / "x.md")})
    assert not ok("Write", {"file_path": str(cofre / ".." / "fora" / "x.md")})  # sem fugir com ..
    assert not ok("Glob", {"pattern": "*", "path": str(fora)})
    assert not ok("Write", {"content": "sem caminho"})
    assert not ok("Bash", {"command": "git push"}) and not ok("WebFetch", {"url": "https://x"})
    assert ok("Skill", {"skill": "segundo-cerebro"}) and ok("Skill", {"command": "plugin:segundo-cerebro"})
    assert not ok("Skill", {"skill": "outra-skill"}) and not ok("Skill", {"skill": "x"}, skill="")
    assert not permitido_no_registro("Write", {"file_path": str(cofre / "a.md")}, [], "s")  # sem pastas, nada passa


def test_a_ponte_real_decide_as_permissoes_do_registro_e_libera_o_cofre(tmp_path):
    from claude_agent_sdk import PermissionResultAllow

    cofre = tmp_path / "cofre"
    cofre.mkdir()
    perguntou = []

    async def pedir(ferramenta, entrada, contexto, chave):
        perguntou.append(ferramenta)
        return False, False

    ponte = PonteClaude(config.Claude(), pedir)
    ponte.cwd = str(tmp_path / "proj")
    ponte.pastas_extras = [str(cofre)]
    assert ponte._opcoes(str(tmp_path / "proj"), None).add_dirs == [str(cofre)]  # a sessão enxerga o cofre

    async def cenario():
        assert ponte.rotulo_interno == ""
        ponte._interno = {"pastas": [str(cofre)], "skill": "segundo-cerebro", "rotulo": "memória externa"}
        assert ponte.rotulo_interno == "memória externa"
        livre = await ponte._permissao("Write", {"file_path": str(cofre / "a.md")}, None)
        assert isinstance(livre, PermissionResultAllow) and not perguntou
        negado = await ponte._permissao("Bash", {"command": "git add ."}, None)  # terminal: pergunta de verdade
        assert perguntou == ["Bash"] and not isinstance(negado, PermissionResultAllow)
        ponte._interno = None  # fora do registro, escrever no cofre volta a perguntar
        await ponte._permissao("Write", {"file_path": str(cofre / "b.md")}, None)
        assert perguntou == ["Bash", "Write"]

    asyncio.run(cenario())


# ---------------------------------------------------------------------- dentro do controlador
async def _linha(controlador, nome="site"):
    await preparar(controlador)
    await controlador._preparar_projeto(projeto(controlador, nome), anunciar=False)
    return controlador._foco


async def _trabalhar(controlador, fabrica, linha, uso=None, texto="arruma o login", editar=True):
    ponte = fabrica.pontes[linha.nome]
    ponte.uso = uso or UsoContexto(20000, 200000, 10.0)
    if editar:
        ponte.roteiros.append(Roteiro(acao="Edit"))
    controlador._mandar_para_o_claude(texto, linha=linha)
    await esperar(lambda: not linha.pensando and ponte.recebidos)


def test_desligada_nao_faz_nada(tmp_path, monkeypatch):
    cfg = config.Config()  # memória externa desligada (o padrão)
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, cfg)

    async def cenario():
        site = await _linha(controlador)
        await _trabalhar(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0))
        await esperar(lambda: fabrica.pontes["site"].esquecidas == 1)  # renovou
        assert fabrica.pontes["site"].registros == []
        await controlador._registrar_ao_fechar()
        assert fabrica.pontes["site"].registros == []

    _rodar(cenario)


def test_ao_renovar_registra_antes_do_resumo_e_depois_so_se_houve_trabalho_novo(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg(pasta_extra=str(tmp_path / "cofre")))

    async def cenario():
        site = await _linha(controlador)
        await _trabalhar(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0))
        await esperar(lambda: fabrica.pontes["site"].esquecidas == 1)
        ponte = fabrica.pontes["site"]
        assert len(ponte.registros) == 1
        registro = ponte.registros[0]
        assert 'skill "segundo-cerebro"' in registro["texto"] and "site" in registro["texto"]
        assert registro["skill"] == "segundo-cerebro" and registro["rotulo"] == "memória externa"
        assert registro["pastas"] == [str(tmp_path / "cofre")]
        assert ponte.internos.index(registro["texto"]) < len(ponte.internos) - 1  # o resumo da ficha veio depois
        avisos = [e.mensagem for e in eventos if isinstance(e, ev.Aviso)]
        assert any("registrado em Projetos/Kreux" in a for a in avisos)
        ficha = controlador._ficha_da(site)
        assert not ficha.alterada and ficha.registrada_ate
        # renova de novo sem trabalho novo que mexa em arquivos: não gasta outro registro
        await _trabalhar(controlador, fabrica, site, UsoContexto(130000, 200000, 65.0), "só pergunta", editar=False)
        await esperar(lambda: ponte.esquecidas == 2)
        assert len(ponte.registros) == 1

    _rodar(cenario)


def test_falha_ou_demora_do_registro_nao_impede_a_renovacao(tmp_path, monkeypatch):
    controlador, eventos, fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg(espera_max_s=0.3))

    async def cenario():
        site = await _linha(controlador)
        ponte = fabrica.pontes["site"]
        ponte.registro_falha = True
        await _trabalhar(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0))
        await esperar(lambda: ponte.esquecidas == 1)  # renovou mesmo com a skill falhando
        assert any(isinstance(e, ev.Aviso) and e.nivel == "erro" and "memória externa" in e.mensagem for e in eventos)
        ponte.registro_falha, ponte.registro_demora = False, 5.0  # agora demora mais que o prazo
        await _trabalhar(controlador, fabrica, site, UsoContexto(130000, 200000, 65.0), "mais uma")
        await esperar(lambda: ponte.esquecidas == 2, limite=3.0)
        assert any("demorou" in e.mensagem for e in eventos if isinstance(e, ev.Aviso))

    _rodar(cenario)


def test_so_registra_nos_momentos_escolhidos(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg(quando=["fechar_app"]))

    async def cenario():
        site = await _linha(controlador)
        await _trabalhar(controlador, fabrica, site, UsoContexto(120000, 200000, 60.0))
        await esperar(lambda: fabrica.pontes["site"].esquecidas == 1)
        assert fabrica.pontes["site"].registros == []  # renovou, mas "renovar" não estava marcado

    _rodar(cenario)


def test_linha_em_repouso_nao_e_reaberta_para_registrar_mas_o_manual_reabre(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg())
    monkeypatch.setattr("assistente_local.plataforma.memoria_livre_gib", lambda: 10.0)

    async def cenario():
        site = await _linha(controlador)
        await _trabalhar(controlador, fabrica, site)
        ponte = fabrica.pontes["site"]
        await site.ponte.descansar()
        await controlador._memoria_externa(site, "tamanho")
        assert ponte.registros == [] and not ponte.conectado  # não reabriu só para registrar
        controlador.registrar_linha(site.chave)  # o pedido manual vale
        await esperar(lambda: len(ponte.registros) == 1)
        assert "o usuário pediu para registrar agora" in ponte.registros[0]["texto"]

    _rodar(cenario)


def test_ao_fechar_registra_so_quem_tem_trabalho_novo_e_respeita_o_teto(tmp_path, monkeypatch):
    controlador, _e, fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg(espera_max_s=0.4))

    async def cenario():
        await preparar(controlador)
        linhas = {}
        for nome in ("site", "educai", "kreux"):
            await controlador._preparar_projeto(projeto(controlador, nome), anunciar=False)
            linhas[nome] = controlador._foco
        await _trabalhar(controlador, fabrica, linhas["site"])
        await _trabalhar(controlador, fabrica, linhas["educai"])
        await _trabalhar(controlador, fabrica, linhas["kreux"], editar=False)  # só leu: nada a registrar
        fabrica.pontes["educai"].registro_demora = 5.0  # esta trava: o teto de tempo corta
        await controlador._registrar_ao_fechar()
        assert len(fabrica.pontes["site"].registros) == 1
        assert fabrica.pontes["kreux"].registros == []
        assert len(fabrica.pontes["educai"].registros) == 1  # tentou, e o teto liberou o fechamento

    _rodar(cenario)


def test_encerrar_espera_mais_quando_vai_registrar(tmp_path, monkeypatch):
    controlador, *_ = criar_controlador(tmp_path, monkeypatch, _cfg(espera_max_s=100))
    esperou = []

    class _Thread:
        def join(self, timeout=None):
            esperou.append(timeout)

    controlador._thread = _Thread()
    controlador.encerrar()
    controlador.cfg.memoria_externa.ligada = False
    controlador.encerrar()
    controlador.encerrar(5.0)
    assert esperou == [120.0, 12.0, 5.0]


def test_pedido_de_permissao_do_registro_aparece_marcado_como_memoria_externa(tmp_path, monkeypatch):
    controlador, eventos, _fabrica, _f = criar_controlador(tmp_path, monkeypatch, _cfg())

    async def cenario():
        site = await _linha(controlador)
        tarefa = asyncio.create_task(
            controlador._pedir_permissao("Bash", {"command": "git add ."}, None, "Bash:git", linha=site, origem="memória externa")
        )
        await esperar(lambda: controlador._aprovacoes)
        pedido = next(e for e in eventos if isinstance(e, ev.PedidoAprovacao))
        assert pedido.detalhe.startswith("[memória externa]")
        assert "Para a memória externa:" in controlador._aprovacoes[0].falada
        controlador._resolver_aprovacao(controlador._aprovacoes[0].id, False, False, "teste")
        assert await tarefa == (False, False)

    _rodar(cenario)


def test_configuracao_da_pasta_do_cofre_vai_para_as_sessoes(tmp_path, monkeypatch):
    controlador, *_ = criar_controlador(tmp_path, monkeypatch, _cfg(pasta_extra="C:/cofre"))
    assert controlador._pastas_extras() == ["C:/cofre"]
    controlador.cfg.memoria_externa.ligada = False
    assert controlador._pastas_extras() == []  # desligada: ninguém ganha acesso extra
    assert controlador._pastas_extras(_cfg(pasta_extra=" C:/outro ").memoria_externa) == ["C:/outro"]
