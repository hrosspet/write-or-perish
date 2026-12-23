// Stand-in until the module of the copies is in this branch (contract of
// docs/FIX-COPIES.md, "Bringing one's own entries"): the two functions with
// their answers, which bring nothing.
import api from '../api';

export async function ownSize() {
  return (await api.get('/copy-data/size')).data;
}

export async function bringToCopy({ ticketUrl, signal, onProgress }) {
  const size = await ownSize();
  const res = await fetch(ticketUrl, { method: 'POST', signal });
  if (!res.ok) throw Object.assign(new Error('ticket'), { code: 'ticket' });
  if (onProgress) onProgress({ done: size.entries, total: size.entries });
  return { entries: size.entries, left_behind: 0, recordings_left: size.recordings };
}
