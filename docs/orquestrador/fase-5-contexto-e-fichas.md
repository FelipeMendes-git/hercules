# Fase 5 — Contexto das linhas (fichas e renovação)

Pré-requisitos: Fases 1–4. Leia `00-visao-geral.md`.

## Por que existe

Contexto cheio custa caro de duas formas: cada pedido reenvia a conversa inteira, e retomar uma conversa longa
depois que o cache expirou sai pelo preço cheio. O Claude Code compacta sozinho perto do limite, mas só quando
já gastou muito. A ideia: **a linha é o projeto; a conversa dentro dela é descartável.** O app mantém uma
*ficha* e **renova a sessão antes de encher**.

## Entrega observável

- Cada linha mostra na barra lateral um medidor de contexto (anel/barra) com tooltip "% usada · tokens · custo".
- Ao passar de `linhas.renovar_acima_pct` (padrão 55%) **entre dois turnos**, a linha é renovada: o app pede
  à sessão (ainda quente) uma ficha curta, fecha a sessão e abre outra que começa só com a ficha. A conversa
  no chat continua contínua (um marco "Contexto renovado" aparece).
- Linha parada há mais de `renovar_inativa_min` com contexto maior que `renovar_min_tokens` **não retoma** a
  conversa longa: abre sessão nova com a ficha no próximo pedido.
- A linha geral (Área livre) renova mais cedo e pode usar um modelo mais barato (`modelo_linha_geral`).
- Nada disso interrompe ou atrasa uma resposta em andamento.

## 1. Medir o contexto

O SDK instalado (`claude-agent-sdk 0.2.189`) já tem `ClaudeSDKClient.get_context_usage()` →
`{totalTokens, maxTokens, rawMaxTokens, percentage, model, isAutoCompactEnabled, autoCompactThreshold?, ...}`
(a mesma informação de `/context`). **Use isto**, não estimativa por `ResultMessage.usage`.

- `PonteClaude.uso_de_contexto() -> UsoContexto | None`: roda **dentro da tarefa trabalhadora** (o SDK exige a
  mesma tarefa: novo tipo de pedido `"contexto"` na fila `_trabalhador`) e devolve `(tokens, maximo, pct)`;
  `None` se não conectada ou se falhar (nunca levanta).
- Chame **uma vez ao fim de cada turno** (depois do `EventoFim`, antes de falar/liberar a fila), fora do
  caminho crítico: dispare como `asyncio.create_task` e atualize `linha.tokens`, `linha.contexto_pct` e emita
  `LinhaMudou`. Custo: uma chamada local do CLI, sem tokens.
- `janela_contexto`: usar `maxTokens`/`rawMaxTokens` do retorno (cobre modelos de 200 mil e de 1 milhão).
- Custo acumulado: somar `EventoFim.custo_usd` em `linha.custo_usd`.

### Métodos novos em `PonteClaude` (todos passam pela fila da tarefa trabalhadora)

- `uso_de_contexto()`: acima.
- `perguntar_interno(texto, permissoes_internas=None) -> tuple[str, EventoFim]`: igual a `perguntar`, mas os
  eventos de texto/ação **não** vão ao chat nem à fala (viram log); devolve o texto final. A Fase 6 reutiliza
  com `permissoes_internas`.
- `definir_nota(texto)`: grava `_nota_proxima` (já existe o campo; só falta o método público).
- `esquecer_sessao()`: zera `self.sessao` para a próxima conexão ser nova (sem `resume`).

## 2. `ficha.py` (novo)

```python
@dataclass
class Ficha:
    chave: str; projeto: str; caminho: str
    objetivo: str = ""
    decisoes: list[str] = field(default_factory=list)
    arquivos: list[str] = field(default_factory=list)     # tocados, mais recentes primeiro (máx. 25)
    pendencias: list[str] = field(default_factory=list)
    ultimo_pedido: str = ""
    ultima_resposta: str = ""                             # primeiros ~600 caracteres
    geracao: int = 0                                      # quantas renovações já houve
    atualizada: str = ""                                  # ISO
    registrada_ate: str = ""                              # Fase 6: até quando já foi para a memória externa

class RepositorioDeFichas:           # dados/fichas/<chave-sanitizada>.json, escrita atômica como estado.py
    def ler(self, chave) -> Ficha; def salvar(self, ficha); def apagar(self, chave)

def atualizar_mecanica(ficha, pedido, editados, resposta_visivel) -> Ficha   # barato, a cada turno
def renderizar_para_prompt(ficha) -> str     # texto compacto (≤ ~1.200 tokens) que abre a sessão nova
def mesclar_resumo_do_claude(ficha, texto) -> Ficha   # lê as seções devolvidas pela sessão antes de renovar
```

