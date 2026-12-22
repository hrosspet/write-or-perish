// The line on the call's page is the sound itself: the samples of whoever
// speaks, as they were spoken, newest at the right. This keeps the last
// seconds of it, a point for each 20 ms: by turns the highest and the lowest
// sample of that time, as sound swings. Nothing is drawn here (CallLine.js).

export const POINT_MS = 20;
const POINTS = 1024; // 20 s: more than the widest screen shows

// The highest sample of a stretch, or the lowest, between -1 and 1.
export function peakOf(samples, from, to, highest, scale = 1) {
  let peak = 0;
  for (let i = Math.max(0, from); i < Math.min(to, samples.length); i += 1) {
    if (highest ? samples[i] > peak : samples[i] < peak) peak = samples[i];
  }
  return peak * scale;
}

const isHigh = (moment) => moment % 2 === 0;

export function createWave({ clock = () => performance.now() } = {}) {
  const you = new Float32Array(POINTS);
  const loore = new Float32Array(POINTS);
  const speaks = new Uint8Array(POINTS); // the person's voice, not their room
  const youAt = new Float64Array(POINTS).fill(-1); // which moment a point is of
  const looreAt = new Float64Array(POINTS).fill(-1);
  let youTime = null; // the microphone's own time: frames come in bursts
  let voice = false;
  let drawn = null; // up to where Loore's sound was looked at
  let analyser = null;
  let look = null;

  const moment = (time) => Math.floor(time / POINT_MS);

  return {
    clock,
    listenTo(next) {
      analyser = next;
      look = next ? new Float32Array(next.fftSize) : null;
    },
    // A frame of the microphone (16 bit), *ms* long.
    frame(samples, ms) {
      const now = clock();
      youTime = youTime === null || Math.abs(now - youTime - ms) > 80 ? now : youTime + ms;
      const count = Math.max(1, Math.round(ms / POINT_MS));
      const each = samples.length / count;
      for (let i = 0; i < count; i += 1) {
        const at = moment(youTime) - count + 1 + i;
        const slot = ((at % POINTS) + POINTS) % POINTS;
        you[slot] = peakOf(
          samples, Math.floor(i * each), Math.floor((i + 1) * each), isHigh(at), 1 / 32768,
        );
        speaks[slot] = voice ? 1 : 0;
        youAt[slot] = at;
      }
    },
    // The person's voice began or ended *since* ms ago.
    voice(on, since = 0) {
      voice = on;
      const now = moment(youTime ?? clock());
      for (let at = now; at > now - since / POINT_MS; at -= 1) {
        const slot = ((at % POINTS) + POINTS) % POINTS;
        if (youAt[slot] === at) speaks[slot] = on ? 1 : 0;
      }
    },
    // What Loore's voice did since the last look, from the player.
    look() {
      const now = moment(clock());
      if (analyser && look) {
        const each = (analyser.context.sampleRate * POINT_MS) / 1000;
        const from = Math.max(
          drawn === null ? now : drawn + 1, now - Math.floor(look.length / each) + 1);
        analyser.getFloatTimeDomainData(look);
        for (let at = from; at <= now; at += 1) {
          const end = look.length - (now - at) * each;
          const slot = at % POINTS;
          loore[slot] = peakOf(look, Math.floor(end - each), Math.floor(end), isHigh(at));
          looreAt[slot] = at;
        }
      }
      drawn = now;
      return now;
    },
    // The point of a moment: {who: 'you' | 'loore' | null, value}.
    at(when) {
      const slot = ((when % POINTS) + POINTS) % POINTS;
      if (youAt[slot] === when && speaks[slot]) return { who: 'you', value: you[slot] };
      if (looreAt[slot] === when && Math.abs(loore[slot]) > 0.002) {
        return { who: 'loore', value: loore[slot] };
      }
      return { who: null, value: 0 };
    },
  };
}
