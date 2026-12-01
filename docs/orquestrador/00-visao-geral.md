# Hércules como orquestrador — visão geral

Documento mestre. Leia este arquivo inteiro antes de qualquer fase; cada `fase-N-*.md` assume o que está aqui.
Escrito em 30/11/2026. O dono do projeto **não vai revisar o plano**: quem implementa decide os detalhes que
faltarem, seguindo os princípios abaixo, e registra o que decidiu num bloco "Decisões tomadas" no fim do
arquivo da fase.

## 1. O problema

Hoje o app tem **uma conversa com o Claude por vez** (`PonteClaude` única, `_pensando`, `_pendentes`,
`_texto_turno`… no `Controlador`). Para falar de um projeto enquanto outro trabalha, a troca de projeto
interrompe e reabre a sessão ([controlador.py `_trocar_projeto`](../../src/assistente_local/controlador.py)),
e qualquer pedido feito durante um turno cai na fila global e **espera o turno acabar**.

Objetivo: falar de vários projetos e pedir música **ao mesmo tempo**, sem fila global, com respostas
**ordenadas** na voz, gastando **menos tokens** (contexto de cada linha sob controle).

## 2. Princípios (decidem qualquer dúvida)

1. **O orquestrador é o app (Python), não um modelo.** Roteamento, filas, ordem da fala e renovação de contexto
   são código determinístico e barato. O Claude só entra onde precisa pensar. Nada de "agente chefe" gastando
   tokens para repassar pedidos.
2. **Uma linha de trabalho por projeto** (sessão do Claude Code própria, que dura entre os pedidos). Nunca
   um subagente por pedido. Dentro da linha, o Claude decide sozinho se usa os subagentes dele.
3. **Uma voz só, uma boca só.** O usuário tem um microfone e o app uma voz: rascunho, fala e aprovação por voz
   continuam **globais**. Só o trabalho com o Claude é paralelo.
4. **Linha não é conversa eterna.** O que dura é a *ficha* da linha (resumo mantido pelo app); a sessão do
   Claude é descartável e renovada antes de encher.
5. **Compatível e reversível.** `linhas.max_paralelas = 1` deve se comportar como o app de hoje (a linha
   anterior descansa ao abrir outro projeto). Todo teste existente continua passando.
6. **Windows primeiro, Linux sem quebrar** (o repo tem suporte a Linux: `plataforma.py`, `scripts/*.sh`). Nada
   de caminho com barra fixa, nada específico de Windows fora de `plataforma.py`.
7. **Memória da máquina é limite de verdade** (16 GB, ~4 GB livres). Cada sessão é um processo `claude`.
   Limite padrão de 3 linhas abertas; descansar a mais antiga ociosa; olhar a RAM livre antes de abrir outra.
8. **Falha de uma linha não derruba as outras nem o app.** Exceção numa linha → aviso na tela, linha volta a
   ocioso; as demais seguem.

## 3. Vocabulário

| Termo | Significado |
| --- | --- |
| **Linha** | Estado de trabalho de um projeto: pasta, `PonteClaude`, fila, turno em andamento, ficha. Chave = `normcase(abspath(caminho))` (a mesma de `estado._chave`). |
| **Foco** | A linha para onde vão os pedidos sem pista de projeto. É a "última usada". Substitui o `self._projeto` único. |
| **Linha geral** | A "Área livre" (`NOME_AREA_LIVRE`) tratada como uma linha comum, para perguntas soltas. |
| **Ficha** | Resumo curto e persistido de uma linha (objetivo, decisões, arquivos, pendências). Fase 5. |
| **Árbitro de fala** | Fila de prioridade que decide o que a voz diz e em que ordem. Fase 3. |
| **Memória externa** | Opção desligada por padrão: o agente da linha chama uma skill do usuário (ex.: `segundo-cerebro`) para registrar contexto. Fase 6. |

## 4. Arquitetura-alvo

