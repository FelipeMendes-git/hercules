# Fase 6 — Memória externa (skill de segundo cérebro)

Pré-requisitos: Fases 1–5. Leia `00-visao-geral.md`.

## O que é

Opção **desligada por padrão** com **nome genérico**: "Memória externa". O usuário informa o nome de uma skill
já configurada (o caso dele é `segundo-cerebro`, que guarda notas num cofre do Obsidian) e, em momentos
definidos, **o próprio agente da linha chama essa skill** para registrar o contexto. O app **não sabe** como o
cofre é organizado: quem decide o destino é a skill. Exemplo real do usuário: projeto com hub no cofre vai
para ele; projeto sem docs gerenciadas pelo segundo cérebro (como o próprio Hércules) cai no global.

O que o app fornece à skill: nome do projeto, caminho da pasta, motivo do registro e o *mínimo para a skill
poder escrever* (a pasta do cofre, §3).

## Entrega observável

- Aba **"Memória externa"**: ligar/desligar, nome da skill (com botão **Verificar** que lista as skills
  encontradas e avisa se o nome não existe), quando registrar, pasta extra permitida, instrução personalizada.
- Com a opção ligada: ao **renovar** uma linha, ao **fechar o app** e (opcional) ao **ficar inativa**, o app
  roda um turno interno silencioso que manda o agente usar a skill. Aparece só um aviso discreto
  ("Kreux registrado na memória externa" / "Hércules: nada novo a registrar").
- A falha do registro **nunca** impede a renovação nem o fechamento do app.
- Dá para pedir por voz a qualquer momento ("registra isso no segundo cérebro"): isso já é uma frase normal à
  linha; a skill dispara sozinha. Nenhum código extra.

## 1. Configuração

`MemoriaExterna` (ver visão geral §5.3): `ligada`, `skill`, `quando` (`"renovar"`, `"fechar_app"`,
`"linha_inativa"`), `pasta_extra`, `instrucao`, `espera_max_s`.

Instrução padrão (editável; `{skill}`, `{projeto}`, `{caminho}`, `{motivo}` substituídos):

```
(Pedido do app, não do usuário.) Use a skill "{skill}" para registrar o contexto desta conversa do projeto
"{projeto}" ({caminho}). Motivo: {motivo}. Siga as regras da própria skill para decidir onde guardar (por
exemplo, projeto com documentação própria ou registro global). Registre só o que for durável e ainda não
estiver registrado. Não faça mais nada além do registro. Responda em uma linha: "registrado: <destino>" ou
"nada a registrar".
```

## 2. `memoria_externa.py` (novo)

```python
@dataclass
class ResultadoRegistro:
    ok: bool; destino: str = ""; nada: bool = False; erro: str = ""

def achar_skills() -> dict[str, Path]
    """Procura SKILL.md em: ~/.claude/skills/*/, ~/.claude/skills/synced/*/*/, <projeto>/.claude/skills/*/,
       e plugins (~/.claude/plugins/**/skills/*/). Chave = campo `name:` do frontmatter (ou nome da pasta)."""
def montar_instrucao(cfg, projeto, caminho, motivo) -> str
def interpretar_resposta(texto) -> ResultadoRegistro      # tolerante: "registrado: X" / "nada a registrar"
async def registrar(linha, cfg_mem, motivo, executar_interno) -> ResultadoRegistro   # com timeout
```

`achar_skills` é usada pelo botão **Verificar**; se a skill não for achada, **avise mas não bloqueie** (pode ser
uma skill de plugin com outro caminho). Leitura de frontmatter simples, sem dependência nova.

## 3. Turno interno e permissões

`PonteClaude.perguntar_interno(texto, permissoes_internas) -> (texto_final, EventoFim)` (já criado na Fase 5
para a ficha): roda como `perguntar`, mas **não** emite `TextoClaude/AcaoClaude/FimResposta` ao chat nem
fala; os eventos viram `EventoInterno` para o log. Conta custo.