- **Atualização mecânica a cada turno** (`atualizar_mecanica`): sem chamar o Claude. Guarda o pedido, os
  arquivos editados (já existe `editados` em `_turno`) e o começo da resposta. Falha silenciosa.
- **Resumo de qualidade só na renovação** (§3): um turno interno à sessão ainda quente, pedindo
  seções fixas em markdown curto: *Objetivo / Decisões tomadas / Arquivos importantes / Pendências*. O parser é
  tolerante: se a resposta não vier no formato, guarda o texto cru em `objetivo`.

## 3. Renovação (`Controlador._renovar_linha(linha, motivo)`)

Gatilhos (checados em `_depois_do_turno_da_linha` e na `_manutencao` de 10 s):

| Motivo | Condição |
| --- | --- |
| `"tamanho"` | `contexto_pct ≥ renovar_acima_pct` e `renovar_acima_pct > 0` e `tokens ≥ renovar_min_tokens` |
| `"inativa"` | ociosa há ≥ `renovar_inativa_min` **e** `tokens ≥ renovar_min_tokens` — executa **ao ficar inativa** (para o registro da Fase 6 ocorrer com cache quente) ou, se descansada, **no próximo pedido** abrindo sessão nova com a ficha em vez de `resume` |
| `"manual"` | menu da barra lateral "Renovar contexto" / comando de voz "renova o contexto do X" (intenção local) |
| `"geral"` | linha geral usa limiar próprio: `min(renovar_acima_pct, 30)` |

Nunca renova se: linha `pensando`, com aprovação pendente, com `pendentes` (renova **antes** de iniciar o
próximo pedido da fila, não no meio), ou já `renovando`.

Passos (estado `renovando` em `LinhaMudou`; o usuário pode continuar pedindo — o pedido espera a renovação
terminar, na fila da própria linha):

1. (Fase 6) se memória externa ligada e `"renovar"` ∈ `quando`: `await registrar_na_memoria(linha, "renovar")`.
2. Turno interno: `ponte.perguntar_interno(PROMPT_FICHA)` (não emite `TextoClaude`, não fala, não grava no
   chat; custo vai para `linha.custo_usd`). Prompt fixo curto pedindo as quatro seções em ≤ 200 palavras.
   Timeout 60 s; falha → fica só a ficha mecânica.
3. `mesclar_resumo_do_claude` + `fichas.salvar`.
4. `ponte.descansar()` e `estado.esquecer_sessao(caminho)` (a próxima conexão é **sessão nova**).
5. `ponte.definir_nota(renderizar_para_prompt(ficha))`: usa o mecanismo existente `_nota_proxima` (texto antes da
   próxima pergunta), com cabeçalho "Contexto herdado: esta é uma conversa nova do mesmo projeto; abaixo está o
   resumo do que já foi feito. Confie nele, mas confira os arquivos antes de depender de detalhes."
6. `historico.associar_sessao(...)` quando a sessão nova nascer (o arquivo da conversa continua o mesmo, com uma
   entrada `{"tipo": "marco", "texto": "Contexto renovado (motivo)"}`); emite `LinhaRenovada`.
7. `ficha.geracao += 1`; `linha.tokens=None`, `contexto_pct=0`.
8. Reabrir (`preaquecer`) só se for a linha em foco e o app não estiver em espera.

Retomada **normal** (sem renovar) continua como hoje: `estado.sessao(caminho)` + `resume`.

## 4. Instrução extra opcional (subagentes)

`linhas.subagentes_para_leitura` (padrão `True`): acrescenta ao `append` do system prompt
(`instrucoes_de_voz`) duas linhas: "Para ler muitos arquivos ou fazer buscas grandes, delegue a subagentes e
trabalhe só com o resumo deles; isso mantém a conversa curta e barata." Só afeta conversas pelo app.

## 5. Modelo da linha geral

`linhas.modelo_linha_geral` (vazio = igual ao app). A `PonteClaude` da linha geral recebe uma cópia de
`cfg.claude` com `modelo` trocado. Mudança de modelo/esforço pelo usuário (`ajustar_claude`) continua valendo
para as linhas normais.

## 6. Interface

- Barra lateral: medidor (anel) por linha; cor muda em 55% / 75%; tooltip com tokens, % e custo; menu
  "Renovar contexto agora".
- Aba **Linhas**: `renovar_acima_pct`, `renovar_inativa_min`, `renovar_min_tokens`, `modelo_linha_geral`
  (combo: "Igual ao principal", Opus, Sonnet, Haiku), `subagentes_para_leitura`.
- Chat: o marco "Contexto renovado" aparece como divisória discreta (não é fala).
- (Opcional pequeno) janela de "Uso" simples: tabela de linhas × tokens × custo da sessão do app.

