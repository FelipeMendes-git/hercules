# Fase 4 — Aprovações por linha

Pré-requisitos: Fases 1–3. Leia `00-visao-geral.md`.

## Entrega observável

- Duas linhas podem pedir permissão ao mesmo tempo sem se atropelar: as perguntas formam uma **fila ordenada**,
  cada uma dita com o nome do projeto ("No Kreux: posso rodar npm test?").
- "Sim"/"não" por voz vale **sempre para a pergunta da vez** (a primeira da fila); pelo mouse dá para responder
  **qualquer** card, de qualquer linha, a qualquer hora.
- A janela mostra uma **caixa de entrada de aprovações** (fixa no topo) com todos os pedidos pendentes de todas
  as linhas, cada um com o projeto, o comando e os botões Aprovar / Aprovar sempre / Negar.
- A barra lateral mostra o estado "esperando você" (âmbar) na linha.
- A bolinha entra em `APROVACAO` enquanto houver pergunta da vez.

## 1. Modelo

Substitui `_Aprovacao` única por:

```python
@dataclass
class Aprovacao:
    id: str
    linha: str                 # chave
    projeto: str
    pergunta: str              # "Posso ...?"
    falada: str
    detalhe: str
    ferramenta: str
    chave_sempre: str
    futuro: asyncio.Future
    criada: float
    falada_em: float | None = None      # quando virou a pergunta da vez e foi dita
```

`Controlador._aprovacoes: list[Aprovacao]` (ordem de chegada) e `_da_vez() -> Aprovacao | None`.

## 2. Regras

1. **Pergunta da vez** = a primeira da lista cuja pergunta ainda não expirou. Quando a anterior é resolvida
   (voz, clique, tempo), a seguinte vira a da vez e **é dita** (item `Tipo.APROVACAO` do árbitro, prioridade 0).
2. **Foco passa na frente só se ainda não foi dita**: se chega pergunta da linha em foco e a da vez é de outra
   linha **ainda não falada**, a do foco assume a vez. Pergunta já falada nunca é "roubada".
3. **Prefixo do projeto** em toda pergunta falada quando houver mais de uma linha (ou a da vez não é a do foco).
4. **Tempo**: `claude.tempo_aprovacao_s` conta **a partir de `falada_em`** (da vez). Cards que ainda esperam a
   vez expiram em `linhas.aprovacao_fila_max_min` (padrão 10 min) → negado, a linha continua com a mensagem de
   recusa já existente em `_permissao`.
5. **Voz**: `_ouvir_fala` com `self._aprovacao is not None` passa a olhar `self._da_vez()`; resposta
   `interpretar_resposta` resolve **só a da vez**. "Não entendi. Responda sim ou não." continua.
   Comandos novos locais (sem Claude): "aprova tudo" / "nega tudo" são **proibidos** (risco); mas "sim para
   todas as do X" não existe. Mantenha só sim/não da vez. (Decisão de segurança: aprovação em massa por voz é
   perigosa com ruído de microfone.)
6. **Linha em segundo plano esperando aprovação não pode ser descansada** (`vitima_para_vaga` já exclui) nem
   renovada (Fase 5) até resolver.
7. **"Parar esta linha"/palavra de parar**: nega e remove as aprovações da linha/de todas (com `por="parar"`).
8. **Janela do app em outro estado**: `_aceitar_respostas_curtas(math.inf)` enquanto houver pergunta da vez
   (mesma lógica de hoje), voltando a `_janela_ate` quando a lista esvaziar.
9. Ferramentas do app (`PREFIXO_APP`), `mcp__spotify__*` e `youtube_music` seguem **auto-permitidas** (sem
   mudança).
10. Cada linha mantém o próprio `_permitidos` ("sempre") — já é assim por `PonteClaude`. Sem mudança.

## 3. Mudanças no código

- `controlador.py`: reescrever `_pedir_permissao(linha, ferramenta, entrada, contexto, chave)` (remove a
  `_trava_aprovacao` provisória da Fase 1): cria `Aprovacao`, anexa à lista, emite
  `PedidoAprovacao(id, pergunta, detalhe, ferramenta, chave_sempre, linha=..., projeto=...)`, atualiza estado,
  `await` no futuro com os tempos acima; `finally` remove da lista, promove a próxima (`_promover_da_vez()`).
  `_resolver_aprovacao(id_, aprovado, sempre, por)` resolve por **id**, não por "a atual". `responder_aprovacao`
  (público) já recebe o id: passa a aceitar qualquer id da lista.