Problema: a skill escreve **fora da pasta do projeto** (o cofre). O Claude Code pediria permissão e, num turno
silencioso, o usuário seria surpreendido. Solução em camadas:

1. `ClaudeAgentOptions.add_dirs=[memoria_externa.pasta_extra]` (campo existe no SDK instalado) quando a pasta
   está configurada — só nas linhas, sempre que `ligada`.
2. `_permissao` da ponte ganha o conceito de **turno interno de memória**: durante ele, `Write`, `Edit`,
   `MultiEdit`, `Read`, `Glob`, `Grep` **dentro de `pasta_extra` ou da pasta do projeto** são auto-permitidos.
3. Qualquer outra ferramenta (por exemplo `Bash` para `git add/commit/push` do cofre) **não é auto-permitida**:
   vira um **card de aprovação normal** (Fase 4), identificado como "Memória externa · {projeto}", com o tempo
   de `espera_max_s`. Negado ou expirado → o registro termina com erro e o fluxo (renovar/fechar) segue.
4. Nunca auto-permitir ferramentas de rede nem `Bash`.

## 4. Gatilhos

| `quando` | Onde | Como |
| --- | --- | --- |
| `renovar` | `_renovar_linha` passo 1 (Fase 5) | antes de pedir a ficha e fechar; sessão quente |
| `linha_inativa` | `_manutencao` | ao completar `renovar_inativa_min` (ou `descansar_inativa_min`, o que vier primeiro) **antes** de descansar o processo, só se `alterada_desde_registro` |
| `fechar_app` | `Controlador.encerrar`/`_desligar` | todas as linhas conectadas **com alteração** desde o último registro, em paralelo (no máximo `linhas.max_paralelas` ao mesmo tempo), com **teto global** (`espera_max_s`); ao estourar, pula e segue fechando |

- `alterada_desde_registro`: `ficha.atualizada > ficha.registrada_ate` **e** houve ao menos um turno com
  ferramenta que escreve (`turno_agiu`) ou resposta longa; evita gastar turno à toa. Depois de registrar,
  `ficha.registrada_ate = agora`.
- Fechar o app: hoje `encerrar(timeout=12)` (`console.py:134`, `interface/aplicacao.py:71`) espera 12 s.
  Com memória externa ligada e `fechar_app` ativo, aumentar o timeout para `espera_max_s + 15` **e** mostrar
  na janela/bolinha um estado "Registrando contexto…" com botão **Pular** (cancela e fecha na hora).
- Linhas **descansadas** (sem processo) não são reabertas para registrar: o que não foi registrado fica na
  ficha e será registrado na renovação seguinte. (Reabrir cobraria o contexto inteiro.)
- Sessão em espera do app (`_em_espera`): não registra ao entrar em espera.

## 5. Interface (aba "Memória externa")

- Chave "Ligar memória externa" (desligada). Ao ligar pela primeira vez, caixa de explicação curta: o que faz,
  quando roda, que custa um turno por registro.
- Campo **Skill** + botão **Verificar** (lista as encontradas; mostra ✓ ou "não encontrada, mas posso tentar").
- Checkboxes de **Quando**: "Ao renovar o contexto de uma linha" (marcada), "Ao fechar o app" (marcada),
  "Quando uma linha ficar parada" (desmarcada).
- **Pasta extra permitida** (com seletor de pasta), com dica: "a pasta onde a skill guarda as notas (por
  exemplo, o cofre do Obsidian)".
- **Instrução** (campo avançado, recolhido): texto padrão restaurável.
- Barra lateral: menu da linha "Registrar na memória externa agora" (só se ligada).

## 6. Documentação (única fase em que mexe no README)

README (português): seção curta "Várias conversas ao mesmo tempo" (linhas, foco, fala, aprovações) e
"Memória externa (opcional)". `CLAUDE.md` do repo: parágrafo de arquitetura (linhas, roteador, árbitro,
fichas, memória externa), com os arquivos novos. Atualizar a nota de memória do projeto.

