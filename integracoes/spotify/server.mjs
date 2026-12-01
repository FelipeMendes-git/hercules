// Servidor MCP do Spotify para o Hércules: login único por PKCE e controle de reprodução pela Web API.
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { z } from 'zod';
import { createServer } from 'node:http';
import { createHash, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { abrir, abrirSpotify, comDispositivo, criarGarantidor, ESPERA_PADRAO_MS } from './dispositivo.mjs';

const REDIRECT = 'http://127.0.0.1:8888/callback';
const SCOPES = 'user-read-playback-state user-modify-playback-state user-read-currently-playing';
const DIR = join(homedir(), '.hercules-spotify');
const FILE = join(DIR, 'tokens.json');
// Client ID (público: PKCE não usa secret): variável de ambiente ou ~/.hercules-spotify/config.json {"clientId": "..."}.
const readJson = (f) => { try { return JSON.parse(readFileSync(f, 'utf8')); } catch { return null; } };
const CLIENT_ID = process.env.SPOTIFY_CLIENT_ID || readJson(join(DIR, 'config.json'))?.clientId || '';

const b64 = (b) => b.toString('base64url');
const load = () => { try { return JSON.parse(readFileSync(FILE, 'utf8')); } catch { return null; } };
const save = (t) => { mkdirSync(DIR, { recursive: true }); writeFileSync(FILE, JSON.stringify(t)); };

async function token(body) {
  const r = await fetch('https://accounts.spotify.com/api/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ client_id: CLIENT_ID, ...body }),
  });
  const j = await r.json();
  if (!r.ok) throw new Error(`Spotify: ${j.error_description || j.error}`);
  return j;
}

async function accessToken() {
  const t = load();
  if (!t) throw new Error('Não logado. Use a ferramenta spotify_login.');
  if (Date.now() < t.expires_at - 30_000) return t.access_token;
  const j = await token({ grant_type: 'refresh_token', refresh_token: t.refresh_token });
  const n = { access_token: j.access_token, refresh_token: j.refresh_token || t.refresh_token, expires_at: Date.now() + j.expires_in * 1000 };
  save(n);
  return n.access_token;
}

// Espera máxima (ms) pelo Spotify aparecer como dispositivo depois de aberto (variável SPOTIFY_ESPERA_MS para mudar).
const ESPERA_MS = Number(process.env.SPOTIFY_ESPERA_MS) || ESPERA_PADRAO_MS;
const garantirDispositivo = criarGarantidor({
  listar: async () => (await api('GET', '/me/player/devices', undefined, { semDispositivo: true }))?.devices ?? [],
  transferir: (id) => api('PUT', '/me/player', { device_ids: [id], play: false }, { semDispositivo: true }),
  abrirApp: () => abrirSpotify(),
  espera: ESPERA_MS,
});

