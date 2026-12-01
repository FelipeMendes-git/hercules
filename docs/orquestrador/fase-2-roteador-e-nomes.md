# Fase 2 — Roteador e acerto de nomes

Pré-requisitos: Fase 1 pronta. Leia `00-visao-geral.md`.

## Entrega observável

- Dizer "no projeto Kreux, arruma o login" (ou só "no Kreux, ...") leva o pedido à linha do Kreux sem tocar no
  foco e sem o prefixo.
- Falar de um assunto próprio de um projeto, sem dizer o nome, leva ao projeto certo.
- **"Creus" vira Kreux**: nomes mal transcritos casam pelo **som**, o Whisper recebe os nomes dos projetos como
  dica, o pedido segue ao Claude já com a grafia correta, e grafias confirmadas pelo usuário viram apelidos
  automaticamente.
- Quando o app não tem certeza, **pergunta** ("É o Kreux?") em vez de chutar; sem pista nenhuma, vai para o foco
  (ou para a linha geral, conforme a config).
- Pedidos de música/volume continuam resolvidos antes de tudo, sem passar pelo roteador.

## 1. `foneticas.py` (novo) — comparar nomes pelo som, em português

```python
def chave_fonetica(texto: str) -> list[str]:
    """Devolve até 3 variantes fonéticas do texto (lista, porque 'x' é ambíguo)."""
def similaridade_fonetica(falado: str, nome: str) -> float:   # 0..1
    """Maior similaridade entre as variantes de `falado` e as de `nome` (usa ativacao.similaridade)."""
```

Regras (aplicar depois de minúsculas e sem acento, `ativacao.normalizar`):

| Regra | Exemplo |
| --- | --- |
| `ch`, `sh` → `X` | chuva ≈ xuva |
| `qu`+e/i → `K`; `c`+a/o/u → `K`; `c`+e/i → `S`; `ç` → `S`; `k` → `K` | creus ≈ kreus |
| `ss`, `sc`+e/i, `xc`+e/i → `S`; `z` → `S` (final e entre vogais) | |
| `gu`+e/i → `G`; `g`+e/i → `J`; `j` → `J` | |
| `ph` → `F`; `h` inicial/mudo → apaga; `y` → `I`; `w` → `U` | |
| `nh`, `lh` mantidos; `rr` → `R`; letras dobradas colapsam | |
| vogal final átona: `o` ≈ `u`, `e` ≈ `i`; `s` final opcional | |
| `x`: gera **variantes**: (a) `X` (som de ch), (b) `KS`, (c) `S` — a (c) vale no fim de palavra e depois de `eu/ei/ai/ou` | kreux → kreus/kreks/kreux |
| `eu` ≈ `eus` ≈ `eux` no fim de palavra | |

Compare **sem espaços** também (para "em bala" ≈ "embala", "crew x" ≈ "kreux"). O limiar padrão é
`linhas.similaridade_nome_minima = 0.72`. Casos de teste obrigatórios (`tests/test_foneticas.py`):

| Falado | Nome | Esperado |
| --- | --- | --- |
| Creus, Cruz?, Crews, Kreus | Kreux | casam (≥ 0.72) |
| Enbala, em bala, embala | Enbala | casam |
| Hercules, Hércules, Erkules | Hércules | casam |
| Kreux | Enbala / Hércules | **não** casam |
| segundo cérebro, segundo cerebro | Segundo Cérebro | casam |

## 2. `vocabulario.py` (novo) — inferir projeto pelo assunto

```python
class Vocabulario:
    def __init__(self, pasta_cache: Path): ...
    def atualizar(self, projeto) -> None          # lê arquivos baratos, com cache por mtime
    def pontuar(self, texto: str, projeto) -> float
    def registrar_pedido(self, projeto, texto) -> None   # pedidos recentes viram palavras da linha
```

