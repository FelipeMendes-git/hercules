# Hércules — regras do projeto

## Spotify

- Antes de usar qualquer ferramenta do Spotify (login, play, now_playing etc.), abrir o app instalado no PC e só depois chamar a API: rodar `Start-Process "spotify:"` no PowerShell, esperar ~8 s e então chamar a ferramenta `spotify_*`. Sem o app aberto, o controle não funciona (ex.: "Nada tocando").
- Se `spotify_queue` (ou outra ferramenta do Spotify) retornar erro de JSON/leitura, não repetir na hora: esperar ~5 s e conferir se a ação deu certo (`now_playing`/busca) antes de tentar de novo, no máximo uma tentativa extra. Em 29/11/2026 a fila deu erro de parse, mas a faixa entrou; repeti 3 vezes e ela ficou duplicada, sem ferramenta para remover.
