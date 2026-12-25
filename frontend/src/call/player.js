// Loore's voice in a live call: plays the parts of a reply one after the
// other without a gap, goes quieter, waits and stops within 50 ms, and knows
// how far it has come. One reply at a time; what arrives for one that was
// silenced is never heard.

// INTRODUCED HEURISTICS.
export const FADE_S = 0.04;
export const QUIET = 0.22; // how loud it is while the person makes a sound
const AHEAD_S = 0.02; // the first sound's start, so that it isn't cut
const SILENT_BELOW = 0.004; // -48 dB: silence at the start of a file
const KEEP_BEFORE_S = 0.03;
// After it was held the voice begins again at the shortest pause between two
// words that it finds this far back: from where the person heard it well.
export const BACK_S = 1.2;
const BACK_LEAST_S = 0.1;
const GAP_S = 0.04;
const TRIES = 3;
const FILE_TIMEOUT_MS = 15000; // a file that hangs would keep Loore silent

// The silence before the first sound of *buffer*, in seconds, less a
// little: speech files begin with up to a third of a second of it.
export function silenceBefore(buffer) {
  const samples = buffer.getChannelData(0);
  const most = Math.min(samples.length, buffer.sampleRate);
  for (let i = 0; i < most; i += 1) {
    if (Math.abs(samples[i]) > SILENT_BELOW) {
      return Math.max(0, i / buffer.sampleRate - KEEP_BEFORE_S);
    }
  }
  return 0;
}

// Where to begin again after the voice was held at *at* (seconds into
// *buffer*): at the quietest moment shortly before.
export function goOnFrom(buffer, at) {
  const samples = buffer.getChannelData(0);
  const size = Math.max(1, Math.round(GAP_S * buffer.sampleRate));
  const last = Math.floor((at - BACK_LEAST_S) * buffer.sampleRate) - size;
  let from = Math.max(0, Math.floor((at - BACK_S) * buffer.sampleRate));
  if (last <= from) return from / buffer.sampleRate;
  let least = Infinity;
  for (let i = from; i <= last; i += Math.ceil(size / 2)) {
    let sum = 0;
    for (let k = i; k < i + size && k < samples.length; k += 1) sum += Math.abs(samples[k]);
    if (sum <= least) {
      least = sum;
      from = i;
    }
  }
  return (from + size / 2) / buffer.sampleRate;
}

const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/**
 *   context              the AudioContext the person's press has unlocked
 *   fetchSound(url)      resolves to the file's ArrayBuffer
 *   onSounding(replyId)  its first sound is out
 *   onHeard(replyId, index)  the part was played to its end (or could not
 *                        be loaded: it is left out)
 */
