// The press on Record that starts a call. A browser lets a page play sound,
// and an iPhone lets it play sound later on its own, only after a press; so
// the audio context is made inside the press.

// What the page's sound was before the call, and the contexts open now.
let soundWas = null;
const open = new Set();

// The sound of a call, or of a press that led to none, is let go: other
// sound plays again as it did.
export function closeSound(context) {
  if (!context) return;
  context.close().catch(() => {});
  open.delete(context);
  if (open.size || soundWas === null) return;
  try { navigator.audioSession.type = soundWas; } catch (e) { /* it stays as it is */ }
  soundWas = null;
}

export function unlockSound() {
  const Context = window.AudioContext || window.webkitAudioContext;
  if (!Context) return null;
  const context = new Context({ latencyHint: 'interactive' });
  open.add(context);
  try {
    if (context.state === 'suspended') context.resume();
    const source = context.createBufferSource();
    source.buffer = context.createBuffer(1, 1, 22050);
    source.connect(context.destination);
    source.start(0);
    // Safari: the microphone and the loudspeaker in one session, with its
    // echo cancellation, instead of playback that ends at the first record.
    if (navigator.audioSession) {
      if (soundWas === null) soundWas = navigator.audioSession.type || 'auto';
      navigator.audioSession.type = 'play-and-record';
    }
  } catch (e) { /* the context is there; the call tries again */ }
  return context;
}
