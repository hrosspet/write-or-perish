// The microphone of a live call: asks for it, and hands over its sound in
// frames of 20 ms (24 kHz, 16 bit, mono), made by public/call-microphone.js.

// Without the echo cancellation Loore would hear itself from the
// loudspeaker; noise suppression and gain control bring a quiet voice up
// and a fan down before the voice detector sees them.
const SOUND = {
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
  channelCount: 1,
};

export function microphoneProblem(name) {
  const error = new Error(name);
  error.name = name;
  return error;
}

// Rejects with an error whose name says why, as getUserMedia's do
// (NotAllowedError, NotFoundError, NotReadableError, ...).
export async function askForMicrophone() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw microphoneProblem('NotSupportedError');
  }
  return navigator.mediaDevices.getUserMedia({ audio: SOUND });
}

// The browser, or the person, does not let this page use the microphone.
export const isBlocked = (error) => ['NotAllowedError', 'PermissionDeniedError', 'SecurityError']
  .includes(error && error.name);

// Calls *then* when the person allows the microphone in the browser's
// settings, where the browser says so. Answers how to stop waiting.
export function whenAllowed(then) {
  let status = null;
  let over = false;
  const look = () => { if (!over && status.state === 'granted') then(); };
  try {
    navigator.permissions.query({ name: 'microphone' }).then((found) => {
      status = found;
      if (!over) status.addEventListener('change', look);
    }).catch(() => {});
  } catch (e) { /* this browser doesn't say */ }
  return () => {
    over = true;
    if (status) status.removeEventListener('change', look);
  };
}

const isIOS = () => /iPad|iPhone|iPod/.test(navigator.userAgent)
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

// Why there is no microphone, and what to do. *then*: how it goes on.
export function microphoneText(error, then = 'start the call again') {
  const name = error && error.name;
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError' || name === 'OverconstrainedError') {
    return `No microphone was found. Connect one, then ${then}.`;
  }
  if (name === 'NotReadableError' || name === 'TrackStartError' || name === 'AbortError') {
    return `Another app is using the microphone. Close it, then ${then}.`;
  }
  if (name === 'NotSupportedError') {
    return "This browser can't make calls. Update it, or use a current Chrome, Safari or Firefox.";
  }
  if (/system/i.test((error && error.message) || '')) {
    return "Your computer doesn't let this browser use the microphone. Allow it in the "
      + `system settings, under privacy and microphone, then ${then}.`;
  }
  return isIOS()
    ? "Loore can't hear you: the microphone is blocked for this page. In Safari, tap the "
      + 'button at the left end of the address bar, then Website Settings, and set '
      + `Microphone to Allow. Then ${then}.`
    : "Loore can't hear you: the microphone is blocked for this page. Press the icon at the "
      + `left end of the address bar and set the microphone to Allow. Then ${then}.`;
}

/**
 * Listens to *stream* in the audio context *context*.
 *   onFrame(Int16Array)  each frame of 20 ms
 *   onLost(reason)       the device is gone ('ended': another is needed) or
 *                        another app has it ('muted')
 *   onBack()             it is back after 'muted'
 * Resolves to {mute(on), close()}.
 */
export async function listenTo(context, stream, { onFrame, onLost, onBack }) {
  if (!context.audioWorklet) throw microphoneProblem('NotSupportedError');
  await context.audioWorklet.addModule(`${process.env.PUBLIC_URL || ''}/call-microphone.js`);
  const source = context.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(context, 'call-microphone', {
    numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1,
  });
  // A node that leads nowhere is not run in every browser. Its output is
  // silence: the person never hears themselves.
  node.connect(context.destination);
  node.port.onmessage = (event) => onFrame(event.data);
  source.connect(node);

  const track = stream.getAudioTracks()[0];
  const lost = (event) => onLost(event.type === 'mute' ? 'muted' : 'ended');
  const back = () => onBack();
  if (track) {
    track.addEventListener('ended', lost);
    track.addEventListener('mute', lost);
    track.addEventListener('unmute', back);
  }
  return {
    mute(on) { if (track) track.enabled = !on; },
    close() {
      if (track) {
        track.removeEventListener('ended', lost);
        track.removeEventListener('mute', lost);
        track.removeEventListener('unmute', back);
      }
      node.port.onmessage = null;
      try {
        source.disconnect();
        node.disconnect();
      } catch (e) { /* already apart */ }
      stream.getTracks().forEach((t) => t.stop());
    },
  };
}