Fonte por projeto (leitura rápida, nada de abrir arquivos grandes, tudo limitado e ignorando
`node_modules`, `.git`, `.venv`, `dist`, `build`, `__pycache__`):
nome e apelidos; nomes de arquivos e pastas até profundidade 2; título e as primeiras 40 linhas do
`README*`; `name`/`description` de `package.json` e `pyproject.toml`; nome do remote git (`.git/config`);
palavras dos **últimos 20 pedidos** roteados para a linha (guardados em `estado.json`, ver §6).
Pontuação: tokens (sem acento, minúsculos, sem stopwords pt) em comum, ponderados por raridade (IDF simples
sobre os projetos conhecidos: termo que aparece em todos vale ~0). Cache em `dados/vocabulario.json`.
Construção **preguiçosa e fora do loop** (`run_in_executor`); falha de leitura nunca derruba o roteamento.

## 3. `roteador.py` (novo) — a decisão

```python
@dataclass
class Decisao:
    projeto: Projeto | None
    texto: str                 # pedido já limpo (sem "no projeto X") e com a grafia corrigida
    motivo: str                # "nome_dito" | "citado" | "assunto" | "foco" | "geral" | "duvida"
    confianca: float           # 0..1
    candidatos: list[tuple[Projeto, float]]

class Roteador:
    def __init__(self, projetos, vocabulario, aprendidas, cfg_linhas): ...
    def rotear(self, texto: str, foco: Projeto | None, geral: Projeto) -> Decisao
```

Ordem (para no primeiro que tiver confiança suficiente):

1. **Marcador explícito** no começo: `no|na|do|da|para o|para a|pro|sobre o|sobre a|projeto|lá no|volta pro`
   (+ opcional `projeto|app|repositório`) seguido de 1–3 palavras. Compara com `similaridade_fonetica` contra
   nome + apelidos + grafias aprendidas. Casou ≥ limiar → `nome_dito`, remove o marcador e o nome.
