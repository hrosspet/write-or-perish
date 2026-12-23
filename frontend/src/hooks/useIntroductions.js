import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import { onPageReturn } from '../utils/pageReturn';
import { somethingRuns } from '../utils/introductions';

export const POLL_MS = 2000;
// Failed polls in a row before the page says that Loore does not answer
// (heuristic, 2026-12-22).
const LOST_AFTER = 3;

// Counts the changes made here, in every visit to the page: a save sent on
// leaving it may still be on its way when the person is back.
let changes = 0;

// One introduction at its own address, in the shape of the whole page:
// {yours} for whoever searched, {theirs} for the person they asked.
function asPage({ yours, theirs, card, sender }) {
  return {
    introductions: yours ? [yours] : [], requests: theirs ? [theirs] : [], card, sender,
  };
}

/**
 * Everything /introductions shows, from GET /introductions, and what can
 * be done there. With *only* (an id) just that introduction, from
 * GET /introductions/<id>, for either of its two people.
 *
 * While something runs (a search, a message is drafted) the server is
 * asked again every POLL_MS; not in a hidden tab, and at once when the
 * person is back. An answer to a question asked
 * before a change was made here is dropped: it would show the state from
 * before the change. While nothing runs it is asked again each time the
 * person comes back to the page: somebody may have answered, or something
 * was changed in another tab or on another device.
 *
 * `status`: 'loading' | 'ready' | 'unavailable' (404: not this account,
 * or not an introduction of theirs) | 'failed'. `lost`: the polls are failing. The actions return promises
 * that reject when the server refused or did not answer; what they changed
 * is in `data` once they resolve.
 */
export function useIntroductions(only = null) {
  const path = only == null ? '/introductions' : `/introductions/${only}`;
  const [data, setData] = useState(null);
  const [status, setStatus] = useState('loading');
  const [lost, setLost] = useState(false);
  const failures = useRef(0);
  const loaded = useRef(false);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const read = useCallback(async () => {
    let at;
    let res;
    do {
      at = changes;
      res = await api.get(path, { headers: { 'Cache-Control': 'no-cache' } });
      // Dropped, there would be nothing to show yet: ask again.
    } while (alive.current && !loaded.current && at !== changes);
    if (!alive.current || at !== changes) return;
    loaded.current = true;
    setData(only == null ? res.data : asPage(res.data));
    setStatus('ready');
  }, [only, path]);

  useEffect(() => {
    read().catch((err) => {
      if (!alive.current) return;
      setStatus(err.response && err.response.status === 404 ? 'unavailable' : 'failed');
    });
  }, [read]);

  const running = somethingRuns(data);
  const quiet = !running && ['ready', 'failed'].includes(status);
  useEffect(() => {
    if (!quiet) return undefined;
    let asking = false;
    // Without an answer what is on the page stays; an introduction that
    // is no longer there goes.
    const again = async () => {
      if (asking) return;
      asking = true;
      await read().catch((err) => {
        if (alive.current && only != null && err.response && err.response.status === 404) setStatus('unavailable');
      });
      asking = false;
    };
    window.addEventListener('focus', again);
    const off = onPageReturn(again);
    return () => {
      window.removeEventListener('focus', again);
      off();
    };
  }, [quiet, read, only]);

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
    changes += 1;
    try {
      const res = await request();
      if (alive.current) setData((was) => (was ? apply(was, res.data) : was));
      return res.data;
    } finally {
      changes += 1;
    }
  }, []);

  const one = (was, id, next) => ({
    ...was,
    introductions: was.introductions.map((i) => (i.id === id ? { ...i, ...next(i) } : i)),
  });

  const search = useCallback(() => change(
    () => api.post('/introductions/search'),
    (was, got) => ({ ...was, search: got, can_search: false }),
  ), [change]);

  // What others read of the person. A new contact also goes with what they
  // asked for and wait for; an emptied one takes that back (the server's
  // save_card).
  const saveCard = useCallback((card) => change(
    () => api.put('/introductions/card', card),
    (was, got) => ({
      ...was,
      card: got,
      introductions: was.introductions.map((i) => {
        // Asked to meet in a thread: no contact went with it.
        if (i.state !== 'asked' || !i.asked.contact) return i;
        return got.contact ? { ...i, asked: { ...i.asked, contact: got.contact } }
          : { ...i, state: 'new', asked: null, ask_until: i.asked.until };
      }),
    }),
  ), [change]);

  // The introduction as the server has it after "Introduce us", or after
  // that was taken back.
  const ask = useCallback((id) => change(
    () => api.post(`/introductions/${id}/ask`),
    (was, got) => one(was, id, () => got),
  ), [change]);

  const withdraw = useCallback((id) => change(
    () => api.delete(`/introductions/${id}/ask`),
    (was, got) => (got ? one(was, id, () => got) : {
      ...was, introductions: was.introductions.filter((i) => i.id !== id),
    }),
  ), [change]);

  // The answer of the person who was asked: 'yes' or 'no'.
  const answer = useCallback((id, kind) => change(
    () => api.post(`/introductions/${id}/answer`, { kind }),
    (was, got) => ({ ...was, requests: was.requests.map((r) => (r.id === id ? got.theirs : r)) }),
  ), [change]);

  const mark = useCallback(async (id, state, reason = null, note = '') => {
    const got = await change(
      () => api.patch(`/introductions/${id}`, { state, reason, note }),
      (was) => one(was, id, () => ({ state })),
    );
    // After an undo a request of that person's may stand in its place.
    if (state === 'new' && got && got.person && got.person.kind === 'loore') await read().catch(() => {});
    return got;
  }, [change, read]);

  const draftMessage = useCallback((id) => change(
    () => api.post(`/introductions/${id}/message/draft`),
    (was) => one(was, id, (i) => ({ message: { ...i.message, state: 'drafting', error: null } })),
  ), [change]);

  const saveMessage = useCallback((id, message, forThem) => {
    const put = (was) => one(was, id, () => ({
      message: { state: 'ready', message, for_them: forThem, error: null },
    }));
    // Before the answer too: the writing part may be closed and opened
    // again while the request is on its way.
    if (alive.current) setData((was) => (was ? put(was) : was));
    return change(() => api.put(`/introductions/${id}/message`, { message, for_them: forThem }), put);
  }, [change]);

  const makePage = useCallback((id, message, forThem, name) => change(
    () => api.post(`/introductions/${id}/page`, { message, for_them: forThem, name }),
    (was, got) => one(was, id, () => ({
      page: got.page,
      message: { state: 'ready', message, for_them: forThem, error: null },
    })),
  ), [change]);

  const takeDown = useCallback((id) => change(
    () => api.delete(`/introductions/${id}/page`),
    (was) => one(was, id, () => ({ page: null })),
  ), [change]);

  return {
    data, status, lost, reload: read, search, saveCard, ask, withdraw, answer,
    mark, draftMessage, saveMessage, makePage, takeDown,
  };
}