## 7. Testes

`tests/test_ficha.py`: `test_atualizacao_mecanica_limita_arquivos_e_texto`, `test_render_cabe_no_limite`,
`test_parser_tolerante_ao_formato`, `test_repositorio_escrita_atomica_e_leitura_antiga`.
`tests/test_renovacao.py` (com `PonteFalsa.uso_contexto` e `perguntar_interno` falsos):
`test_nao_renova_abaixo_do_limite`, `test_renova_acima_do_limite_entre_turnos`,
`test_nao_renova_no_meio_de_turno_nem_com_aprovacao`, `test_pedido_durante_renovacao_espera_e_usa_ficha`,
`test_inativa_renova_so_se_contexto_grande`, `test_retomada_normal_se_contexto_pequeno`,
`test_geral_renova_mais_cedo`, `test_falha_do_resumo_mantem_ficha_mecanica`,
`test_historico_continua_no_mesmo_arquivo_com_marco`, `test_limite_zero_desliga`.
`tests/test_ponte_contexto.py`: o pedido `"contexto"` roda na tarefa trabalhadora e `None` em erro.

## 8. Verificação manual

Forçar `renovar_acima_pct=5` e `renovar_min_tokens=1000` numa linha; conversar até renovar; conferir que o
Claude continua sabendo do objetivo na conversa nova e que o medidor zera. Conferir o tempo da renovação
(< 15 s típico) e que outras linhas não travam.

## 9. Critérios de aceite

- [ ] `get_context_usage` nunca roda fora da tarefa da ponte.
- [ ] Renovar nunca perde um pedido em fila nem o histórico exibido.
- [ ] Com `renovar_acima_pct = 0` e `renovar_inativa_min = 0` o comportamento é o das fases anteriores.

## Decisões tomadas (implementado em 30/11/2026)

- **Medida do contexto:** `PonteClaude.uso_de_contexto()` (pedido `"contexto"` na fila da tarefa trabalhadora →
  `ClaudeSDKClient.get_context_usage()`; `maxTokens` já desconta o buffer de autocompactação). Chamada ao fim de
  cada turno, com prazo de 8 s; falha devolve `None` e nada acontece. Os limites usam **a porcentagem real** e,
  junto, o piso `renovar_min_tokens` (evita renovar conversa pequena em modelo de janela curta).
- **Quando renova:** entre dois turnos (`_cuidar_do_contexto`, antes de começar o próximo pedido da fila) e por
  inatividade (`_renovar_linhas_paradas`, a cada 10 s, só com a sessão ainda aberta). Nunca com a linha
  pensando, com pergunta pendente ou com fila (renova **antes** de o pedido da fila começar). A conversa geral
  usa `min(renovar_acima_pct, 30)`.
- **Voltar depois de muito tempo:** a linha já descansou e o cache expirou; se a conversa era grande
  (`renovar_min_tokens`) e a pausa passou de `renovar_inativa_min`, o pedido novo abre uma conversa nova com a
  ficha **sem pedir resumo** (a sessão estava fechada). Para isso `Linha.parada_s` guarda quanto tempo a linha
  estava parada quando o pedido chegou (o `ultimo_uso` é atualizado ao começar o turno).
- **Passos da renovação** (`_renovar_linha`): gancho da memória externa (Fase 6) → turno interno que pede o
  resumo (prazo 60 s; falha mantém a ficha mecânica) → `esquecer_sessao()` + `estado.esquecer_sessao` →
  `definir_nota(ficha)` (usa o `_nota_proxima` da ponte) → `LinhaRenovada` (o histórico grava um "marco" no
  mesmo arquivo da conversa) → reabre a linha em foco. Pedidos que chegam no meio esperam na fila da linha e
  saem juntos, já com a ficha.
- **Ficha:** `ficha.py` — `dados/fichas/<nome>-<sha1>.json` (o nome usa SHA-1 do caminho, não `hash()`, que muda
  a cada execução). Atualização mecânica a cada turno (pedido, arquivos tocados, começo da resposta); resumo do
  Claude só na renovação, em quatro seções.
- **Modelo da conversa geral** e **instrução de subagentes** entram por `_cfg_claude_da(linha)` e
  `PonteClaude.instrucoes_do_app`.
- **Interface:** o indicador da barra lateral mostra `NN%` a partir de 40% de contexto (âmbar ≥ 55, vermelho ≥
  75); tooltip com tokens e custo; menu "Renovar o contexto agora"; aviso "Contexto renovado" na conversa; voz:
  "renova o contexto (do X)".
- **Testes:** `test_ficha.py` (inclui a ponte real com cliente falso) e `test_renovacao.py`.
