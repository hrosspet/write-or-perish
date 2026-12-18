import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import { useToast } from '../contexts/ToastContext';

// The Community Archive's line once a fetch has started. Until 2026-12-16
// it ended "in your references below": the cards stood above the list.
// Since then they are in the Save a reference dialog, so "below" left.
export const CA_FETCHING_MESSAGE = 'Fetching in the background. The tweets appear in your '
  + 'references as they arrive.';
// In the X card the Reconnect button is under this line.
export const X_REVOKED_MESSAGE = 'X access was revoked — reconnect below.';
// The same news as a toast, where nothing is below it.
export const X_REVOKED_TOAST = 'X access was revoked. To reconnect, press the plus and open '
  + 'Add from other sources.';
// How long a result that arrives while the cards are not shown stays on
// screen as a toast (the dialog's other late answers use the same).
export const LATE_RESULT_TOAST_MS = 6000;

// How many references the account holds, from /external/items' counts.
const totalOf = (counts) => Object.values(counts || {})
  .reduce((sum, n) => sum + (Number(n) || 0), 0);

/**
 * The state of the cards under "Add from other sources" (ExternalImport):
 * the Community Archive's @username and status, the X status, a running X
 * sync, a bookmarks file being imported, the clipper's tokens and a token
 * just created. Held by the References page, not by the Save a reference
 * dialog that shows the cards (Peter, 2026-12-16: the section moved into
 * the dialog), so closing the dialog stops no fetch or sync: their polls
 * go on while the page is open, new references still reach the list
 * (`onItemsChanged`), and a card's line set while the cards are not shown
 * (the dialog closed, or its "Add from other sources" folded) is also a
 * toast. The card keeps the line for the next time it is shown.
 *
 * The cards call `show()` when they appear: it loads the X status and the
 * tokens and returns the function to call when they go.
 */
