# Fase 1 — Linhas paralelas (a base)

Pré-requisito: ler `00-visao-geral.md`. É a maior e mais arriscada fase: separa do `Controlador` tudo o que é
"estado de um projeto" e permite vários `PonteClaude` ao mesmo tempo.

## Entrega observável

- Dá para mandar um pedido ao projeto X e, **sem esperar**, mandar outro ao projeto Y; os dois trabalham ao
  mesmo tempo, cada um com sua fila.
- Clicar num projeto na barra lateral **muda o foco** sem interromper nada.
- A barra lateral mostra o estado ao vivo de cada linha (ociosa, pensando, esperando aprovação, descansando,
  resposta nova, tamanho da fila).
- Linha em segundo plano que termina: fala o resultado precedido do nome do projeto (versão simples; a fase 3
  refina) e marca "resposta nova".
- `linhas.max_paralelas` (padrão 3) e `linhas.memoria_minima_gib` na nova aba **Linhas**. Com 1, comporta-se
  como hoje.
- Pelo agente: `trocar_projeto` passa a mudar o foco na hora e a nova ferramenta `enviar_para_projeto`
  delega um pedido a outra linha sem trocar o foco.
- Voz: **nesta fase o roteamento ainda é manual** (clique, ferramenta do agente, ou o prefixo simples abaixo).

## 1. Auditoria antes de editar (obrigatória)

Rode e classifique cada ocorrência em `controlador.py` como **(F)** foco/linha-dona, **(Q)** qualquer linha ou
**(G)** global (fica no `Controlador`). Escreva a tabela no fim deste arquivo ("Decisões tomadas").

```powershell
rg -n "_pensando|_texto_turno|_inicio_turno|_turno_agiu|_refazer_com|_pendentes|_apos_turno|_tarefa_turno|_aprovacao|_projeto\b|_ponte\b|_ultima_resposta|_ultimos_arquivos|_ultima_fala|_ultima_narracao" src
```

Guia de classificação (não é exaustivo):

| Uso | Classe | Por quê |
| --- | --- | --- |
| `_calcular_estado` → `_pensando` | **Q** | a bolinha pensa se *alguma* linha pensa (prioridade: foco primeiro) |
| `_completa_pedido`, `_pode_juntar`, `_mandar_para_o_claude`, `_turno`, `_narrar` | **F → linha dona do pedido** | juntar/completar só vale dentro da mesma linha |
| `livre = ... and not self._pensando` (em `_ouvir_fala`) | **F** | "dá para falar sem o nome" olha a linha em foco |
| `_entrar_em_espera`, `_desligar`, `_aplicar_config`, `_mudar_claude` | **Q** | só entra em espera/aplica quando nenhuma linha está ocupada; atinge todas |
| `_aprovacao` | **G agora** | uma aprovação por vez (trava, ver §5); vira fila na Fase 4 |
| `_rascunho*`, `_falando`, `_trava_fala`, `_mic_ligado`, `_em_espera` | **G** | uma boca, um microfone |
| `_ultima_fala`, `_ultima_resposta`, `_ultimos_arquivos` | **F** (por linha) + `_ultima_fala` global p/ "repetir" | |

## 2. `linha.py` (novo)

```python
@dataclass
class Linha:
    chave: str
    projeto: cfgmod.Projeto
    ponte: PonteClaude                       # uma por linha
    # estado do turno (era do Controlador)
    pensando: bool = False
    texto_turno: str = ""
    inicio_turno: float = 0.0
    turno_agiu: bool = False
    refazer_com: str = ""
    apos_turno: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    tarefa_turno: asyncio.Task | None = None
    pendentes: list[tuple[str, str]] = field(default_factory=list)   # (id, pedido)
    # leitura
    ultima_resposta: str = ""
    ultima_fala: str = ""
    ultimos_arquivos: list[str] = field(default_factory=list)
    resposta_nova: bool = False
    # bookkeeping
    ultimo_uso: float = 0.0
    aguardando_vaga: str = ""                # pedido que espera uma vaga de processo
    custo_usd: float = 0.0
    @property
    def ocupada(self) -> bool: ...          # pensando or aprovação sua pendente or pendentes
    def estado_publico(self) -> str: ...    # texto para LinhaMudou.estado

class GerenciadorDeLinhas:
    def __init__(self, fabrica_ponte, cfg_linhas, emitir): ...
    def obter(self, projeto) -> Linha | None             # por chave, sem criar
    def obter_ou_criar(self, projeto) -> Linha
    def todas(self) -> list[Linha]
    def conectadas(self) -> list[Linha]                  # com processo aberto (ponte.conectado)
    def vitima_para_vaga(self, exceto: Linha) -> Linha | None   # LRU entre as não-ocupadas e conectadas
    async def fechar(self, linha) -> None                # descansa e remove (projeto arquivado/removido)
```

