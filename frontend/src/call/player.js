// Loore's voice in a live call: plays the parts of a reply one after the
// other without a gap, goes quieter and stops within 50 ms, and knows how
// far it has come. One reply at a time; what arrives for one that was
// silenced is never heard.

// INTRODUCED HEURISTICS.
export const FADE_S = 0.04;
export const QUIET = 0.22; // how loud it is while the person makes a sound
const AHEAD_S = 0.02; // the first sound's start, so that it isn't cut
const SILENT_BELOW = 0.004; // -48 dB: silence at the start of a file
const KEEP_BEFORE_S = 0.03;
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
    };
  };

  const fade = (gain, to) => {
    const at = context.currentTime;
    gain.gain.cancelScheduledValues(at);
    gain.gain.setValueAtTime(gain.gain.value, at);
    gain.gain.linearRampToValueAtTime(to, at + FADE_S);
  };

  // Puts one part on the clock, right after the one before it.
  const place = (reply, part, index) => {
    if (part.state === 'failed') {
      part.startsAt = Math.max(reply.endsAt, context.currentTime);
      part.length = 0;
      onHeard(reply.replyId, index);
      return;
    }
    const first = !reply.sources.length;
    const skip = first ? silenceBefore(part.buffer) : 0;
    const source = context.createBufferSource();
    source.buffer = part.buffer;
    source.connect(reply.gain);
    part.startsAt = Math.max(reply.endsAt, context.currentTime + (first ? AHEAD_S : 0));
    part.length = part.buffer.duration - skip;
    reply.endsAt = part.startsAt + part.length;
    source.onended = () => { if (playing === reply) onHeard(reply.replyId, index); };
    source.start(part.startsAt, skip);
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
    if (playing !== reply || !reply.begun) return;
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
    louder() { if (playing) fade(playing.gain, 1); },
    silence() {
      const reply = playing;
      playing = null;
      if (!reply) return;
      reply.timers.forEach(clearTimeout);
      fade(reply.gain, 0);
      reply.sources.forEach((source) => {
        source.onended = null;
        try { source.stop(context.currentTime + FADE_S); } catch (e) { /* not started */ }
      });
      setTimeout(() => {
        try { reply.gain.disconnect(); } catch (e) { /* already apart */ }
      }, FADE_S * 1000 + 100);
    },
    // How far the voice has come: {part, share of it}, null when nothing
    // of a reply was heard yet.
    position() {
      if (!playing || !playing.begun) return null;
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
