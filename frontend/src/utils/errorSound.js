// The audio context that a recording keeps ready (useLongRecordingWarning).
// Made inside the press that started the recording, it may also sound while
// the page is hidden or the phone locked, where a new one may not start.
let ready = null;

export function keepReadyForAlerts(ctx) {
  ready = ctx;
}

// Notes: [frequency, start, duration], in seconds from now.
function play(notes, volume) {
  try {
    const own = !ready || ready.state === 'closed';
    const ctx = own ? new (window.AudioContext || window.webkitAudioContext)() : ready;
    // Suspended when the tab is in the background: resume it.
    if (ctx.state === 'suspended') ctx.resume();
    const now = ctx.currentTime;
    notes.forEach(([frequency, start, duration]) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.value = frequency;
      osc.type = 'square';
      gain.gain.setValueAtTime(volume, now + start);
      gain.gain.exponentialRampToValueAtTime(0.01, now + start + duration);
      osc.start(now + start);
      osc.stop(now + start + duration);
    });
    // Close context after sounds finish
    if (own) setTimeout(() => ctx.close(), 1000);
  } catch (e) {
    // Audio not available - silently ignore
    console.warn('[ErrorSound] Could not play a sound:', e);
  }
}

const DESCENDING = [[660, 0, 0.15], [440, 0.18, 0.15], [330, 0.36, 0.25]];

/**
 * Play an error sound using the Web Audio API.
 * Uses descending tones to create an unmistakable "error" alert.
 * Shared by the recorder (transcription and upload errors) and voice mode
 * (a reply whose audio failed).
 */
export function playErrorSound() {
  play(DESCENDING, 0.15);
}

/**
 * The same, louder: the recording just paused although nobody pressed Pause
 * (a phone call, the screen locked), so the person needs to notice within
 * seconds, not 20 minutes later (#245). Best-effort: during an actual call
 * the OS may not route app audio at all, which is why the caller plays it
 * again when the page returns to the foreground.
 */
export function playInterruptionAlert() {
  play(DESCENDING, 0.25);
}
