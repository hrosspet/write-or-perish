import { useCallback, useEffect, useRef, useState } from 'react';

export const AUTOSAVE_MS = 800;

/**
 * Saves a value by itself: *save(value)* is called AUTOSAVE_MS after the
 * last `changed(value)`, on `flush()` (leaving the field, before a step
 * that needs the saved value), and when the tab is hidden. One request at
 * a time; the newest value wins. The value is never lost here: after a
 * failure it stays pending, and the next change, `flush()` or the
 * connection's return sends it again.
 *
 * `state`: 'idle' | 'saving' | 'saved' | 'failed'. `flush()` resolves to
 * true once nothing is left to save, false when saving failed.
 */
export default function useAutosave(save) {
  const [state, setState] = useState('idle');
  const saveRef = useRef(save);
  saveRef.current = save;
  const pending = useRef(null); // { value } | null
  const sending = useRef(null); // the request on its way
  const timer = useRef(null);
  const alive = useRef(true);
  const failed = useRef(false);

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    if (sending.current) return sending.current;
    if (!pending.current) return Promise.resolve(true);
    const show = (next) => { if (alive.current) setState(next); };
    const send = (async () => {
      show('saving');
      while (pending.current) {
        const next = pending.current;
        try {
          await saveRef.current(next.value);
        } catch (err) {
          failed.current = true;
          show('failed');
          return false;
        }
        if (pending.current === next) pending.current = null;
      }
      failed.current = false;
      show('saved');
      return true;
    })();
    sending.current = send;
    send.finally(() => { sending.current = null; });
    return send;
  }, []);

  const changed = useCallback((value) => {
    pending.current = { value };
    clearTimeout(timer.current);
    timer.current = setTimeout(flush, AUTOSAVE_MS);
  }, [flush]);

  /** Drops what is not saved yet (it was just replaced, or sent another way). */
  const forget = useCallback(() => {
    clearTimeout(timer.current);
    pending.current = null;
  }, []);

  useEffect(() => {
    alive.current = true;
    const onHidden = () => { if (document.visibilityState === 'hidden') flush(); };
    const onOnline = () => { if (failed.current) flush(); };
    const onLeave = (e) => {
      if (!pending.current) return;
      flush();
      if (failed.current) { e.preventDefault(); e.returnValue = ''; }
    };
    document.addEventListener('visibilitychange', onHidden);
    window.addEventListener('online', onOnline);
    window.addEventListener('beforeunload', onLeave);
    return () => {
      alive.current = false;
      document.removeEventListener('visibilitychange', onHidden);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('beforeunload', onLeave);
      // Moving to another page of the app: send what is left.
      flush();
    };
  }, [flush]);

  return { state, changed, flush, forget };
}
