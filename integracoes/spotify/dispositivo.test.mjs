import test from 'node:test';
import assert from 'node:assert/strict';
import { abrirSpotify, comandoParaAbrir, comDispositivo, criarGarantidor, escolher } from './dispositivo.mjs';

// Relógio falso: dormir() só adianta o tempo, então os testes de "esperar 45 s" levam milissegundos.
function mundo({ aparece = null, dispositivo = { id: 'pc', type: 'Computer', is_active: false, name: 'PC' }, falhasNaTransferencia = 0, espera = 45_000 } = {}) {
  const estado = { t: 0, aberturas: 0, listagens: 0, transferencias: [], tentativasDeTransferencia: 0 };
  const garantir = criarGarantidor({
    listar: async () => {
      estado.listagens += 1;
      const pronto = aparece !== null && estado.t >= aparece;
      return pronto ? [dispositivo] : [];
    },
    transferir: async (id) => {
      estado.tentativasDeTransferencia += 1;
      if (estado.tentativasDeTransferencia <= falhasNaTransferencia) throw new Error('Device not found');
      estado.transferencias.push(id);
    },
    abrirApp: () => { estado.aberturas += 1; },
    dormir: async (ms) => { estado.t += ms; },
    agora: () => estado.t,
    espera,
    intervalo: 1500,
  });
  return { estado, garantir };
}

test('já tem dispositivo ativo: não abre nada e não transfere', async () => {
  const { estado, garantir } = mundo({ aparece: 0, dispositivo: { id: 'a', type: 'Computer', is_active: true } });
  const d = await garantir();
  assert.equal(d.id, 'a');
  assert.deepEqual([estado.aberturas, estado.transferencias.length, estado.t], [0, 0, 0]);
});

test('aberto mas parado (sem sessão): transfere a reprodução, sem abrir outra janela', async () => {
  const { estado, garantir } = mundo({ aparece: 0 });
  const d = await garantir();
  assert.equal(d.id, 'pc');
  assert.deepEqual(estado.transferencias, ['pc']);
  assert.equal(estado.aberturas, 0);
});

test('fechado: abre o Spotify UMA vez e espera ele aparecer (mesmo demorando 30 s)', async () => {
  const { estado, garantir } = mundo({ aparece: 30_000 });
  const d = await garantir();
  assert.equal(d.id, 'pc');
  assert.equal(estado.aberturas, 1);
  assert.ok(estado.t >= 30_000 && estado.t < 45_000, `esperou ${estado.t} ms`);
  assert.deepEqual(estado.transferencias, ['pc']);
});

test('o caso que deu errado antes: o Spotify leva 12 s para abrir (a espera fixa era de 8 s)', async () => {
  const { estado, garantir } = mundo({ aparece: 12_000 });
  await garantir();
  assert.equal(estado.aberturas, 1);
  assert.ok(estado.t >= 12_000);
});

test('nunca aparece: erro claro com o tempo esperado, e sem ter transferido nada', async () => {
  const { estado, garantir } = mundo({ aparece: null, espera: 10_000 });
  await assert.rejects(garantir, /não apareceu como dispositivo em 10 s \(abri o app agora\)/);
  assert.equal(estado.aberturas, 1);
  assert.deepEqual(estado.transferencias, []);
  assert.ok(estado.t >= 10_000);
});

test('segunda chamada logo depois não abre outra janela do Spotify', async () => {
  const { estado, garantir } = mundo({ aparece: null, espera: 3_000 });
  await assert.rejects(garantir);
  await assert.rejects(garantir, (e) => !/abri o app agora/.test(e.message));
  assert.equal(estado.aberturas, 1);
});

test('depois de um tempo sem aparecer, uma nova chamada pode abrir de novo', async () => {
  const { estado, garantir } = mundo({ aparece: null, espera: 1_500 });
  await assert.rejects(garantir);
  estado.t += 60_000;
  await assert.rejects(garantir);
  assert.equal(estado.aberturas, 2);
});

test('a transferência falha enquanto o app termina de abrir: tenta de novo e consegue', async () => {
  const { estado, garantir } = mundo({ aparece: 0, falhasNaTransferencia: 2 });
  await garantir();
  assert.equal(estado.tentativasDeTransferencia, 3);
  assert.deepEqual(estado.transferencias, ['pc']);
});

test('a transferência nunca funciona: devolve o erro da última tentativa', async () => {
  const { garantir } = mundo({ aparece: 0, falhasNaTransferencia: 99 });
  await assert.rejects(garantir, /Device not found/);
});

test('qual dispositivo escolher: o ativo, depois um computador, depois o primeiro (e ignora o sem id)', () => {
  const celular = { id: 'c', type: 'Smartphone', is_active: false };
  const pc = { id: 'p', type: 'Computer', is_active: false };
  const ativo = { id: 'a', type: 'Speaker', is_active: true };
  assert.equal(escolher([celular, pc, ativo]).id, 'a');
  assert.equal(escolher([celular, pc]).id, 'p');
  assert.equal(escolher([celular]).id, 'c');
  assert.equal(escolher([{ id: null, type: 'Computer' }]), null);
  assert.equal(escolher([]), null);
  assert.equal(escolher(undefined), null);
});

test('device_id entra no caminho do endpoint, com ? ou &, e sem duplicar', () => {
  assert.equal(comDispositivo('/me/player/play', 'x y'), '/me/player/play?device_id=x%20y');
  assert.equal(comDispositivo('/me/player/volume?volume_percent=30', 'abc'), '/me/player/volume?volume_percent=30&device_id=abc');
  assert.equal(comDispositivo('/me/player/play?device_id=ja', 'outro'), '/me/player/play?device_id=ja');
  assert.equal(comDispositivo('/me/player/play', ''), '/me/player/play');
});

test('abrir o Spotify e URLs funciona nos três sistemas', () => {
  assert.equal(comandoParaAbrir('spotify:', 'win32'), 'start "" "spotify:"');
  assert.equal(comandoParaAbrir('https://x.y/a?b=1&c=2', 'darwin'), 'open "https://x.y/a?b=1&c=2"');
  assert.equal(comandoParaAbrir('https://x.y', 'linux'), 'xdg-open "https://x.y"');
  const chamados = [];
  const falso = (cmd, cb) => { chamados.push(cmd); cb(); };
  abrirSpotify('win32', falso);
  abrirSpotify('darwin', falso);
  abrirSpotify('linux', falso);
  assert.equal(chamados[0], 'start "" "spotify:"');
  assert.equal(chamados[1], 'open "spotify:"');
  assert.match(chamados[2], /^\(spotify .*xdg-open "spotify:"/);
});
