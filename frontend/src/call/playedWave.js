// The same line for speech that a player plays from files: Loore's replies on the
// Voice page (PlayedSound.js). The player's sound isn't led through anything,
// since that can silence it (Safari, a locked phone, Bluetooth). The files are
// looked at a second time, and the player only says where it is.
import {
  POINTS, POINT_MS, SILENT, isHigh, peakOf,
} from './wave';

// INTRODUCED HEURISTICS.
const JUMP_S = 0.15; // further from where it should be, the player was moved
const PULL = 0.1; // nearer, the line is led there slowly: a player's time is coarse
const STANDS_MS = 200; // a time that doesn't change for so long: nothing sounds
// Samples a second: enough for the height of a voice, and a long file takes a
// third of the room. Older Safari decodes at no less than the second.
const DECODES_AT = [16000, 44100];

// The highest and the lowest sample of each POINT_MS of a file.
export function pointsOf(samples, sampleRate) {
  const each = (sampleRate * POINT_MS) / 1000;
  const count = Math.ceil(samples.length / each);
  const high = new Float32Array(count);
  const low = new Float32Array(count);
  for (let i = 0; i < count; i += 1) {
    const [from, to] = [Math.floor(i * each), Math.floor((i + 1) * each)];
    high[i] = peakOf(samples, from, to, true);
    low[i] = peakOf(samples, from, to, false);
  }
  return { high, low };
}

// The points of a file that the player plays, too: from the browser's cache
// where it has the file already.
export async function lookAt(url) {
  const answer = await fetch(url, {
    credentials: 'include', cache: 'force-cache', priority: 'low',
  });
  if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
  const file = await answer.arrayBuffer();
  const Context = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  // Nothing sounds in this one.
  let context;
  try { context = new Context(1, 1, DECODES_AT[0]); } catch (e) {
    context = new Context(1, 1, DECODES_AT[1]);
  }
  const sound = await new Promise((resolve, reject) => {
    // The older form with callbacks: every Safari has it.
    const decoding = context.decodeAudioData(file, resolve, reject);
    if (decoding && decoding.catch) decoding.catch(reject);
  });
  return pointsOf(sound.getChannelData(0), sound.sampleRate);
}

/**
 *   whatPlays()     {url, time, rate, isSounding}: the file, the place in it in
 *                   seconds (contexts/AudioContext.js)
 *   pointsFor(url)  pointsOf it, or nothing
 * What CallLine draws, as createWave's: the line is written by what sounds now.
 * So it goes on to rest when nothing does, and at another place in the file it
 * goes on with what is there.
 */
export function createPlayedWave({ whatPlays, pointsFor, clock = () => performance.now() }) {
  const values = new Float32Array(POINTS);
  const valuesAt = new Float64Array(POINTS).fill(-1); // which moment a value is of
  let drawn = null; // up to where the sound was looked at
  let last = null; // {url, time, place, at, movedAt}

  const moment = (time) => Math.floor(time / POINT_MS);

  // Where the player is now, or null while nothing sounds.
  const placeNow = (at) => {
    const {
      url, time, rate, isSounding,
    } = whatPlays();
    const isSame = !!last && last.url === url;
    const movedAt = isSame && last.time === time ? last.movedAt : at;
    let place = time;
    if (isSame && isSounding) {
      const due = last.place + ((at - last.at) / 1000) * rate;
      if (Math.abs(time - due) < JUMP_S) place = due + (time - due) * PULL;
    }
    last = {
      url, time, place, at, movedAt,
    };
    return isSounding && at - movedAt < STANDS_MS ? { url, place, rate } : null;
  };

  const valueOf = ({ high, low }, from, to, highest) => {
    let value = 0;
    for (let i = Math.max(0, from); i <= Math.min(to, high.length - 1); i += 1) {
      value = highest ? Math.max(value, high[i]) : Math.min(value, low[i]);
    }
    return value;
  };

  return {
    clock,
    look() {
      const at = clock();
      const now = moment(at);
      const playing = placeNow(at);
      const points = playing && pointsFor(playing.url);
      const from = Math.max(drawn === null ? now : drawn + 1, now - POINTS + 1);
      for (let i = from; i <= now; i += 1) {
        const slot = i % POINTS;
        values[slot] = 0;
        if (points) {
          // That moment in points of the file; at a faster pace, several.
          const until = (playing.place * 1000) / POINT_MS - (now - i) * playing.rate;
          const to = Math.floor(until);
          const count = Math.max(1, Math.round(playing.rate));
          values[slot] = valueOf(points, to - count + 1, to, isHigh(i));
        }
        valuesAt[slot] = i;
      }
      drawn = now;
      return now;
    },
    at(when) {
      const slot = ((when % POINTS) + POINTS) % POINTS;
      const value = valuesAt[slot] === when ? values[slot] : 0;
      return Math.abs(value) > SILENT ? { who: 'loore', value } : { who: null, value: 0 };
    },
  };
}
