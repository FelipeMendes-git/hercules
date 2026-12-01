# Fase 3 — Árbitro de fala (uma voz só, em ordem)

Pré-requisitos: Fases 1 e 2. Leia `00-visao-geral.md`.

## Entrega observável

- As respostas de várias linhas **nunca se atropelam** e saem numa ordem previsível.
- Respostas de linhas que não estão em foco começam com o nome do projeto ("No Kreux: …").
- Terminou em segundo plano? **Por padrão fala na hora** (quando a voz estiver livre). A opção
  `fundo_ao_terminar` troca por "só avisar" ou "silêncio". Em "só avisar", dá para perguntar "o que o Kreux
  respondeu?" e o app **repete a resposta sem chamar o Claude**.
- Muitas respostas acumuladas viram um resumo curto ("Terminaram o Kreux, o Enbala e o Hércules. Quer ouvir?").
- O usuário falando **sempre** tem prioridade: a fila pausa enquanto ele fala/dita e continua depois.
- O turno de uma linha **não espera a fala acabar** para liberar o próximo pedido dela.

## 1. `arbitro.py` (novo) — lógica pura e testável

```python
class Tipo(IntEnum):          # menor número = mais prioridade
    APROVACAO = 0             # pergunta de sim/não ao usuário (Fase 4 usa; já existe aqui)
    SISTEMA = 1               # avisos do app ("Fila esvaziada", erros falados)
    RESPOSTA_FOCO = 2         # resposta da linha em foco
    RESPOSTA_FUNDO = 3        # resposta de outra linha
    AVISO_FUNDO = 4           # "O Kreux respondeu." (modo avisar)
    NARRACAO = 5              # progresso narrado; só foco; descartável

@dataclass
class ItemDeFala:
    id: str
    linha: str                # chave da linha ("" = sistema)
    projeto: str
    texto: str
    tipo: Tipo
    criado: float             # monotonic
    ordem_turno: int          # contador global crescente do turno que gerou
    expira_em: float | None   # NARRACAO: criado + 15 s
    prefixar: bool            # dizer "No <projeto>:" antes

class ArbitroDeFala:
    def __init__(self, cfg_linhas, relogio=time.monotonic): ...
    def enfileirar(self, item) -> None
    def proximo(self, foco: str, ultimo_falado: str, agora: float) -> ItemDeFala | None
    def pausar(self) / retomar(self)          # usuário falando/ditando
    def limpar(self, linha: str | None = None)   # palavra de parar, linha parada
    def pendentes(self) -> list[ItemDeFala]
```

### Regras (ordem de decisão em `proximo`)

1. Se pausado → `None`. Descarte expirados (`expira_em`) e itens de narração se já há resposta da mesma linha.
2. Menor `Tipo` primeiro; dentro do mesmo tipo, **ordem do turno** (`ordem_turno`) — a ordem em que os pedidos
   foram *feitos*, não a em que terminaram, quando a diferença for ≤ 500 ms (janela de fusão); fora disso, ordem
   de chegada.
3. **Mesma linha nunca inverte**: itens da mesma linha saem na ordem de `ordem_turno`.
4. Resposta de **foco** fala antes de resposta de fundo do mesmo `Tipo`-nível (já garantido pelo enum).
5. Prefixo: `prefixar=True` quando `item.linha != foco` **ou** quando o item anterior falado era de outra linha;
   o texto falado vira `f"No {projeto}: {texto}"` (só se `cfg.falar_nome_do_projeto`). Respostas do foco logo
   depois de outra do foco não levam prefixo.
6. **Resumo por acúmulo**: se há ≥ `resumir_a_partir_de` itens `RESPOSTA_FUNDO` esperando, `proximo` devolve um
   item sintético `SISTEMA` "Terminaram o X, o Y e o Z. Quer ouvir?" e move os itens para uma lista
   `retidos` (acessível por "sim"/"ouvir" → fala em ordem; "não"/"depois" → só ficam marcados como não lidos).
7. Nada fala durante `APROVACAO` ativa **exceto** o próprio item de aprovação.

## 2. Integração no controlador

- Novo `self._arbitro` e uma tarefa `_laco_arbitro()` em `_principal()` (cancelada em `_desligar`) que:
  espera item (`asyncio.Event`/`Condition`), respeita `self._rascunho`/`self._gravando`/`self._transcrevendo`
  (→ `arbitro.pausar()`), chama `_falar(texto_final)` e emite `ev.Falando(linha, projeto, texto)`.
- `_turno(linha, texto)`: o trecho final troca `await self._falar(fala)` por `self._arbitro.enfileirar(...)`
  (`Tipo` conforme foco, `ordem_turno = self._proximo_turno()` atribuído **quando o pedido foi enviado**, em
  `_iniciar_turno`, não ao terminar). **Não bloqueia**: a linha segue (`_apos_turno`, próxima da fila) na hora.
- `_narrar`: vira `enfileirar(NARRACAO)` só para o foco; mantém as regras de intervalo (6 s / 12 s).
- Todos os `_falar(...)` do app que são *avisos do app* (`"Fila esvaziada"`, `"Projeto X."`, login, erros)
  passam por `enfileirar(SISTEMA)`. **Exceções que continuam diretas**: a saudação (`_tocar_audio_falado`),
  "Pode falar." e "Não entendi" da aprovação (têm que sair já).
- `fundo_ao_terminar`:
  - `"falar"` (padrão) → `RESPOSTA_FUNDO` com prefixo.
  - `"avisar"` → som `pronto` + `AVISO_FUNDO` "O {projeto} respondeu."; guarda `linha.fala_guardada`.
  - `"silencio"` → só o som e a marca "resposta nova".