export function createPlayer({ context, fetchSound, onSounding, onHeard }) {
  const analyser = context.createAnalyser();
  analyser.fftSize = 4096;
  analyser.connect(context.destination);

  let playing = null; // the reply being loaded or played

  const latency = () => context.outputLatency || context.baseLatency || 0;

  const newPlaying = (replyId) => {
    const gain = context.createGain();
    gain.connect(analyser);
    return {
      replyId, gain, parts: [], begun: false, scheduled: 0, endsAt: 0, sources: [], timers: [],
      held: null, // {part, share}: where the voice waits
    };
  };

  const fade = (gain, to) => {
    const at = context.currentTime;
    gain.gain.cancelScheduledValues(at);
    gain.gain.setValueAtTime(gain.gain.value, at);
    gain.gain.linearRampToValueAtTime(to, at + FADE_S);
  };

  const stopSources = (reply) => {
    reply.sources.forEach((source) => {
      source.onended = null;
      try { source.stop(context.currentTime + FADE_S); } catch (e) { /* not started */ }
    });
  };

  const wasHeard = (reply, part, index) => {
    if (playing !== reply || part.heard) return;
    part.heard = true;
    onHeard(reply.replyId, index);
  };

  // Puts one part on the clock, right after the one before it. *from*: the
  // second of the file it goes on at, after it was held.
  const place = (reply, part, index, from = null) => {
    if (part.state === 'failed') {
      part.startsAt = Math.max(reply.endsAt, context.currentTime);
      part.length = 0;
      wasHeard(reply, part, index);
      return;
    }
    const first = !reply.sources.length;
    if (from === null) part.skip = first ? silenceBefore(part.buffer) : 0;
    const skip = from ?? part.skip;
    const source = context.createBufferSource();
    source.buffer = part.buffer;
    source.connect(reply.gain);
    const startsAt = Math.max(reply.endsAt,
      context.currentTime + (first || from !== null ? AHEAD_S : 0));
    // As if it had been played from its beginning without a break.
    part.startsAt = startsAt - (skip - part.skip);
    part.length = part.buffer.duration - part.skip;
    reply.endsAt = part.startsAt + part.length;
    source.onended = () => wasHeard(reply, part, index);
    source.start(startsAt, skip);
    reply.sources.push(source);
    if (first) {
      const ms = (part.startsAt - context.currentTime + latency()) * 1000;
      reply.timers.push(setTimeout(() => {
        if (playing === reply) onSounding(reply.replyId);
      }, ms));
    }
  };

  // The parts that are ready, in their order.
  const schedule = (reply) => {
    if (playing !== reply || !reply.begun || reply.held) return;
    for (let part = reply.parts[reply.scheduled];
      part && part.state !== 'loading'; part = reply.parts[reply.scheduled]) {
      reply.scheduled += 1;
      place(reply, part, reply.scheduled - 1);
    }
  };

  const loadPart = async (reply, part, url) => {
    for (let i = 0; i < TRIES && playing === reply; i += 1) {
      try {
        // eslint-disable-next-line no-await-in-loop
        const file = await Promise.race([fetchSound(url), wait(FILE_TIMEOUT_MS)]);
        if (!file) throw new Error('no answer');
        // eslint-disable-next-line no-await-in-loop
        part.buffer = await new Promise((resolve, reject) => {
          // The older form with callbacks: every Safari has it.
          const promise = context.decodeAudioData(file, resolve, reject);
          if (promise && promise.catch) promise.catch(reject);
        });
        part.state = 'ready';
        schedule(reply);
        return;
      } catch (e) {
        if (i < TRIES - 1) await wait(300 * (i + 1)); // eslint-disable-line no-await-in-loop
      }
    }
    if (part.state === 'loading') {
      part.state = 'failed';
      schedule(reply);
    }
  };

  return {
    analyser,
    load({ replyId, index, url }) {
      if (!playing || playing.replyId !== replyId) {
        this.silence();
        playing = newPlaying(replyId);
      }
      if (playing.parts[index]) return;
      const part = { state: 'loading', buffer: null, startsAt: null, length: 0 };
      playing.parts[index] = part;
      loadPart(playing, part, url);
    },
    begin(replyId) {
      if (!playing || playing.replyId !== replyId || playing.begun) return;
      playing.begun = true;
      schedule(playing);
    },
    quieter() { if (playing) fade(playing.gain, QUIET); },
    // The voice waits where it is, until it is louder again.
    hold() {
      const reply = playing;
      const held = this.position();
      if (!reply || reply.held || !held) return;
      reply.held = held;
      fade(reply.gain, 0);
      stopSources(reply);
      reply.endsAt = context.currentTime;
    },
    louder() {
      const reply = playing;
      if (!reply) return;
      if (!reply.held) {
        fade(reply.gain, 1);
        return;
      }
      const { part: index, share } = reply.held;
      const part = reply.parts[index];
      reply.held = null;
      // The stopped sources end with the old gain.
      const old = reply.gain;
      reply.gain = context.createGain();
      reply.gain.connect(analyser);
      setTimeout(() => {
        try { old.disconnect(); } catch (e) { /* already apart */ }
      }, FADE_S * 1000 + 100);
      reply.endsAt = 0;
      reply.scheduled = index + 1;
      reply.parts.slice(index + 1).forEach((p) => { p.startsAt = null; });
      if (part.buffer && share < 1) {
        place(reply, part, index, goOnFrom(part.buffer, part.skip + share * part.length));
      } else {
        wasHeard(reply, part, index);
      }
      schedule(reply);
    },
    silence() {
      const reply = playing;
      playing = null;
      if (!reply) return;
      reply.timers.forEach(clearTimeout);
      fade(reply.gain, 0);
      stopSources(reply);
      setTimeout(() => {
        try { reply.gain.disconnect(); } catch (e) { /* already apart */ }
      }, FADE_S * 1000 + 100);
    },
    // How far the voice has come: {part, share of it}, null when nothing
    // of a reply was heard yet.
    position() {
      if (!playing || !playing.begun) return null;
      if (playing.held) return playing.held;
      const at = context.currentTime - latency();
      let found = null;
      playing.parts.forEach((part, index) => {
        if (part.startsAt === null || part.startsAt > at) return;
        const share = part.length ? (at - part.startsAt) / part.length : 1;
        found = { part: index, share: Math.max(0, Math.min(1, share)) };
      });
      return found;
    },
    // Whether its sound is in the room now (and shortly after).
    isSounding() {
      return !!playing && playing.sources.length > 0
        && context.currentTime - latency() < playing.endsAt + 0.3;
    },
    close() {
      this.silence();
      try { analyser.disconnect(); } catch (e) { /* already apart */ }
    },
  };
}