2. **Citação em qualquer lugar** (n-gramas de 1–3 palavras do texto): casou com **margem** sobre o 2º melhor
   (≥ 0.08) → `citado`; **troca a grafia falada pela canônica no texto** ("o creus está quebrando" → "o Kreux
   está quebrando"), mas não remove a frase.
3. **Assunto** (`cfg.rotear_por_assunto`): `Vocabulario.pontuar` por projeto; vale se o melhor passa de um
   mínimo e tem **margem** sobre o 2º. → `assunto`.
4. **Sem pista**: `cfg.sem_pista` → `foco` ou `geral`.
5. **Dúvida**: se o melhor candidato ficou entre o limiar-0.12 e o limiar, ou a margem foi pequena entre dois
   projetos → `Decisao(projeto=None, motivo="duvida", candidatos=...)`; o controlador pergunta (§4).

Casos especiais:
- Texto só com o nome do projeto ("Kreux.") → `texto=""`, só muda o foco.
- Frases de continuação curtas ("sim", "continua", "e agora?") nunca são roteadas por assunto: vão ao foco.
- Se houver **aprovação pendente** ou o foco tiver um pedido **em rascunho de junção** (`_pode_juntar`),
  o pedido segue ao foco sem roteamento por assunto (evita separar um complemento do pedido original).
- Projeto "Área livre" só é alvo quando citado, quando `sem_pista="geral"` ou quando nada mais casa e o foco é
  a Área livre.

## 4. Integração no controlador

- Apague `_prefixo_de_projeto` da Fase 1; `_enviar_rascunho` e `_comando(origem="teclado")` chamam
  `self._rotear(texto)` → `Decisao`.
- `motivo` ∈ {nome_dito, citado, assunto}: manda para `decisao.projeto` com `decisao.texto`; se o alvo não for
  o foco, **o foco não muda** (a menos que o texto fosse só o nome: aí foca). Emite `FalaUsuario(texto,
  linha=alvo.chave)` e um `Aviso` curto discreto "→ Kreux" quando o alvo não é o foco.
- `motivo == "duvida"` e `cfg.perguntar_quando_duvida`: **pergunta pela voz** "É o Kreux?" (candidato nº 1),
  com a mesma máquina de sim/não da aprovação (use `ativacao.interpretar_resposta`; estado `APROVACAO` com
  detalhe "Para qual projeto?"). Resposta "sim" → envia ao candidato e **aprende a grafia**; "não" → se houver
  2º candidato pergunta por ele, senão envia ao foco; sem resposta em 8 s → foco. Não bloqueia as outras
  linhas nem a fala delas (use a fila de fala; a pergunta é item de prioridade alta quando a Fase 3 chegar; antes
  disso, `_falar` direto).
- **Aprender grafias** (`aprender_grafias`): quando a rota foi confirmada (sim à pergunta) **ou** quando o
  usuário corrige ("não, é o Kreux" → roteado por `nome_dito` logo depois de uma rota recusada), grave a grafia
  ouvida como apelido em `Estado.apelidos_aprendidos[chave_projeto]` (lista, sem duplicar, máx. 12). O
  Roteador as soma ao `cfg.projetos.lista[*].apelidos` e `achar_projeto` passa a considerá-las também.
- **Dica ao Whisper**: `_dica()` hoje só leva o nome do projeto atual. Passe a incluir os nomes e as grafias
  corretas de **todos** os projetos conhecidos (limite ~12 nomes, prioridade: foco, linhas abertas, mais
  usados), e use as mesmas para `initial_prompt`/`hotwords` do `Reconhecedor` (confira como `transcrever(..., dica,
  palavras)` os usa em `reconhecimento.py`; palavras de projeto vão em `palavras` quando o recurso existir, e na
  `dica` caso contrário).
- O resultado do roteamento é registrado em `Vocabulario.registrar_pedido(projeto, texto)` e em `estado.json`
  (`ultimos_pedidos[chave] = [...]`, últimos 20, sem texto sensível além do próprio pedido).
- **Ferramentas do agente** (`trocar_projeto`/`enviar_para_projeto`): passam a usar o mesmo `achar_projeto`
  com fonética + aprendidas (uma única função `resolver_projeto(texto) -> Projeto | None` no controlador).
- `ativacao.achar_projeto`: adicionar `fonetica=True` e `aprendidas=` opcionais, sem quebrar as chamadas
  existentes; os testes de `test_ativacao.py` (se existirem) continuam passando.

## 5. Interface

- Aba **Linhas**: `rotear_por_assunto`, `perguntar_quando_duvida`, `sem_pista` ("Última linha usada" /
  "Linha geral"), `similaridade_nome_minima` (slider 0,6–0,9), `aprender_grafias`.
- Aba **Projetos**: por projeto, campo **"Como eu falo este nome"** (apelidos, já existe `Projeto.apelidos`;
  exibir) + lista **"Grafias aprendidas"** (somente leitura, botão remover por item, botão "Limpar tudo").
- Barra lateral: ao rotear para uma linha que não é o foco, um breve destaque (pulso) no projeto.

## 6. Persistência (`estado.py`)

`Estado` ganha `apelidos_aprendidos(caminho) -> list[str]`, `aprender_apelido(caminho, grafia)`,
`esquecer_apelido(caminho, grafia)`, `ultimos_pedidos(caminho)`, `guardar_pedido(caminho, texto)`; dados em
`estado.json` nas chaves `apelidos` e `pedidos` (default `{}`; ler arquivos antigos sem elas).

## 7. Testes

- `tests/test_foneticas.py`: tabela de §1 + propriedades (simétrica; idêntico = 1.0; vazio = 0).
- `tests/test_roteador.py` (puro, sem asyncio):
  `test_marcador_explicito_remove_prefixo`, `test_citacao_no_meio_corrige_grafia`,
  `test_creus_vira_kreux`, `test_assunto_escolhe_projeto_com_margem`,
  `test_assunto_sem_margem_vira_duvida`, `test_sem_pista_vai_ao_foco_ou_geral`,
  `test_so_o_nome_muda_o_foco`, `test_continuacao_curta_nunca_roteia_por_assunto`,
  `test_aprendidas_somam_aos_apelidos`, `test_nao_roteia_para_area_livre_sem_citar`.
- `tests/test_vocabulario.py`: monta pastas temporárias com README/package.json; cache por mtime; ignora
  `node_modules`.
- `tests/test_roteamento_controlador.py` (com `PonteFalsa`): pedido citando "creus" chega à linha do Kreux com o
  texto corrigido; dúvida pergunta; "sim" envia e grava a grafia; "não" cai no foco; música não passa pelo
  roteador.
- `tests/test_estado.py`: arquivo antigo sem as chaves novas carrega.

## 8. Verificação manual

Cadastrar um projeto de nome incomum; falar "Hércules, no Creus, lista os arquivos" e variações sem o marcador;
conferir o pedido que chega ao Claude (aparece no chat da linha) com a grafia certa, e a dúvida por voz quando
dois projetos têm assuntos parecidos.

## 9. Critérios de aceite

- [ ] Todos os casos de §1 e §7 passam.
- [ ] Nenhuma chamada ao Claude/LLM no roteamento (custo zero).
- [ ] Roteamento roda em < 20 ms por pedido com 30 projetos (teste de desempenho simples com `time.perf_counter`).
- [ ] Tela de projetos mostra e permite apagar grafias aprendidas.

## 10. Opcional (só se sobrar tempo, atrás de flag desligada `linhas.roteador_ia = false`)

Desempate por modelo pequeno quando houver dúvida entre candidatos: uma chamada `query()` única com Haiku,
prompt de uma linha com os nomes e o pedido, resposta = um nome. Não é caminho principal; nunca chamar quando o
determinístico decidiu.

## Decisões tomadas (implementado em 30/11/2026)

- **Marcadores em qualquer posição:** `roteador.py` procura "no projeto X", "no X", "do X", "para o X"... no começo
  (`nome_dito`, tira a citação) **ou no meio** (`citado`, só troca "creus" por "Kreux" e mantém a frase). Também
  vale o nome logo no começo seguido de vírgula ("Kreux, arruma...") com semelhança ≥ limiar + 0,08, e o pedido
  que é só o nome ("Kreux.") → só muda o foco.
- **Assunto:** `vocabulario.py` mantém o vocabulário em memória (sem arquivo de cache em disco: ler 2 níveis de
  pastas é barato); é preenchido em segundo plano (`_preparar_vocabulario`, `run_in_executor`) e pelos últimos
  20 pedidos de cada projeto (guardados em `estado.json`). Nota mínima 1,0 (uma palavra que só existe num
  projeto basta) e o melhor precisa ser 1,35× o segundo; senão vira dúvida ou foco. Palavras comuns demais
  (lista de stopwords) e continuações curtas ("sim", "continua") nunca roteiam por assunto.
- **Dúvida:** pergunta por voz "É o X?" (`_RotaPendente`, estado `APROVACAO` na bolinha). "Sim" envia e aprende a
  grafia em `estado.json`; "não" tenta o próximo candidato, ou a linha em foco; falar outra coisa ou 25 s sem
  resposta manda o pedido à linha em foco; a palavra de parar cancela.
- **Dica ao Whisper:** `_dica()` leva até 12 nomes de projetos (abertos primeiro). Não mexi em `reconhecimento.py`.
- **`achar_projeto`** (usado pelas ferramentas do Claude) ganhou comparação fonética e as grafias aprendidas.
- **Interface:** aba "Linhas" ganhou as opções de roteamento e a tabela "Como eu falo o nome de cada projeto"
  (grafias extras editáveis → `projetos.lista[*].apelidos`; aprendidas só leitura, com botão para esquecer).
- **Não feito:** roteador por IA (opcional do plano, desligado/ausente).
- **Testes:** `test_foneticas.py`, `test_roteador.py`, `test_roteamento_controlador.py` e o da tabela em
  `test_interface_linhas.py`.