Regras: **mesma pasta = mesma linha** (compara por `chave`). `vitima_para_vaga` nunca escolhe linha com
`pensando`, aprovação pendente, `pendentes` ou `aguardando_vaga`.

## 3. Mudanças no `Controlador`

1. `__init__`: troca `self._ponte = PonteClaude(...)` por `self._linhas = GerenciadorDeLinhas(fabrica_ponte,
   cfg.linhas, self._emitir)`, parâmetro novo `fabrica_ponte` (padrão cria `PonteClaude(cfg.claude,
   self._pedir_permissao_da(linha), _FerramentasDoApp(self, linha))`). Mantenha **propriedades de
   compatibilidade** `_ponte`, `_pensando`, `_projeto`, `_pendentes`, `_texto_turno`… que apontam para a
   **linha em foco** (`self._foco`), para os testes existentes e para trechos de classe (G) continuarem
   funcionando. Marque-as com um comentário `# compat: linha em foco`.
2. `_preparar_projeto(projeto, ...)`: passa a **focar uma linha** (criando se preciso) em vez de redirecionar a
   única ponte: `linha = obter_ou_criar(projeto)`; se o projeto mudou o foco → emite `ProjetoAtual` +
   `ConversaCarregada(linha=...)` (carrega a conversa daquela linha do `Historico`); **não** interrompe as
   outras linhas. `nova=True`/`sessao_forcada` valem só para a linha-alvo.
3. `_trocar_projeto(projeto, anunciar, continuar_com, parar)`: o parâmetro `parar` deixa de interromper tudo;
   interrompe **no máximo a linha-alvo** se `parar=True` e ela estiver ocupada com a *mesma* conversa que será
   substituída (caso `_continuar_conversa`). Trocar de foco **nunca** para outra linha. `continuar_com` vai
   para a linha-alvo via `_mandar_para_o_claude(..., linha=alvo)`.
4. `_mandar_para_o_claude(comando, comecou, juntar, linha=None)` / `_iniciar_turno(linha, texto)` /
   `_turno(linha, texto)` / `_pode_juntar(linha, comecou)` / `_interromper_para_juntar(linha)` /
   `_limpar_fila(linha)` / `_tirar_da_fila(id)`: todos recebem a `Linha`. O corpo é o mesmo de hoje, trocando
   `self._x` por `linha.x`. `FimResposta`, `InicioResposta`, `TextoClaude`, `AcaoClaude`, `Fila` saem com
   `linha=linha.chave`.
5. **Garantir vaga** antes de abrir o processo de uma linha (`_garantir_vaga(linha) -> bool`): se
   `len(conectadas) >= cfg.linhas.max_paralelas` **ou** RAM livre < `memoria_minima_gib`
   (`plataforma.memoria_livre_gib()`, novo; Windows via `GlobalMemoryStatusEx` com `ctypes`, Linux via
   `/proc/meminfo`) → descansa a `vitima_para_vaga`; sem vítima → `linha.aguardando_vaga = pedido`, estado
   `aguardando_vaga`, aviso "Todas as N linhas estão ocupadas; começo o X assim que uma terminar" e retorna
   `False`. Ao fim de qualquer turno (`_turno`, depois de `_apos_turno`) chame `_atender_vagas()` que tenta
   iniciar as `aguardando_vaga` por ordem de chegada.
6. `_seguir_com`, `_abrir_janela`, `_atualizar_estado`, `_calcular_estado`: ver auditoria. A bolinha pensa se
   *qualquer* linha pensa, mas `PENSANDO` perde para `APROVACAO`/`FALANDO`/`GRAVANDO`, como hoje.
7. `_parar_tudo(avisar=False, linha=None)`: `linha=None` → todas as linhas (palavra de parar `jabuticabal`,
   `_dormir_agora`, fechar). `interromper()` público (botão da janela) → só a linha em foco; adicionar
   `interromper_linha(chave)` público para o menu da barra lateral.
8. `_nova_conversa`, `_continuar_conversa`, `_desfazer`: operam só na linha em foco / na linha do projeto
   pedido. `_esperar_turno(linha, limite)`.
9. `_entrar_em_espera`: só entra se **nenhuma** linha estiver pensando/aprovando; descansa **todas**. `_acordar`
   / `_carregar_ao_acordar`: preaquece apenas a linha em foco.
