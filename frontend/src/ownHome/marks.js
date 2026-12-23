// Two marks in this browser, so that a page that doesn't run is not run
// again at every visit to Home. They hold a version's number, no content.
// Storage can be missing or refuse (a private window): then there is no
// mark, and Home tries the page again.
const STARTING = 'loore.ownHome.starting';
const STOPPED = 'loore.ownHome.stopped';

const quietly = (fn) => { try { return fn(); } catch { return null; } };

// Set while a page opens, gone once it has drawn something or Home was
// left. Still there at the next visit: the page took the whole browser
// tab with it.
export const markStarting = (id) => quietly(
  () => localStorage.setItem(STARTING, String(id)));
export const clearStarting = () => quietly(
  () => localStorage.removeItem(STARTING));
export const wasStarting = (id) => quietly(
  () => localStorage.getItem(STARTING) === String(id));

export const markStopped = (id, kind, line) => quietly(
  () => sessionStorage.setItem(STOPPED, JSON.stringify({ id, kind, line })));
export const clearStopped = () => quietly(
  () => sessionStorage.removeItem(STOPPED));
export const stoppedBefore = (id) => quietly(() => {
  const mark = JSON.parse(sessionStorage.getItem(STOPPED));
  return mark && mark.id === id ? mark : null;
}) || null;
