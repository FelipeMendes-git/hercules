// Só para os testes: troca o fetch por um "Spotify" falso (variáveis FAKE_APARECE_MS e FAKE_LOG).
// Uso: node --import ./spotify_falso.mjs server.mjs
import { appendFileSync } from 'node:fs';

const inicio = Date.now();
const apareceEm = Number(process.env.FAKE_APARECE_MS ?? 0);
const log = process.env.FAKE_LOG;
let ativo = false;

const resposta = (status, corpo) =>
  new Response(corpo === undefined ? null : JSON.stringify(corpo), { status, headers: { 'Content-Type': 'application/json' } });

globalThis.fetch = async (url, opcoes = {}) => {
  const u = new URL(url);
  const metodo = opcoes.method || 'GET';
  const caminho = u.pathname.replace('/v1', '');
  const aparecendo = Date.now() - inicio >= apareceEm;
  if (log) appendFileSync(log, `${metodo} ${caminho}${u.search}\n`);
  if (caminho === '/me/player/devices') {
    return resposta(200, { devices: aparecendo ? [{ id: 'pc', name: 'PC', type: 'Computer', is_active: ativo }] : [] });
  }
  if (caminho === '/me/player' && metodo === 'PUT') {
    if (!aparecendo) return resposta(404, { error: { message: 'Device not found' } });
    ativo = true;
    return resposta(204);
  }
  if (caminho === '/search') {
    return resposta(200, {
      tracks: { items: [{ name: 'CLT', uri: 'spotify:track:1', artists: [{ name: 'Fulano' }], album: { name: 'Disco' } }] },
      playlists: { items: [{ name: 'CLT Hits', uri: 'spotify:playlist:1' }] },
    });
  }
  if (caminho.startsWith('/me/player')) {
    const comDispositivo = u.searchParams.get('device_id') === 'pc';
    if (!ativo && !comDispositivo) return resposta(404, { error: { message: 'Player command failed: No active device found' } });
    return resposta(204);
  }
  return resposta(404, { error: { message: `rota desconhecida: ${caminho}` } });
};