- **Perguntar pelo que ficou guardado**: intenção local (sem Claude) em `midia.py`-estilo, nova função
  `interpretar_leitura(texto, projetos) -> Projeto | None | "todas"` para: "o que o X respondeu", "o que o X
  disse", "lê a resposta do X", "repete o X", "tem resposta do X?", "o que chegou?" (→ todas as não lidas, em
  ordem). Resolve o projeto com o roteador (§Fase 2). Fala `linha.ultima_fala` (ou o resumo da última
  resposta) direto pelo árbitro e limpa `resposta_nova`. Fica **antes** do envio ao Claude, junto de
  `_tentar_midia`.
- **Voz do usuário tem prioridade**: ao detectar fala do usuário (`_definir_gravando(True)`, rascunho aberto),
  `arbitro.pausar()` e `_parar_fala()` como hoje (o item interrompido **volta ao início da fila** se era
  resposta, e é descartado se era narração/aviso). Ao enviar o rascunho / acabar o rascunho → `retomar()`.
- Palavra de parar (`jabuticabal`) → `arbitro.limpar()` (as respostas continuam salvas no histórico e marcadas
  como não lidas).
- `repetir()` (público) repete a **última coisa falada** (global); `repetir_linha(chave)` público para menu.
- Estado da bolinha `FALANDO`: continua sendo `_falando` global.
- `Falando(linha, projeto, texto)`: a janela compacta usa para o balão; o chat não muda.

## 3. Interface

- Aba **Linhas**: `fundo_ao_terminar`, `falar_nome_do_projeto`, `resumir_a_partir_de` (0 desliga o resumo).
- Barra lateral: cada linha mostra "resposta nova" até ser ouvida ou focada. Menu: "Ouvir resposta".
- Janela: faixa discreta quando há itens retidos ("3 respostas esperando — Ouvir / Depois").
- Bolinha: balão com o prefixo do projeto quando for fala de linha de fundo.

## 4. Testes

`tests/test_arbitro.py` (puros, com relógio injetado, sem asyncio):
`test_prioridade_por_tipo`, `test_mesma_linha_nao_inverte`, `test_janela_de_fusao_ordena_pelo_pedido`,
`test_prefixo_quando_nao_e_foco`, `test_sem_prefixo_para_foco_seguido`, `test_narracao_expira`,
`test_narracao_some_se_ha_resposta`, `test_resumo_por_acumulo_retem_itens`, `test_pausa_nao_devolve_nada`,
`test_limpar_por_linha`, `test_item_interrompido_volta_ao_inicio_se_resposta`.
`tests/test_leitura_local.py`: `interpretar_leitura` com as frases de §2 (puro).
`tests/test_fala_orquestrada.py` (com `PonteFalsa` e `Reprodutor` falso): duas linhas terminando quase juntas
falam em ordem sem sobreposição; usuário falando pausa a fila; modo avisar não fala a resposta mas "o que o X
respondeu" sim; turno libera o próximo pedido da linha antes de a fala terminar.

## 5. Verificação manual

Dois projetos com respostas longas terminando quase juntas; falar por cima; "jabuticabal"; modo "avisar" +
"o que o Kreux respondeu?"; 3 projetos terminando juntos (resumo).

## 6. Critérios de aceite

- [ ] Nunca há dois áudios do assistente ao mesmo tempo (`_trava_fala` continua sendo a última defesa).
- [ ] Nenhuma resposta se perde: tudo que não foi falado fica no histórico e marcado como não lido.
- [ ] Todos os testes da Fase 1 continuam passando.

## Decisões tomadas (implementado em 30/11/2026)

- **Tipos:** o `Tipo.RESPOSTA` é um só; vira "foco" ou "fundo" **na hora de falar** (a linha em foco pode mudar
  enquanto a resposta espera). `RESPOSTA_FOCO`/`RESPOSTA_FUNDO` do plano viraram essa decisão dinâmica em `_chave`.
- **Janela de fusão** de 0,4 s só para respostas (aprovação, avisos do app e narração saem na hora).
- **Quem consome:** `Controlador._laco_arbitro` (a cada 0,1 s, só com a voz livre, sem você falando e sem
  pergunta de sim/não pendente). Fala interrompida por você volta inteira à fila (a `geracao` do árbitro evita
  que a palavra de parar a traga de volta).
- **Turno não espera a fala:** `_turno` só enfileira; a linha já inicia o próximo pedido dela.
- **Modo "avisar":** fala "O X respondeu." (`AVISO_FUNDO`) e guarda a fala em `linha.fala_guardada`;
  "o que o Kreux respondeu?", "o que chegou?" e o menu "Ouvir a última resposta" leem sem chamar o Claude
  (`leitura.py`). "Como está o X?" só é lido se há algo guardado; senão vai para o Claude.
- **Resumo:** com `resumir_a_partir_de` respostas de fundo acumuladas, fala "Terminaram o X, o Y e o Z. Quer
  ouvir?"; "sim"/"pode ler" libera, "não"/"depois" adia. Itens liberados não entram de novo no resumo.
- **Continuam diretos (`_falar`)**: saudação, "Pode falar", avisos de projeto/conversa nova e perguntas de
  permissão (a Fase 4 mexe nelas). A pergunta de rota ("É o Kreux?") entra como `APROVACAO` no árbitro.
- **Evento `Falando`** é emitido; a bolinha não tem balão de fala, então nenhuma tela o usa ainda.
- **Testes:** `test_arbitro.py` (puro), `test_leitura.py`, `test_fala_orquestrada.py` (com voz falsa que mede
  atropelo).