async function api(method, path, body, opcoes = {}) {
  const r = await fetch(`https://api.spotify.com/v1${path}`, {
    method,
    headers: { Authorization: `Bearer ${await accessToken()}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (r.status === 204 || r.status === 202) return null;
  const text = await r.text();
  // Respostas de sucesso (ex.: fila) podem vir com corpo que não é JSON: isso não pode virar erro.
  let j = null;
  try { j = text ? JSON.parse(text) : null; } catch { if (!r.ok) j = { error: { message: text } }; }
  if (!r.ok) {
    const msg = j?.error?.message || r.statusText;
    if (r.status === 404 && /device/i.test(msg) && !opcoes.semDispositivo) {
      // Sem dispositivo ativo. Pode ser o Spotify fechado (abre e ESPERA aparecer: leva de 5 a 30 s, também na aba do
      // navegador) ou aberto e parado (transfere a reprodução para ele). Depois repete o comando nesse dispositivo.
      const dispositivo = await garantirDispositivo();
      return api(method, comDispositivo(path, dispositivo.id), body, { semDispositivo: true });
    }
    if (r.status === 404 && /device/i.test(msg)) throw new Error('Nenhum dispositivo do Spotify disponível: abra o Spotify (app ou navegador) e tente de novo.');
    if (r.status === 403) throw new Error(`Spotify recusou (403): ${msg}. O controle de reprodução exige conta Premium.`);
    throw new Error(`Spotify ${r.status}: ${msg}`);
  }
  return j;
}

function login() {
  return new Promise((resolve, reject) => {
    if (!CLIENT_ID) return reject(new Error('Client ID não configurado (aba Spotify das configurações do Hércules).'));
    const verifier = b64(randomBytes(48));
    const state = b64(randomBytes(8));
    const srv = createServer(async (req, res) => {
      const u = new URL(req.url, REDIRECT);
      if (u.pathname !== '/callback') { res.writeHead(404).end(); return; }
      try {
        if (u.searchParams.get('state') !== state || !u.searchParams.get('code')) throw new Error('Resposta inválida do Spotify.');
        const j = await token({ grant_type: 'authorization_code', code: u.searchParams.get('code'), redirect_uri: REDIRECT, code_verifier: verifier });
        save({ access_token: j.access_token, refresh_token: j.refresh_token, expires_at: Date.now() + j.expires_in * 1000 });
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end('<h2>Spotify conectado. Pode fechar esta aba.</h2>');
        resolve();
      } catch (e) {
        res.writeHead(500).end(String(e.message));
        reject(e);
      } finally {
        srv.close();
      }
    });
    srv.on('error', reject);
    srv.listen(8888, '127.0.0.1', () => {
      const url = 'https://accounts.spotify.com/authorize?' + new URLSearchParams({
        client_id: CLIENT_ID, response_type: 'code', redirect_uri: REDIRECT, scope: SCOPES, state,
        code_challenge_method: 'S256', code_challenge: b64(createHash('sha256').update(verifier).digest()),
      });
      abrir(url);
    });
    setTimeout(() => { srv.close(); reject(new Error('Tempo esgotado esperando a autorização.')); }, 120_000);
  });
}

// Uso pela linha de comando (aba Spotify do app): `node server.mjs login | logout | status`.
const cmd = process.argv[2];
if (cmd) {
  try {
    if (cmd === 'login') { await login(); console.log('Spotify conectado.'); }
    else if (cmd === 'logout') { writeFileSync(FILE, '{}'); console.log('Spotify desconectado.'); }
    else if (cmd === 'status') console.log(!CLIENT_ID ? 'sem-client-id' : load()?.refresh_token ? 'conectado' : 'desconectado');
    else throw new Error(`Comando desconhecido: ${cmd}`);
    process.exit(0);
  } catch (e) {
    console.error(e.message);
    process.exit(1);
  }
}

const ok = (text) => ({ content: [{ type: 'text', text }] });
const fmt = (t) => `${t.name} — ${t.artists.map((a) => a.name).join(', ')} (${t.album.name})`;
const search = async (q, type = 'track') => (await api('GET', `/search?${new URLSearchParams({ q, type, limit: '5' })}`))[`${type}s`].items;

const server = new McpServer({ name: 'hercules-spotify', version: '1.0.0' });

server.registerTool('spotify_login', { description: 'Autoriza a conta do Spotify (abre o navegador; só na primeira vez).' }, async () => { await login(); return ok('Spotify conectado.'); });

server.registerTool('spotify_devices', { description: 'Lista os dispositivos do Spotify (app, navegador, celular) e qual está ativo.' }, async () => {
  const ds = (await api('GET', '/me/player/devices', undefined, { semDispositivo: true }))?.devices ?? [];
  return ok(ds.map((d) => `${d.is_active ? '▶' : ' '} ${d.name} (${d.type})`).join('\n') || 'Nenhum dispositivo: o Spotify está fechado.');
});

server.registerTool('spotify_search', {
  description: 'Busca no Spotify e lista até 5 resultados com URI.',
  inputSchema: { query: z.string(), type: z.enum(['track', 'album', 'artist', 'playlist']).default('track') },
}, async ({ query, type }) => {
  const items = (await search(query, type)).filter(Boolean);
  return ok(items.map((i) => `${type === 'track' ? fmt(i) : i.name} | ${i.uri}`).join('\n') || 'Nada encontrado.');
});

server.registerTool('spotify_play', {
  description: 'Toca algo: informe uma busca (query, melhor faixa) ou uma uri (faixa, álbum, artista ou playlist).',
  inputSchema: { query: z.string().optional(), uri: z.string().optional(), type: z.enum(['track', 'album', 'artist', 'playlist']).default('track') },
}, async ({ query, uri, type }) => {
  let name = uri;
  if (!uri) {
    if (!query) throw new Error('Informe query ou uri.');
    const hit = (await search(query, type)).find(Boolean);
    if (!hit) return ok('Nada encontrado.');
    uri = hit.uri;
    name = type === 'track' ? fmt(hit) : hit.name;
  }
  if (!uri.startsWith('spotify:track:')) { await api('PUT', '/me/player/play', { context_uri: uri }); return ok(`Tocando: ${name}`); }
  // Faixa: "rádio do artista". Toca a playlist "Rádio <artista>", põe a faixa na fila e pula para ela;
  // quando acabar, segue a playlist. Sem rádio encontrada, toca só a faixa.
  // ponytail: a API não tem mais recomendações; a "rádio" é uma playlist pública achada por busca.
  const artist = (await api('GET', `/tracks/${uri.split(':')[2]}`))?.artists?.[0]?.name;
  const radio = artist && (await search(`Rádio ${artist}`, 'playlist')).find((p) => p && /r[aá]dio/i.test(p.name) && p.name.toLowerCase().includes(artist.toLowerCase()));
  if (!radio) { await api('PUT', '/me/player/play', { uris: [uri] }); return ok(`Tocando: ${name} (sem rádio do artista)`); }
  await api('PUT', '/me/player/play', { context_uri: radio.uri });
  await api('POST', `/me/player/queue?uri=${encodeURIComponent(uri)}`);
  await api('POST', '/me/player/next');
  return ok(`Tocando: ${name}`);
});

server.registerTool('spotify_queue', { description: 'Adiciona uma faixa à fila (busca ou uri).', inputSchema: { query: z.string().optional(), uri: z.string().optional() } }, async ({ query, uri }) => {
  let name = uri;
  if (!uri) {
    const hit = query ? (await search(query)).find(Boolean) : null;
    if (!hit) return ok('Nada encontrado.');
    uri = hit.uri;
    name = fmt(hit);
  }
  await api('POST', `/me/player/queue?uri=${encodeURIComponent(uri)}`);
  return ok(`Na fila: ${name}`);
});

for (const [name, method, path, msg] of [
  ['spotify_pause', 'PUT', '/me/player/pause', 'Pausado.'],
  ['spotify_resume', 'PUT', '/me/player/play', 'Retomado.'],
  ['spotify_next', 'POST', '/me/player/next', 'Próxima.'],
  ['spotify_previous', 'POST', '/me/player/previous', 'Anterior.'],
]) server.registerTool(name, { description: msg.replace('.', '') + ' no Spotify.' }, async () => { await api(method, path); return ok(msg); });

server.registerTool('spotify_volume', { description: 'Define o volume (0 a 100).', inputSchema: { percent: z.number().min(0).max(100) } }, async ({ percent }) => {
  await api('PUT', `/me/player/volume?volume_percent=${Math.round(percent)}`);
  return ok(`Volume em ${Math.round(percent)}%.`);
});

server.registerTool('spotify_now_playing', { description: 'Mostra o que está tocando agora.' }, async () => {
  const j = await api('GET', '/me/player/currently-playing');
  return ok(j?.item ? `${j.is_playing ? 'Tocando' : 'Pausado'}: ${fmt(j.item)}` : 'Nada tocando.');
});

await server.connect(new StdioServerTransport());
