// O servidor MCP de verdade, conversando com um Spotify falso: confere a fiação do "espera o Spotify abrir".
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';

const aqui = dirname(fileURLToPath(import.meta.url));

async function conectar({ apareceEm, espera }) {
  const casa = mkdtempSync(join(tmpdir(), 'spotify-teste-'));
  mkdirSync(join(casa, '.hercules-spotify'));
  writeFileSync(
    join(casa, '.hercules-spotify', 'tokens.json'),
    JSON.stringify({ access_token: 'x', refresh_token: 'y', expires_at: Date.now() + 3_600_000 }),
  );
  writeFileSync(join(casa, '.hercules-spotify', 'config.json'), JSON.stringify({ clientId: 'teste' }));
  const log = join(casa, 'requisicoes.log');
  const transporte = new StdioClientTransport({
    command: process.execPath,
    args: ['--import', pathToFileURL(join(aqui, 'spotify_falso.mjs')).href, join(aqui, 'server.mjs')],
    env: {
      ...process.env, USERPROFILE: casa, HOME: casa, FAKE_LOG: log, FAKE_APARECE_MS: String(apareceEm),
      SPOTIFY_ESPERA_MS: String(espera), SPOTIFY_NAO_ABRIR: '1',
    },
  });
  const cliente = new Client({ name: 'teste', version: '1' });
  await cliente.connect(transporte);
  const requisicoes = () => (readFileSync(log, 'utf8').trim().split('\n'));
  return { cliente, requisicoes };
}

const texto = (r) => r.content.map((c) => c.text).join('\n');

test('Spotify demora a aparecer: espera, transfere e repete o comando no dispositivo certo', { timeout: 30_000 }, async () => {
  const { cliente, requisicoes } = await conectar({ apareceEm: 3000, espera: 15_000 });
  try {
    const r = await cliente.callTool({ name: 'spotify_resume', arguments: {} });
    assert.ok(!r.isError, texto(r));
    assert.equal(texto(r), 'Retomado.');
    const linhas = requisicoes();
    assert.equal(linhas[0], 'PUT /me/player/play'); // tentou, deu "sem dispositivo ativo"
    assert.ok(linhas.filter((l) => l === 'GET /me/player/devices').length >= 2, 'esperou o dispositivo aparecer (vários consultas)');
    assert.ok(linhas.includes('PUT /me/player'), 'transferiu a reprodução');
    assert.equal(linhas.at(-1), 'PUT /me/player/play?device_id=pc'); // e repetiu o comando nele
  } finally {
    await cliente.close();
  }
});

test('o caso de uma música de verdade: busca, e toca depois de esperar o Spotify abrir', { timeout: 30_000 }, async () => {
  const { cliente, requisicoes } = await conectar({ apareceEm: 2500, espera: 15_000 });
  try {
    const r = await cliente.callTool({ name: 'spotify_play', arguments: { query: 'CLT', type: 'playlist' } });
    assert.ok(!r.isError, texto(r));
    assert.match(texto(r), /Tocando/);
    assert.ok(requisicoes().some((l) => l.startsWith('PUT /me/player/play?device_id=pc')));
  } finally {
    await cliente.close();
  }
});

test('se o Spotify nunca aparece, o erro diz quanto esperou e o que fazer', { timeout: 30_000 }, async () => {
  const { cliente } = await conectar({ apareceEm: 999_999, espera: 3000 });
  try {
    const r = await cliente.callTool({ name: 'spotify_resume', arguments: {} });
    assert.ok(r.isError);
    assert.match(texto(r), /não apareceu como dispositivo em 3 s/);
    assert.match(texto(r), /aba do Spotify/);
  } finally {
    await cliente.close();
  }
});

test('spotify_devices mostra quem está disponível', { timeout: 30_000 }, async () => {
  const { cliente } = await conectar({ apareceEm: 0, espera: 3000 });
  try {
    assert.match(texto(await cliente.callTool({ name: 'spotify_devices', arguments: {} })), /PC \(Computer\)/);
  } finally {
    await cliente.close();
  }
});

test('já com dispositivo ativo, nada de esperar', { timeout: 30_000 }, async () => {
  const { cliente, requisicoes } = await conectar({ apareceEm: 0, espera: 3000 });
  try {
    await cliente.callTool({ name: 'spotify_resume', arguments: {} }); // 1ª vez: transfere
    const antes = requisicoes().length;
    const r = await cliente.callTool({ name: 'spotify_pause', arguments: {} });
    assert.equal(texto(r), 'Pausado.');
    assert.deepEqual(requisicoes().slice(antes), ['PUT /me/player/pause']); // direto, sem consultar dispositivos
  } finally {
    await cliente.close();
  }
});