```
 microfone → ouvinte → reconhecimento (2 estágios, global)
                          │ texto
                          ▼
              mídia local? ──sim──► midia.py (sem Claude)           [já existe]
                          │ não
                          ▼
                  rascunho global (câmbio / silêncio)               [já existe]
                          │ pedido pronto
                          ▼
                  ROTEADOR (Fase 2)  ──► linha-alvo (+ texto limpo)
                          │
        ┌─────────────────┼──────────────────┐
        ▼                 ▼                  ▼
     Linha A           Linha B            Linha geral         (Fase 1)
   PonteClaude       PonteClaude         PonteClaude
   fila própria      fila própria        fila própria
   ficha (F5)        ficha (F5)          ficha (F5)
        │                 │                  │
        └──── eventos com `linha` ───────────┘
                          ▼
        ÁRBITRO DE FALA (F3) + FILA DE APROVAÇÕES (F4) → voz / janela
```

Arquivos novos (nomes fixos, para as fases se referirem uns aos outros):

| Arquivo | Fase | Conteúdo |
| --- | --- | --- |
| `src/assistente_local/linha.py` | 1 | `Linha` (estado por projeto) e `GerenciadorDeLinhas` |
| `src/assistente_local/foneticas.py` | 2 | normalização fonética pt-BR e comparação de nomes |
| `src/assistente_local/roteador.py` | 2 | decide a linha-alvo de um pedido |
| `src/assistente_local/vocabulario.py` | 2 | vocabulário por projeto para inferir por assunto |
| `src/assistente_local/arbitro.py` | 3 | `ArbitroDeFala` |
| `src/assistente_local/ficha.py` | 5 | `Ficha`, persistência e renovação |
| `src/assistente_local/memoria_externa.py` | 6 | registro de contexto via skill |
| `docs/orquestrador/*.md` | — | estes planos |

## 5. Contratos que atravessam as fases

### 5.1 Eventos (`eventos.py`)

Todo evento de conversa ganha o campo opcional **`linha: str = ""`** (chave da linha; vazio = foco/legado):
`FalaUsuario`, `InicioResposta`, `TextoClaude`, `AcaoClaude`, `FimResposta`, `PedidoAprovacao`,
`AprovacaoResolvida`, `Fila`, `ConversaCarregada`, `ConversaNova`, `Rascunho` (não — é global). Campo com
valor padrão no **fim** do dataclass para não quebrar construtores existentes.

Eventos novos:

```python
@dataclass
class LinhaMudou:            # estado ao vivo de uma linha (barra lateral)
    chave: str; nome: str; caminho: str
    estado: str              # "ociosa" | "pensando" | "aprovacao" | "descansando" | "aguardando_vaga" | "renovando"
    foco: bool = False
    resposta_nova: bool = False
    fila: int = 0
    contexto_pct: float | None = None   # Fase 5
    custo_usd: float = 0.0              # acumulado da sessão do app
    tokens: int | None = None           # Fase 5

@dataclass
class LinhaFechada:          # linha removida (projeto arquivado/removido)
    chave: str

@dataclass
class Falando:               # Fase 3: o que a voz está dizendo agora
    linha: str; projeto: str; texto: str

@dataclass
class LinhaRenovada:         # Fase 5
    chave: str; motivo: str; tokens_antes: int | None = None
```

A janela **só desenha no chat os eventos da linha em foco**; os das outras linhas só atualizam a barra
lateral (via `LinhaMudou`) e o histórico em disco.

### 5.2 Histórico por linha

`Historico` hoje tem **uma** conversa atual (`_atual`, `_cabecalho`). Passa a ter um **dicionário** de
conversas abertas por chave de linha, com `abrir(projeto, caminho, sessao)` devolvendo as entradas e
`registrar_evento(evento)` roteando por `evento.linha`. Formato dos arquivos `.jsonl` **não muda**.
Mantém compatibilidade: sem `linha`, grava na conversa do foco.

### 5.3 Configuração (`config.py`)

Duas seções novas, todas com padrão que preserva o comportamento atual quando possível. Serializadas em
`config.toml` pelo mecanismo existente (`_de_dict`/`salvar`); campos ausentes caem no padrão.

