import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import { onPageReturn } from '../utils/pageReturn';
import { somethingRuns } from '../utils/introductions';

export const POLL_MS = 2000;
// Failed polls in a row before the page says that Loore does not answer
// (heuristic, 2026-12-22).
const LOST_AFTER = 3;

/**
 * Everything /introductions shows, from GET /introductions, and what can
 * be done there.
 *
 * While something runs (the lines are written, a search, a message is
 * drafted) the server is asked again every POLL_MS; not in a hidden tab,
 * and at once when the person is back. An answer to a question asked
 * before a change was made here is dropped: it would show the state from
 * before the change.
 *
 * `status`: 'loading' | 'ready' | 'unavailable' (404: not this account) |
 * 'failed'. `lost`: the polls are failing. The actions return promises
 * that reject when the server refused or did not answer; what they changed
 * is in `data` once they resolve.
 */
export function useIntroductions(enabled = true) {
  const [data, setData] = useState(null);
  const [status, setStatus] = useState('loading');
  const [lost, setLost] = useState(false);
  const changes = useRef(0);
  const failures = useRef(0);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const read = useCallback(async () => {
    const at = changes.current;
    const res = await api.get('/introductions', { headers: { 'Cache-Control': 'no-cache' } });
    if (alive.current && at === changes.current) setData(res.data);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    read().then(
      () => { if (alive.current) setStatus('ready'); },
      (err) => {
        if (!alive.current) return;
        setStatus(err.response && err.response.status === 404 ? 'unavailable' : 'failed');
      });
  }, [enabled, read]);

  const running = somethingRuns(data);
  useEffect(() => {
    if (!running) {
      failures.current = 0;
      setLost(false);
      return undefined;
    }
    let timer = null;
    let asking = false;
    let stopped = false;
    const wait = () => {
      clearTimeout(timer);
      timer = null;
      if (!stopped && document.visibilityState !== 'hidden') timer = setTimeout(ask, POLL_MS);
    };
    async function ask() {
      if (asking) return;
      asking = true;
      try {
        await read();
        failures.current = 0;
        if (!stopped) setLost(false);
      } catch (err) {
        failures.current += 1;
        if (!stopped && failures.current >= LOST_AFTER) setLost(true);
      }
      asking = false;
      wait();
    }
    const onHidden = () => {
      if (document.visibilityState === 'hidden') {
        clearTimeout(timer);
        timer = null;
      }
    };
    wait();
    document.addEventListener('visibilitychange', onHidden);
    const off = onPageReturn(() => { clearTimeout(timer); ask(); });
    return () => {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', onHidden);
      off();
    };
  }, [running, read]);

  // One change on the server, and what of it the page shows. The count is
  // raised before and after, so that a poll that overlaps it is dropped.
  const change = useCallback(async (request, apply) => {
    changes.current += 1;
    try {
      const res = await request();
      if (alive.current) setData((was) => (was ? apply(was, res.data) : was));
      return res.data;
    } finally {
      changes.current += 1;
    }
  }, []);

  const one = (was, id, next) => ({
    ...was,
    introductions: was.introductions.map((i) => (i.id === id ? { ...i, ...next(i) } : i)),
  });

  const draftLines = useCallback(() => change(
    () => api.post('/introductions/lines/draft'),
    (was) => ({ ...was, lines: { ...was.lines, state: 'drafting', error: null } }),
  ), [change]);

  const saveLines = useCallback((lines) => change(
    () => api.put('/introductions/lines', { lines }),
    (was, got) => ({ ...was, lines: got && got.lines ? got : { ...was.lines, lines } }),
  ), [change]);

  const search = useCallback(() => change(
    () => api.post('/introductions/search'),
    (was, got) => ({ ...was, search: got, can_search: false }),
  ), [change]);

  const mark = useCallback((id, state, reason = null, note = '') => change(
    () => api.patch(`/introductions/${id}`, { state, reason, note }),
    (was) => one(was, id, () => ({ state })),
  ), [change]);

  const draftMessage = useCallback((id) => change(
    () => api.post(`/introductions/${id}/message/draft`),
    (was) => one(was, id, (i) => ({ message: { ...i.message, state: 'drafting', error: null } })),
  ), [change]);

  const saveMessage = useCallback((id, message, forThem) => change(
    () => api.put(`/introductions/${id}/message`, { message, for_them: forThem }),
    (was) => one(was, id, (i) => ({ message: { ...i.message, message, for_them: forThem } })),
  ), [change]);

  const makePage = useCallback((id, message, forThem, name) => change(
    () => api.post(`/introductions/${id}/page`, { message, for_them: forThem, name }),
    (was, got) => one(was, id, (i) => ({
      page: got.page,
      message: { ...i.message, message, for_them: forThem },
    })),
  ), [change]);

  const takeDown = useCallback((id) => change(
    () => api.delete(`/introductions/${id}/page`),
    (was) => one(was, id, () => ({ page: null })),
  ), [change]);

  return {
    data, status, lost, draftLines, saveLines, search, mark, draftMessage, saveMessage, makePage, takeDown,
  };
}