## 7. Testes

`tests/test_memoria_externa.py`: `test_instrucao_substitui_campos`, `test_interpretar_resposta_variacoes`,
`test_achar_skills_em_diretorios_de_teste` (cria árvores temporárias, inclusive `synced/*/nome/SKILL.md`),
`test_desligada_nao_faz_nada`, `test_nada_alterado_nao_gasta_turno`, `test_falha_nao_bloqueia_renovacao`,
`test_timeout_global_ao_fechar`, `test_escrita_na_pasta_extra_e_auto_permitida_mas_bash_nao`,
`test_ferramenta_nao_permitida_vira_card_com_origem_memoria`, `test_gatilhos_respeitam_quando`,
`test_linha_descansada_nao_e_reaberta`, `test_pular_cancela_o_registro`.

## 8. Verificação manual

Ligar com a skill `segundo-cerebro`, `pasta_extra` = pasta do cofre; em duas linhas (um projeto que tem hub no
cofre e o Hércules, que não tem) renovar manualmente e conferir: o primeiro registra no hub do projeto, o
segundo cai no global (decisão da skill, não do app); fechar o app com registro pendente e ver o estado
"Registrando contexto…".

## 9. Critérios de aceite

- [ ] Desligada por padrão; com ela desligada o código de memória não executa nada.
- [ ] Nenhum nome de skill, pasta ou estrutura de cofre é fixo no código (tudo vem da config).
- [ ] O app fecha em tempo razoável mesmo se a skill travar (`espera_max_s`).
- [ ] Nenhuma permissão ampla (`Bash`, rede) é concedida em silêncio.

## Decisões tomadas (implementado em 30/11/2026)

- **Gatilhos:** `renovar` (dentro de `_renovar_linha`, **antes** de pedir a ficha, com a sessão quente),
  `linha_inativa` (em `_descansar_linhas_paradas`, antes de fechar o processo), `fechar_app` (em `_desligar`, só
  linhas conectadas e não pensando, até `max_paralelas` ao mesmo tempo e com teto global `espera_max_s`) e
  `manual` (menu da barra lateral; sempre vale se a opção estiver ligada, e reabre a linha em repouso).
- **Só registra se houve trabalho novo:** `Ficha.alterada` (um turno que mexe em arquivos) e `registrada_ate`.
  Linha em repouso nunca é reaberta pelos gatilhos automáticos (custaria o contexto inteiro).
- **Permissões do registro:** `perguntar_interno(..., pastas_permitidas, skill, rotulo)` liga `_interno`; a
  `_permissao` da ponte libera sem perguntar só `Read/Glob/Grep/LS/Write/Edit/MultiEdit/NotebookEdit` dentro do
  projeto ou da pasta das notas (`realpath`, sem fugir com `..`) e a **própria** skill; `Bash`, rede e o resto
  viram o cartão normal, marcado "[memória externa]" e dito "Para a memória externa: ...". `add_dirs` leva a
  pasta do cofre às sessões (só se a opção estiver ligada). O registro não vira "ponto de desfazer".
- **Falha nunca bloqueia:** erro, demora (`espera_max_s`) ou skill ausente viram um aviso; a renovação e o
  fechamento do app seguem. `Controlador.encerrar()` espera `espera_max_s + 20 s` quando vai registrar ao fechar.
- **Nome genérico na tela:** "Memória externa" (⚙ → Memória externa), com botão Verificar (`achar_skills` procura
  em `~/.claude/skills`, `skills/synced/*/*`, `plugins/**/skills` e `<projeto>/.claude/skills`; não bloqueia se
  não achar).
- **Não feito:** botão "Pular" durante o fechamento (a janela já fechou quando o registro roda; o teto de tempo
  cobre o caso).
- **Documentação:** README (seção "Várias conversas ao mesmo tempo"), `CLAUDE.md` e esta pasta.
- **Testes:** `test_memoria_externa.py` e os da aba/menu em `test_interface_linhas.py`.