10. `_manutencao`: além do que faz, a cada 10 s descansa linhas conectadas, ociosas há mais que
    `linhas.descansar_inativa_min` (nunca a em foco se ela estiver conversando agora; use `ultimo_uso`).
11. `_mudar_claude`, `_aplicar_config`, `_confirmar_login`, `_desligar`: iteram **todas** as linhas
    (`cfg` compartilhada: `ponte.cfg = novo.claude` em cada uma; linhas ocupadas só reabrem na próxima
    pergunta). `_desligar`: interrompe todas, fecha com `asyncio.gather(..., return_exceptions=True)` e um
    timeout global de 10 s.
12. `retirar_projeto(caminho, apagar_conversas)`: fecha a linha (`LinhaFechada`), e se era o foco, foca a
    linha geral. `historico.apagar_projeto` e `estado.esquecer_sessao` como hoje.
13. `projetos()` e `projeto_atual` continuam; `projeto_atual` = projeto do foco.
14. Fala de linha em segundo plano (provisório, a Fase 3 substitui): no fim de `_turno`, se `linha is not
    foco` e a fala não é vazia: `resposta_nova = True`, som `pronto`, e `await self._falar(f"No {nome}: {fala}")`
    se `cfg.linhas.fundo_ao_terminar == "falar"`; com `"avisar"` só `_falar(f"{nome} respondeu.")`; com
    `"silencio"` só o som. A trava de fala (`_trava_fala`, FIFO) já serializa as falas.
15. Prefixo de roteamento manual: em `_comando`/`_enviar_rascunho`, se o texto começar com "no projeto X",
    "no X," ou "para o X," (reutilize `achar_projeto` com `minimo=0.72` sobre a 1ª a 3ª palavras depois do
    marcador), o pedido vai para essa linha **sem trocar o foco** e sem o prefixo. É um atalho provisório: a
    Fase 2 troca isto pelo roteador. Isole numa função `_prefixo_de_projeto(texto) -> (Projeto | None, str)`
    para a Fase 2 poder apagar.