```python
@dataclass
class Linhas:
    max_paralelas: int = 3                 # processos do Claude abertos ao mesmo tempo. 1 = comportamento antigo
    memoria_minima_gib: float = 1.5        # abaixo disso, não abre outra linha
    descansar_inativa_min: float = 10.0    # fecha o processo de uma linha parada (a conversa continua)
    # roteamento (Fase 2)
    rotear_por_assunto: bool = True
    perguntar_quando_duvida: bool = True
    sem_pista: str = "foco"                # "foco" | "geral"
    similaridade_nome_minima: float = 0.72
    aprender_grafias: bool = True
    # fala (Fase 3)
    fundo_ao_terminar: str = "falar"       # "falar" | "avisar" | "silencio"
    falar_nome_do_projeto: bool = True
    resumir_a_partir_de: int = 3           # com N respostas acumuladas, diz um resumo em vez de ler todas
    # aprovações (Fase 4)
    aprovacao_fila_max_min: float = 10.0
    # contexto (Fase 5)
    renovar_acima_pct: float = 55.0        # % do contexto usado que dispara a renovação (0 = desligado)
    renovar_inativa_min: float = 60.0      # parada há mais que isso E contexto grande → renova em vez de retomar
    renovar_min_tokens: int = 40000        # abaixo disso, retomar a conversa sai barato: não renova
    modelo_linha_geral: str = ""           # vazio = o mesmo do app
    subagentes_para_leitura: bool = True   # instrução extra: leituras grandes vão para subagentes

@dataclass
class MemoriaExterna:                      # Fase 6
    ligada: bool = False
    skill: str = ""                        # ex.: "segundo-cerebro"
    quando: list[str] = field(default_factory=lambda: ["renovar", "fechar_app"])  # + "linha_inativa"
    pasta_extra: str = ""                  # pasta fora do projeto que a skill precisa escrever (o cofre)
    instrucao: str = ""                    # vazio = texto padrão
    espera_max_s: float = 120.0
```

`Config` ganha `linhas: Linhas` e `memoria_externa: MemoriaExterna`. A tela de configurações ganha as abas
**"Linhas"** (Fase 1, e cada fase acrescenta seus campos) e **"Memória externa"** (Fase 6). Cada campo novo
precisa de: `QCheckBox`/`QSpinBox`/`QComboBox` em `interface/configuracoes.py`, leitura em `resultado()` e
dica (tooltip) em português simples.

### 5.4 Memória do projeto

