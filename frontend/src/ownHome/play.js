import api from '../api';

const full = (url) => (url.startsWith('http') ? url
  : `${process.env.REACT_APP_BACKEND_URL}${url}`);

// Plays an entry's own recording in Loore's player, as the speaker icon
// does when there is one (components/SpeakerIcon). Never asks for speech
// to be made: that costs, and a page can't cause costs. False when the
// entry has no recording.
export async function playRecording(id, { loadAudio, loadAudioQueue }) {
  const found = { validateStatus: (s) => s === 200 || s === 404 };
  const { status, data } = await api.get(`/nodes/${id}/audio`, found);
  const about = { title: 'Your recording', id, type: 'node' };
  if (status === 200 && data.original_url) {
    await loadAudio({ url: full(data.original_url), ...about, chapters: [] });
    return true;
  }
  const chunks = await api.get(`/nodes/${id}/audio-chunks`, found);
  const list = chunks.status === 200 ? chunks.data.chunks || [] : [];
  if (!list.length) return false;
  await loadAudioQueue(
    list.map((c) => full(typeof c === 'string' ? c : c.url)), about,
    list.map((c) => (typeof c === 'object' && c.duration != null ? c.duration : null)));
  return true;
}
