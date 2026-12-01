// Achar (e, se preciso, acordar) um dispositivo do Spotify para tocar. Sem dependências: testável com `node --test`.
//
// O erro "Nenhum dispositivo ativo" da Web API tem três causas bem diferentes, e a resposta certa é outra em cada uma:
//   1) o Spotify não está aberto             -> abrir e ESPERAR ele aparecer (leva de 5 a 30 s; a aba do navegador também);
//   2) está aberto, mas parado (sem sessão)  -> transferir a reprodução para ele;
//   3) está aberto e tocando                 -> nada a fazer (nem chega a dar o erro).
import { exec as execPadrao } from 'node:child_process';

export const ESPERA_PADRAO_MS = 45_000; // quanto esperar o Spotify aparecer depois de aberto
export const INTERVALO_MS = 1_500;
const REABRIR_APOS_MS = 20_000; // não abre outra janela se acabou de abrir uma

/** O melhor dispositivo: o que já está ativo; senão um computador (app ou navegador); senão o primeiro. */
export function escolher(dispositivos) {
  const lista = (dispositivos || []).filter((d) => d && d.id);
  return lista.find((d) => d.is_active) || lista.find((d) => /computer/i.test(d.type || '')) || lista[0] || null;
}

/** Acrescenta ?device_id=... (ou &device_id=...) ao caminho de um endpoint de reprodução. */
export function comDispositivo(caminho, id) {
  if (!id || /[?&]device_id=/.test(caminho)) return caminho;
  return `${caminho}${caminho.includes('?') ? '&' : '?'}device_id=${encodeURIComponent(id)}`;
}

/** O comando que abre uma URL (ou "spotify:") com o programa padrão de cada sistema. */
export function comandoParaAbrir(alvo, plataforma = process.platform) {
  if (plataforma === 'win32') return `start "" "${alvo}"`;
  if (plataforma === 'darwin') return `open "${alvo}"`;
  return `xdg-open "${alvo}"`;
}

export function abrir(alvo, plataforma = process.platform, exec = execPadrao) {
  if (process.env.SPOTIFY_NAO_ABRIR === '1') return; // só nos testes: não abrir janelas de verdade
  exec(comandoParaAbrir(alvo, plataforma), () => {}); // se não abrir, o erro vem da espera pelo dispositivo
}

/** O app do Spotify: no Linux tenta o programa `spotify` (deb/snap) antes de cair no esquema spotify:. */
export function abrirSpotify(plataforma = process.platform, exec = execPadrao) {
  if (process.env.SPOTIFY_NAO_ABRIR === '1') return;
  if (plataforma === 'linux') {
    exec('(spotify >/dev/null 2>&1 &) || xdg-open "spotify:" || flatpak run com.spotify.Client', () => {});
    return;
  }
  abrir('spotify:', plataforma, exec);
}

/**
 * Cria a função que garante um dispositivo pronto. Tudo que toca o mundo entra por parâmetro:
 *   listar()      -> [{id, is_active, type, name}]    transferir(id) -> Promise
 *   abrirApp()    -> abre o Spotify                    dormir(ms), agora() -> relógio (falsos nos testes)
 */
export function criarGarantidor({
  listar,
  transferir,
  abrirApp,
  dormir = (ms) => new Promise((ok) => setTimeout(ok, ms)),
  agora = () => Date.now(),
  espera = ESPERA_PADRAO_MS,
  intervalo = INTERVALO_MS,
}) {
  let abertoEm = -Infinity;

  async function transferirComTentativas(id) {
    let ultimo;
    for (let i = 0; i < 4; i += 1) {
      try {
        await transferir(id);
        return;
      } catch (e) {
        ultimo = e; // o app acabou de abrir e ainda não aceita comandos: espera um pouco e tenta de novo
        await dormir(intervalo);
      }
    }
    throw ultimo;
  }

  return async function garantir() {
    let ds = await listar();
    let abriu = false;
    if (!ds.length) {
      if (agora() - abertoEm > REABRIR_APOS_MS) {
        abrirApp();
        abertoEm = agora();
        abriu = true;
      }
      const limite = agora() + espera;
      while (!ds.length && agora() < limite) {
        await dormir(intervalo);
        ds = await listar();
      }
    }
    const escolhido = escolher(ds);
    if (!escolhido) {
      const segundos = Math.round(espera / 1000);
      throw new Error(
        `O Spotify não apareceu como dispositivo em ${segundos} s${abriu ? ' (abri o app agora)' : ''}. ` +
          'Ele pode ainda estar carregando ou pedindo login: confira a janela ou a aba do Spotify e tente de novo.',
      );
    }
    if (!escolhido.is_active) await transferirComTentativas(escolhido.id);
    return escolhido;
  };
}