16. `_FerramentasDoApp(controlador, linha)`: recebe a linha dona (cada ponte tem o seu servidor MCP "app").
    - `trocar_projeto(projeto, continuar_com)`: **sem** `_depois_do_turno`; chama `_trocar_projeto(alvo, ...)`
      na hora e devolve "Foco no projeto X. Avise o usuário em poucas palavras.".
    - `enviar_para_projeto(projeto, pedido)` **(ferramenta nova)**: manda `pedido` à linha do projeto sem
      mudar o foco; devolve "Enviei ao projeto X; ele responde sozinho.".
    - `nova_conversa`, `desfazer`, `ajustar_claude`: continuam "depois do turno", da **linha dona**
      (`linha.apos_turno`).
    - `listar_projetos` mostra o estado de cada linha ("(em foco)", "(trabalhando)").
    Registre a ferramenta nova em `criar_ferramentas_do_app` (`ponte_claude.py`), em `AcoesDoApp` (Protocol) e
    nas instruções de voz (`instrucoes_de_voz`) em uma linha ("`enviar_para_projeto`: peça trabalho a outro
    projeto sem interromper o usuário; `trocar_projeto` só muda para onde ele está falando").
17. `PonteClaude`: `iniciar(cli_resolvido: tuple[str, str] | None = None)` — reaproveita o `resolver_cli` da
    primeira ponte para as demais (resolver o CLI é lento). Nenhuma outra mudança estrutural: o worker único
    por ponte já isola cada linha.
18. Permissões: `_pedir_permissao(ferramenta, entrada, contexto, chave)` ganha o parâmetro `linha`. Envolva
    **toda a função** num `async with self._trava_aprovacao:` (um `asyncio.Lock`) — uma aprovação por vez;
    as outras linhas esperam. `PedidoAprovacao` leva `linha`. (Fila de verdade: Fase 4.)

## 4. Histórico por linha (`historico.py`)

- `_atual`/`_cabecalho` → `self._abertas: dict[str, _Conversa]` (`_Conversa` guarda `arquivo`, `cabecalho`).
- `abrir(projeto, caminho_projeto, sessao)` → `abrir(chave_linha, projeto, caminho_projeto, sessao)`; mantenha
  a assinatura antiga como atalho que usa a chave do caminho (testes de `test_historico.py` continuam).
- `registrar(entrada, linha="")`, `registrar_evento(evento)` roteia por `getattr(evento, "linha", "")` (vazio →
  `self._foco_chave`), `associar_sessao(sessao, linha="")`, `definir_foco(chave)`.
- Não muda o formato do arquivo nem `listar/ler/exportar/apagar_projeto`.

## 5. Interface

- `interface/barra_lateral.py`: cada projeto ganha um indicador à direita (círculo): cinza = sem linha / descansando,
  verde-claro fixo = ociosa, **animado** = pensando, âmbar = esperando aprovação, azul = resposta nova não lida,
  número = tamanho da fila. A linha em foco tem destaque. Menu de contexto por projeto: "Focar", "Parar esta
  linha", "Descansar (liberar memória)", "Nova conversa". Tooltip: estado, fila, custo.
  Clique no projeto → `controlador.trocar_projeto(caminho)` (agora só foca). Atualiza por `LinhaMudou`.
- `interface/janela.py`: guardar `self._linha_foco` ao receber `ProjetoAtual`; nos handlers de `FalaUsuario`,
  `InicioResposta`, `TextoClaude`, `AcaoClaude`, `FimResposta`, `Fila`, `PedidoAprovacao`,
  `AprovacaoResolvida`, `ConversaNova`: `if evento.linha and evento.linha != self._linha_foco: return`
  (o histórico já gravou). `ConversaCarregada` redesenha a conversa daquela linha (só se for a do foco).
  Marcar "resposta nova" limpa ao focar a linha. A **bolinha** (`janela_compacta`) continua mostrando o balão
  da fala; para linhas em segundo plano o balão leva o prefixo do projeto.
- `interface/configuracoes.py`: aba **"Linhas"** com `max_paralelas` (1–6), `memoria_minima_gib`,
  `descansar_inativa_min`, `fundo_ao_terminar` (combo: "Falar na hora" / "Só avisar" / "Silêncio"),
  `falar_nome_do_projeto`. (Campos das demais fases entram nas próprias fases.)
- Pedido de aprovação de linha em segundo plano: o card aparece na conversa da linha; **enquanto não for do
  foco, mostre um aviso discreto** no topo da janela ("O X está esperando sua resposta") com botão
  "Ver" que foca a linha. Pode ser um `Aviso` + chip na barra lateral nesta fase.

## 6. Testes (`tests/test_linhas.py`, novos; mantenha os de `test_controlador.py`)

Com a `PonteFalsa` do doc geral:

- `test_dois_projetos_trabalham_ao_mesmo_tempo`: pedido ao A (roteiro lento) e ao B logo depois; B termina antes
  de A; nada vai para `_pendentes` do outro.
- `test_fila_e_por_linha`: dois pedidos ao A com A pensando → 1 em `A.pendentes`; pedido ao B inicia direto.
- `test_trocar_foco_nao_interrompe`: A pensando, foco muda para B; A continua e termina.
- `test_juntar_pedido_so_dentro_da_mesma_linha`.
- `test_limite_de_linhas_descansa_a_mais_antiga_ociosa` (max=2, abre 3).
- `test_sem_vitima_espera_vaga_e_atende_depois`.
- `test_max_um_se_comporta_como_antes` (abrir B descansa A).
- `test_mesma_pasta_mesma_linha` (caminhos com barras/caixa diferentes).
- `test_palavra_de_parar_interrompe_todas`, `test_interromper_da_janela_so_o_foco`.
- `test_memoria_baixa_nao_abre_outra_linha` (monkeypatch `plataforma.memoria_livre_gib`).
- `test_aprovacoes_de_duas_linhas_nao_se_misturam` (a 2ª espera a 1ª).
- `test_resposta_de_fundo_leva_prefixo_e_marca_nova` e as três variações de `fundo_ao_terminar`.
- `test_historico_grava_cada_linha_no_seu_arquivo` e `test_eventos_sem_linha_vao_para_o_foco`.
- `test_ferramenta_enviar_para_projeto_nao_muda_foco` e `test_trocar_projeto_pela_ferramenta_foca_na_hora`.
- `test_prefixo_de_projeto` (puro): "no projeto kreux, arruma o login" → (Kreux, "arruma o login").
- `test_config_linhas_roundtrip` (toml) e `test_config_antiga_sem_secao_linhas_carrega`.
- Tudo de `tests/test_controlador.py`, `test_historico.py`, `test_envio.py`, `test_menu_status.py`, `test_voz.py`
  passa sem mudanças (use as propriedades de compatibilidade).

## 7. Verificação manual (ao fim)

Abrir o app, falar com o Hércules no projeto A pedindo algo demorado ("leia o repositório e me resuma a
arquitetura"), clicar no projeto B e pedir outra coisa, pedir uma música no meio. Confirmar: as duas linhas
respondem, a música toca sem esperar, a barra lateral mostra os dois estados, a resposta de fundo vem com o
nome do projeto. Conferir no Gerenciador de Tarefas que não há mais que 3 processos `claude`.

## 8. Critérios de aceite

- [ ] Suíte completa passa (baseline + novos testes).
- [ ] Nenhum `await` bloqueia o loop esperando outra linha (cada linha tem sua tarefa).
- [ ] `linhas.max_paralelas=1` reproduz o comportamento antigo (teste automatizado).
- [ ] Logs deixam claro em qual linha cada coisa acontece (`log.info("[%s] ...", linha.projeto.nome)`).
- [ ] `CLAUDE.md` do repo descreve `linha.py` e a ideia de linha/foco em 6–8 linhas.

## 9. Armadilhas

- `asyncio.Lock` criado fora do loop (`_trava_aprovacao`) — crie em `_principal()` como as outras travas.
- `ponte.perguntar` é gerador assíncrono consumido na tarefa do turno da linha; cancelar uma linha não pode
  cancelar as outras (`tarefa_turno` por linha, nunca uma global).
- `_emitir` grava histórico; chamar de qualquer linha é seguro, mas o `Historico` precisa de `linha` no evento
  (esquecer o campo manda a mensagem para o foco — escreva um teste que pegue isso).
- Não use `self._projeto` dentro de código de linha; use `linha.projeto`.
- Ferramentas MCP do `youtube_music` criam servidor por ponte; não devem manter estado de módulo que quebre com
  3 pontes (verificar `youtube_music.py`; se houver estado global, proteger com lock).

## Decisões tomadas (implementado em 30/11/2026)

- **Compatibilidade por propriedades:** `_ponte`, `_pensando`, `_pendentes`, `_texto_turno`, `_inicio_turno`,
  `_turno_agiu`, `_refazer_com`, `_apos_turno`, `_tarefa_turno`, `_ultima_resposta`, `_ultimos_arquivos` e
  `_projeto` no `Controlador` apontam para a linha em foco (com setter). Os testes antigos passam sem mudança,
  exceto `test_trocar_projeto_fica_para_o_fim_da_resposta` (agora `..._muda_o_foco_na_hora...`), porque a troca
  deixou de esperar a resposta acabar de propósito.
- **Auditoria de `_pensando`:** estado da bolinha, `_entrar_em_espera` e `_desligar` olham todas as linhas;
  `_completa_pedido`, a "janela livre" de `_ouvir_fala`, `_pode_juntar` e a narração olham a linha em foco/dona.
- **Linha inicial:** o `Controlador` cria a linha da Área livre no `__init__` (para `_ponte` existir antes do
  loop). `_foco_aberto` diz se o app já escolheu o projeto inicial; `_projeto` é `None` até lá.
- **Voltar a uma linha aberta** (mesmo trabalhando) só muda o foco e relê a conversa do histórico; não chama
  `definir_destino` (isso reconectaria a sessão no meio do turno).
- **Ordem do turno:** abrir a conversa da linha → `_garantir_vaga` → perguntar. Sem vaga, o pedido fica em
  `linha.aguardando_vaga` e `_atender_vagas` o retoma ao fim de qualquer turno.
- **Aprovações:** uma por vez, com `asyncio.Lock` criado na primeira chamada (Fase 4 troca por fila).
- **Fala de linha em segundo plano:** por `_falar_da_linha` (Fase 3 troca pelo árbitro).
- **Prefixo manual:** `prefixo_de_projeto()` ("no projeto X, ...") em `_rotear`; a Fase 2 o substitui. A Área
  livre nunca é alvo por prefixo.
- **Histórico:** `Historico` guarda uma conversa aberta por linha (`_abertas`); `abrir(..., linha=, focar=)`,
  `entradas(chave)`, `definir_foco`, `fechar`. Eventos sem `linha` vão para o foco.
- **Interface:** indicador por projeto na barra lateral (●/◉/▲/◌/○, fila, ✉), menu da linha (focar, parar,
  liberar memória) e aba "Linhas" nas configurações. A janela só desenha no chat os eventos da linha em foco;
  de outras linhas mostra pedidos de permissão (com o nome do projeto), balão da bolinha e aviso na bandeja.
- **Não feito (fica para fases seguintes):** campos de roteamento/contexto na aba "Linhas".
- **Testes:** `tests/ajudas_linhas.py` (`PonteFalsa`, `FabricaDePontes`, `criar_controlador`),
  `tests/test_linhas.py`, `tests/test_interface_linhas.py`, `tests/test_janela_linhas.py`. A falha de
  `test_youtube_music` (`ytmusicapi` ausente no venv) já existia antes.
