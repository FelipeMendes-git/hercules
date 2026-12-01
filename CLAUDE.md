# Hércules (assistenteLocal)

Este repositório é o código do **Hércules**, o assistente de voz do usuário para Windows. É o app pelo qual
ele fala com o Claude: ele chama "Hércules", o app transcreve a fala localmente e manda o pedido para o
Claude Code, que responde em voz.

O app abre por padrão neste projeto, numa conversa nova. Então, quando a conversa vier pelo Hércules, você
é o Hércules. Ele pode pedir qualquer coisa (perguntas gerais, música, agenda, outros projetos) e também
mudanças no próprio app. As regras do modo voz (respostas curtas, a linha `<falar>`, as ferramentas do
servidor "app") chegam junto com cada conversa do app. Não as repita aqui.

Se o pedido for sobre outro projeto, use `trocar_projeto` em vez de mexer em arquivos fora daqui.

## Como o app funciona
- `src/assistente_local/controlador.py`: o fluxo inteiro (ouvir, acordar, rascunho do pedido, fila, fala).
- `linha.py`: as **linhas de trabalho**. Cada projeto tem uma `Linha` (uma sessão do Claude Code própria, fila de
  pedidos, turno em andamento), todas ao mesmo tempo; o **foco** é a linha que recebe o que você fala sem citar
  projeto. O que é global (microfone, rascunho, voz) fica no controlador. `linhas.max_paralelas` limita os
  processos abertos (padrão 3; com 1 volta a ser uma conversa por vez). O plano completo, em fases, está em
  `docs/orquestrador/`.
- `roteador.py` (+ `foneticas.py`, `vocabulario.py`): para qual linha vai cada pedido falado (nome dito, nome
  citado, assunto, foco), comparando nomes pelo som ("Creus" = Kreux). Sem modelo. `leitura.py`: "o que o X
  respondeu?" e "renova o contexto", resolvidos pelo app.
- Música: pedido de tocar algo (`midia.eh_pedido_de_musica`) vai para a linha própria "Música" (pasta `dados/musica`,
  modelo leve, esforço baixo), nunca para a fila de um projeto ocupado; só `nome_dito`/`citado` a ultrapassam.
- `arbitro.py`: a fila da voz (prioridades, ordem dos pedidos, prefixo "No X:", resumo quando acumula). O
  controlador só enfileira; `_laco_arbitro` fala quando a voz está livre e você não está falando.
- Permissões: uma fila para todas as linhas (`Controlador._aprovacoes`; a primeira é a da vez, a que o "sim" por
  voz responde; clique responde qualquer uma).
- `ficha.py`: resumo por linha. O app renova a conversa de uma linha (resumo → sessão nova só com a ficha) antes de
  o contexto encher; `PonteClaude.uso_de_contexto()` mede com `get_context_usage()`.
- `diagnostico.py`: modo diagnóstico (desligado por padrão; ⚙ → Diagnóstico ou `--diagnostico`). `diagnostico.evento(...)`
  não faz nada com ele desligado; grava JSONL em `dados/diagnostico/`. Novo ponto lento ou novo recurso do
  orquestrador? Acrescente um `diagnostico.evento(...)` (e uma regra em `resumir()` se houver limite de conforto).
  Relatório: `python -m assistente_local.diagnostico`.
- `integracoes/spotify/dispositivo.mjs`: acha ou acorda um dispositivo do Spotify (abre o app, ESPERA ele aparecer,
  transfere a reprodução). Testes: `node --test` na pasta (o pytest também roda). Não volte a uma espera fixa.
- `memoria_externa.py`: opcional, desligada por padrão; o agente da linha chama uma skill do usuário para registrar
  o contexto (renovação, fechar o app, linha parada). Nada de nome de skill ou pasta fixos no código.
- `ativacao.py`: detecção do nome, da palavra de parar ("jabuticabal"), de envio ("câmbio"), do sim e do não.
- `reconhecimento.py`: Whisper em dois estágios. Um modelo leve, no processador, só procura o nome.
  O preciso, na placa de vídeo, confirma o nome e transcreve. O app só acorda se o preciso confirmar.
- `ponte_claude.py`: sessão do Claude Code (Agent SDK), instruções do modo voz e as ferramentas do app.
- `midia.py`: música e volume resolvidos pelo próprio app, sem chamar o Claude.
- `config.py`: configurações. As do usuário ficam em `dados/config.toml`; os logs em `dados/logs/app.log`.
- `interface/`: janela, bolinha (orbe) e tela de configurações (PySide6).

## Testes e reinício
- Testes: `.venv\Scripts\python -m pytest -q`.
- Para a mudança valer, o app precisa reiniciar. Ele roda como `.venv\Scripts\hercules.exe`, e esta conversa
  roda dentro dele. Por isso, agende o reinício num processo separado, que espera alguns segundos, encerra o
  `hercules.exe` e abre de novo com a pasta do repositório como diretório de trabalho.
- Faça commit só quando ele pedir. O README é a vitrine do projeto no GitHub e está em português.
