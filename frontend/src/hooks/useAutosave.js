import { useCallback, useEffect, useState } from 'react';

export const AUTOSAVE_MS = 800;

// What saves each field, by the field's key. It outlives the field while
// something typed there is not saved: a save that fails after the person
// went to another page of the app loses nothing, the field opens with that
// text again. In this tab's memory only.
const savers = new Map();

function saverOf(key) {
  if (!savers.has(key)) {
    savers.set(key, {
      key,
      save: null,
      show: null, // the field's setState while it is on the page
      pending: null, // { value }: not saved yet
      sent: null, // what the request on its way carries
      sending: null, // that request
      failed: false,
      timer: null,
    });
  }
  return savers.get(key);
}

// The server has no place for the text any more (the introduction is gone,
// the person asked to be left out): once its field is gone too, so is it.
const refusedForGood = (err) => !!err && !!err.response && [404, 409].includes(err.response.status);

function send(saver) {
  clearTimeout(saver.timer);
  if (saver.sending) return saver.sending;
  if (!saver.pending) return Promise.resolve(true);
  const show = (state) => { if (saver.show) saver.show(state); };
  const run = async () => {
    show('saving');
    while (saver.pending) {
      const next = saver.pending;
      saver.sent = next;
      try {
        await saver.save(next.value);
      } catch (err) {
        saver.failed = true;
        if (!saver.show && refusedForGood(err)) saver.pending = null;
        show('failed');
        return false;
      }
      if (saver.pending === next) saver.pending = null;
    }
    saver.failed = false;
    show('saved');
    return true;
  };
  saver.sending = run().finally(() => {
    saver.sending = null;
    tidy(saver);
  });
  return saver.sending;
}

function onHidden() {
  if (document.visibilityState === 'hidden') savers.forEach(send);
}
function onOnline() {
  savers.forEach((saver) => { if (saver.failed) send(saver); });
}
function onLeave(e) {
  let ask = false;
  savers.forEach((saver) => {
    if (!saver.pending) return;
    // A request that is out arrives; the text waiting behind it does not.
    const waits = saver.sending && saver.pending !== saver.sent;
    send(saver);
    if (saver.failed || waits) ask = true;
  });
  if (ask) { e.preventDefault(); e.returnValue = ''; }
}

function listen() {
  document.addEventListener('visibilitychange', onHidden);
  window.addEventListener('online', onOnline);
  window.addEventListener('beforeunload', onLeave);
}

function drop(saver) {
  if (savers.get(saver.key) === saver) savers.delete(saver.key);
  if (savers.size) return;
  document.removeEventListener('visibilitychange', onHidden);
  window.removeEventListener('online', onOnline);
  window.removeEventListener('beforeunload', onLeave);
}

function tidy(saver) {
  if (!saver.show && !saver.pending && !saver.sending) drop(saver);
}

/** Signing out: no text that was kept for a field stays. */
export function forgetUnsaved() {
  savers.forEach((saver) => {
    if (saver.show) return; // still on the page: leaving it asks
    clearTimeout(saver.timer);
    saver.pending = null;
    drop(saver);
  });
}

/**
 * Saves a value by itself: *save(value)* is called AUTOSAVE_MS after the
 * last `changed(value)`, on `flush()` (leaving the field, before a step
 * that needs the saved value), and when the tab is hidden. One request at
 * a time; the newest value wins. The value is never lost here: after a
 * failure it stays pending, and the next change, `flush()` or the
 * connection's return sends it again; leaving the site asks first.
 *
 * *key* names the field, with the account it belongs to. `kept` is what an
 * earlier visit to the field left unsaved (else null): the field opens
 * with it, and it is sent again.
 *
 * `state`: 'idle' | 'saving' | 'saved' | 'failed'. `flush()` resolves to
 * true once nothing is left to save, false when saving failed. `waiting()`:
 * whether something is not saved yet. `forget()` drops that: only for text
 * that something else has just replaced.
 */
export default function useAutosave(save, key) {
  const [saver] = useState(() => saverOf(key));
  const [state, setState] = useState('idle');
  const [kept] = useState(() => (saver.pending ? saver.pending.value : null));
  saver.save = save;

  const flush = useCallback(() => send(saver), [saver]);
  const waiting = useCallback(() => !!saver.pending, [saver]);
  const changed = useCallback((value) => {
    saver.pending = { value };
    clearTimeout(saver.timer);
    saver.timer = setTimeout(() => send(saver), AUTOSAVE_MS);
  }, [saver]);
  const forget = useCallback(() => {
    clearTimeout(saver.timer);
    saver.pending = null;
    saver.failed = false;
    if (saver.show && !saver.sending) saver.show('idle');
  }, [saver]);

  useEffect(() => {
    savers.set(saver.key, saver);
    listen();
    saver.show = setState;
    if (saver.pending) {
      // As something new: a request still on its way is the earlier
      // visit's, and this page has to hear of the text being saved.
      saver.pending = { value: saver.pending.value };
      send(saver);
    }
    return () => {
      saver.show = null;
      // Moving to another page of the app: send what is left.
      send(saver);
      tidy(saver);
    };
  }, [saver]);

  return { state, kept, changed, flush, waiting, forget };
}