export default function useReferenceSources({ onItemsChanged } = {}) {
  const { addToast } = useToast();
  const [caUsername, setCaUsername] = useState('');
  const [caStatus, setCaStatus] = useState(null);
  const [xStatus, setXStatus] = useState(null);
  const [xSyncMsg, setXSyncMsg] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importMsg, setImportMsg] = useState(null);
  const [busy, setBusy] = useState(false);
  const [tokens, setTokens] = useState([]);
  const [newToken, setNewToken] = useState(null); // {id, token}: plaintext, shown once
  const [tokenMsg, setTokenMsg] = useState(null);
  const pollRef = useRef(null);
  // The count of references last seen; a change means new ones arrived
  // (a background fetch or sync), so the list on the page is refreshed.
  const totalRef = useRef(null);
  const changedRef = useRef(onItemsChanged);
  changedRef.current = onItemsChanged;
  // True while the cards are on screen.
  const shownRef = useRef(false);
  const toastRef = useRef(addToast);
  toastRef.current = addToast;

  // A card's line; a toast too when the cards are not on screen.
  const tell = useCallback((setLine, line, toast = line) => {
    setLine(line);
    if (line && !shownRef.current && toastRef.current) {
      toastRef.current(toast, LATE_RESULT_TOAST_MS);
    }
  }, []);

  const noteCounts = useCallback((counts) => {
    const total = totalOf(counts);
    if (totalRef.current !== null && total !== totalRef.current && changedRef.current) {
      changedRef.current();
    }
    totalRef.current = total;
  }, []);

  const refresh = useCallback(async () => {
    try {
      const [itemsRes, xRes] = await Promise.all([
        api.get('/external/items', { params: { per_page: 1 } }),
        api.get('/external/twitter/status'),
      ]);
      noteCounts(itemsRes.data.counts);
      setXStatus(xRes.data);
    } catch (e) { /* the cards still work without the status */ }
  }, [noteCounts]);

  const refreshTokens = useCallback(async () => {
    try {
      const res = await api.get('/external/tokens');
      setTokens(res.data.tokens || []);
    } catch (e) { /* card still renders */ }
  }, []);

  // Each time the cards appear. The page's polls are not touched.
  const show = useCallback(() => {
    shownRef.current = true;
    refresh();
    refreshTokens();
    return () => { shownRef.current = false; };
  }, [refresh, refreshTokens]);

  // A poll ends with the page, as it ended with the cards before.
  useEffect(() => () => {
    if (pollRef.current) clearInterval(pollRef.current);
  }, []);

  const createToken = async () => {
    setBusy(true);
    setTokenMsg(null);
    try {
      const res = await api.post('/external/tokens', { name: 'Chrome clipper' });
      setNewToken({ id: res.data.id, token: res.data.token });
      refreshTokens();
    } catch (e) {
      tell(setTokenMsg, e.response?.data?.error || 'Could not create a token.');
    }
    setBusy(false);
  };

  const revokeToken = async (id) => {
    setBusy(true);
    setTokenMsg(null);
    try {
      await api.delete(`/external/tokens/${id}`);
      setTokens((prev) => prev.filter((t) => t.id !== id));
      // A revoked token's plaintext has no use anymore.
      setNewToken((cur) => (cur && cur.id === id ? null : cur));
    } catch (e) {
      tell(setTokenMsg, e.response?.data?.error || 'Could not revoke the token.');
    }
    setBusy(false);
  };

  const closeToken = useCallback(() => setNewToken(null), []);

  const pollCounts = () => {
    // Fetch tasks run in the background — refresh counts a few times.
    let ticks = 0;
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = setInterval(() => {
      refresh();
      if (++ticks >= 12) clearInterval(pollRef.current);
    }, 5000);
  };

  const fetchCA = async () => {
    if (!caUsername.trim()) return;
    setBusy(true);
    setCaStatus(null);
    try {
      await api.post('/external/community-archive/fetch', {
        username: caUsername.trim(),
      });
      tell(setCaStatus, CA_FETCHING_MESSAGE);
      pollCounts();
    } catch (e) {
      tell(setCaStatus, e.response?.data?.error || 'Fetch failed.');
    }
    setBusy(false);
  };

  const importBookmarksFile = async (file) => {
    setBusy(true);
    setImporting(true);
    setImportMsg(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const res = await api.post('/external/bookmarks/import',
        parsed instanceof Array ? { bookmarks: parsed } : parsed);
      tell(setImportMsg, `Imported ${res.data.created} bookmark`
        + `${res.data.created === 1 ? '' : 's'} `
        + `(${res.data.skipped} already known).`);
      refresh();
    } catch (e) {
      tell(setImportMsg, e.response?.data?.error
        || 'Import failed — is it valid JSON?');
    }
    setImporting(false);
    setBusy(false);
  };

  const syncX = async () => {
    setBusy(true);
    setSyncing(true);
    setXSyncMsg(null); // result text appears when the sync lands
    const baselineSynced = xStatus?.last_synced_at || null;
    try {
      await api.post('/external/twitter/sync');
    } catch (e) {
      tell(setXSyncMsg, e.response?.data?.error || 'Sync failed.');
      setSyncing(false);
      setBusy(false);
      return;
    }
    // The sync runs in the background; poll until last_synced_at moves,
    // then report what actually happened.
    let ticks = 0;
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      ticks += 1;
      try {
        const [itemsRes, xRes] = await Promise.all([
          api.get('/external/items', { params: { per_page: 1 } }),
          api.get('/external/twitter/status'),
        ]);
        noteCounts(itemsRes.data.counts);
        setXStatus(xRes.data);
        if (xRes.data.last_synced_at
            && xRes.data.last_synced_at !== baselineSynced) {
          clearInterval(pollRef.current);
          // The task's own count. Diffing item counts raced the task's
          // per-page commits (a 170-item sync once reported "100").
          const created = xRes.data.last_sync_created ?? 0;
          tell(setXSyncMsg, created > 0
            ? `Synced — ${created} new bookmark${created === 1 ? '' : 's'}.`
            : 'Synced — no new bookmarks.');
          setSyncing(false);
          setBusy(false);
        } else if (xRes.data.revoked) {
          clearInterval(pollRef.current);
          tell(setXSyncMsg, X_REVOKED_MESSAGE, X_REVOKED_TOAST);
          setSyncing(false);
          setBusy(false);
        } else if (ticks >= 20) {
          clearInterval(pollRef.current);
          tell(setXSyncMsg, 'Still syncing in the background — check back in a minute.');
          setSyncing(false);
          setBusy(false);
        }
      } catch (e) { /* transient — keep polling */ }
    }, 3000);
  };

  return {
    caUsername,
    setCaUsername,
    caStatus,
    xStatus,
    xSyncMsg,
    syncing,
    importing,
    importMsg,
    busy,
    tokens,
    newToken,
    tokenMsg,
    show,
    fetchCA,
    importBookmarksFile,
    syncX,
    createToken,
    revokeToken,
    closeToken,
  };
}