O repositório já tem notas do usuário em `C:\Users\mikae\.claude\projects\C--projetos-hercules\memory\`
(`orquestrador-decisoes.md`). Ao terminar cada fase, atualize essa nota com o que mudou de decisão.

## 6. Regras de execução (para quem implementa)

- **Antes de tudo:** `git switch main && git pull` (o `origin` é o repositório do Felipe;
  `FelipeMendes-git/hercules`). Crie uma branch `orquestrador` a partir da `main`. **Commit só quando o
  usuário pedir** (regra do `CLAUDE.md`). Se o usuário pedir, um commit por fase, mensagens em português no
  padrão do repo (`feat(orquestrador): ...`), com a linha `Co-Authored-By` que a sessão indicar.
- **Linha de base:** rode `.venv\Scripts\python -m pytest -q` antes da Fase 1 e anote o que já falhava.
  Depois de cada fase, a suíte inteira tem de passar (exceto o que já falhava).
- **Reiniciar o app:** o app roda dentro de `.venv\Scripts\hercules.exe` e *esta* conversa roda dentro dele.
  Não reinicie sozinho no meio do trabalho; ao fim de cada fase, agende o reinício num processo separado,
  como o `CLAUDE.md` descreve.
- **Subagentes:** no máximo 2 escrevendo código ao mesmo tempo, nunca `npm`/build em paralelo, conferir RAM
  livre antes (`CLAUDE.md` global do usuário). As fases são **sequenciais**; não paralelize fases.
- **Não rodar o Claude de verdade nos testes.** Use a `PonteFalsa` (abaixo). Teste manual com o app real só no
  fim de cada fase, descrito na seção "Verificação manual".
- **Tamanho dos passos:** cada fase deixa o app **funcionando**. Se uma etapa de uma fase não couber, deixe a
  funcionalidade atrás de uma flag de config desligada, nunca meio feita.
- **README:** a vitrine do projeto (português). Atualize só na Fase 6 (seção curta "Várias conversas ao mesmo
  tempo" + opções). `CLAUDE.md` do repo: atualize no fim da Fase 1 (descrição de `linha.py`) e da Fase 6.

## 7. Estratégia de testes

Criar em `tests/conftest.py` (ou `tests/ajudas.py`) a **`PonteFalsa`**: mesma interface pública que
`PonteClaude` (`iniciar`, `definir_destino`, `preaquecer`, `descansar`, `perguntar` assíncrono, `interromper`,
`desfazer`, `fechar`, `conectado`, `ocupado`, `info`, `cfg`, `abrir_login`, `verificar_login`,
`pode_desfazer`, `descricao_cli`), que:

- recebe um *roteiro* por chamada de `perguntar` (lista de `EventoTexto`/`EventoAcao`/`EventoFim` com
  `await asyncio.sleep(x)` entre eles) e registra o que recebeu (`self.recebidos`);
- permite pedir permissão como a real (`self._pedir_permissao`) num passo do roteiro;
- expõe `uso_contexto` configurável para a Fase 5 (`get_context_usage` falso).

`Controlador` precisa de um ponto de injeção: parâmetro `fabrica_ponte: Callable[[...], PonteClaude]` (padrão =
`PonteClaude`), usado por `GerenciadorDeLinhas`. Os testes existentes em `tests/test_controlador.py` montam o
controlador com `_controlador(tmp_path, monkeypatch, ...)`; estenda esse ajudante, não o reescreva.

Cada fase lista seus testes por nome. Regra geral: **todo comportamento de decisão (roteador, árbitro,
renovação) tem teste puro, sem asyncio e sem Qt**; só o mínimo precisa de loop.

## 8. Riscos transversais

| Risco | Mitigação |
| --- | --- |
| ~45 usos de `_pensando` com semânticas diferentes (foco × qualquer linha) | Fase 1 começa com uma tabela de auditoria (ver fase-1); grep `_pensando`, `_texto_turno`, `_turno_agiu`, `_refazer_com`, `_pendentes`, `_aprovacao`, `_projeto`, `_ponte` |
| Janela assume uma conversa só | Filtrar por `evento.linha` na janela; recarregar a conversa do foco em `ConversaCarregada` |
| Música/YouTube Music (`youtube_music.py`, `midia.py`) com estado global e duas linhas pedindo ao mesmo tempo | Serializar com um `asyncio.Lock` no `controlador` (um comando de mídia por vez); as ferramentas MCP do YouTube Music já são do processo do app |
| Duas linhas editando a mesma pasta | Linha é por projeto/pasta; **mesma pasta = mesma linha**. Nunca abrir duas linhas com o mesmo `caminho` |
| Contexto/custo explodindo | Fase 5; até lá o limite de 3 linhas segura o pior caso |
| Aprovações sobrepostas | Trava simples na Fase 1, fila de verdade na Fase 4 |
| `Whisper` errando nome de projeto | Fase 2 (fonética + dica ao Whisper + aprendizado) |
| Skill de memória escrevendo fora da pasta do projeto pede aprovação | Fase 6 (`add_dirs` + auto-permissão restrita) |

## 9. Ordem e dependências

1 → 2 → 3 → 4 → 5 → 6. As Fases 1 e 2 já resolvem o pedido principal. As 5 e 6 reduzem gasto de tokens e
persistem conhecimento. A barra lateral ganha o estado ao vivo ao longo das Fases 1, 3, 4 e 5.

## 10. Fora de escopo (não faça)

- Subagente por pedido, "agente chefe" ou roteador por LLM como caminho principal.
- Mexer no reconhecimento em dois estágios, na palavra de parar, na saudação ou na lógica de mídia, exceto onde
  uma fase pedir.
- Trocar o Agent SDK ou o modelo de permissões.
- Gravar áudio de várias vozes. Uma voz só.
