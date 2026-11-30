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