- `_calcular_estado`: `APROVACAO` se `_da_vez()`; detalhe = pergunta da vez.
- `eventos.py`: `PedidoAprovacao` e `AprovacaoResolvida` ganham `linha` e `projeto` (padrões vazios).
- `historico.py`: a aprovação grava na conversa da linha (já roteado por `linha`).
- `LinhaMudou.estado = "aprovacao"` enquanto a linha tiver aprovação pendente.
- Falta de dica ao Whisper (`_ouvir_fala`): para a resposta curta, usar a pergunta **da vez**.

## 4. Interface

- `interface/janela.py`: novo widget **`CaixaDeAprovacoes`** (no topo da conversa, acima do campo de texto),
  lista de cards: projeto (colorido), pergunta, detalhe do comando (recolhível), botões. Mostra todas as
  pendentes de todas as linhas; o card da vez tem borda de destaque e a etiqueta "falando com você". Clique em
  Aprovar/Negar chama `controlador.responder_aprovacao(id, ...)`. Cards de linhas fora do foco somem do chat da
  linha em foco (aparecem só na caixa) e vice-versa (o card da linha em foco também aparece na conversa dela,
  como hoje).
- Barra lateral: ícone âmbar piscando na linha esperando; menu "Ver pedido".
- Notificação do sistema (bandeja) quando a janela está recolhida e chega aprovação de qualquer linha:
  reaproveite o mecanismo de aviso existente (`bandeja`).

## 5. Testes

`tests/test_aprovacoes.py` (com `PonteFalsa` que pede permissão no roteiro):
`test_duas_linhas_formam_fila_ordenada`, `test_sim_por_voz_resolve_so_a_da_vez`,
`test_clique_resolve_qualquer_card`, `test_foco_assume_a_vez_se_a_outra_nao_foi_falada`,
`test_pergunta_ja_falada_nao_e_roubada`, `test_tempo_conta_da_vez`, `test_card_na_fila_expira_em_n_minutos`,
`test_parar_nega_todas`, `test_linha_com_aprovacao_nao_e_vitima_de_vaga`,
`test_estado_aprovacao_volta_ao_normal_ao_esvaziar`, `test_sempre_vale_so_na_linha_que_pediu`.
Regressão: `test_controlador.py` e testes de aprovação existentes continuam passando.

## 6. Verificação manual

Pedir a duas linhas ações que exigem permissão (modo `default` de permissões) ao mesmo tempo; responder uma por
voz, outra pelo clique; negar uma e ver a linha explicar; deixar uma expirar.

## 7. Critérios de aceite

- [ ] Nenhuma aprovação some silenciosamente: toda aprovação termina em `AprovacaoResolvida` (aprovada, negada,
      tempo, parar).
- [ ] Impossível aprovar por voz algo de uma linha que não é a da vez.
- [ ] Segurança: nenhuma ferramenta nova é auto-permitida.

## Decisões tomadas (implementado em 30/11/2026)

- **Fila:** `Controlador._aprovacoes` (lista); `_aprovacao` virou propriedade (a primeira = a da vez). O
  `asyncio.Lock` provisório da Fase 1 saiu. `_pedir_permissao` cria a `_Aprovacao` e espera o futuro; quem
  resolve é `_resolver_aprovacao(id, ...)` (por voz só a da vez, por clique qualquer uma, por tempo, ou `parar`).
- **A da vez é dita pelo árbitro** (`Tipo.APROVACAO`, com "No <projeto>:" se houver mais de uma linha aberta).
  O relógio `claude.tempo_aprovacao_s` começa quando ela vira a da vez; quem espera na fila expira em
  `linhas.aprovacao_fila_max_min` (padrão 10 min). Recusa por falta de resposta fala "Como você não respondeu...".
- **Foco na frente:** pergunta da linha em foco passa à frente da primeira só se a fala dela ainda estiver na
  fila da voz (não começou); pergunta já dita nunca é ultrapassada.
- **Sem "aprova tudo" por voz** (decisão de segurança do plano).
- **Interface:** `CaixaDeAprovacoes` em cima da conversa mostra as permissões dos *outros* projetos (a da vez
  marcada "perguntando por voz agora"); as do projeto em foco continuam como cartão na conversa e trocam de
  lugar quando o foco muda (`_abertos` na janela). Evento novo `AprovacaoDaVez`. `ConversaCarregada` sempre
  conta como do foco (é ela que define a conversa na tela).
- **Testes:** `tests/test_aprovacoes.py` e os de janela em `test_janela_linhas.py`.
