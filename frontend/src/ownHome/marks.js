// Two marks in this browser, so that a page that doesn't run is not run
// again at every visit to Home. They hold a version's number, no content.
// Storage can be missing or refuse (a private window): then there is no
// mark, and Home tries the page again.
const STARTING = 'loore.ownHome.starting';
const STOPPED = 'loore.ownHome.stopped';
const TAB = 'loore.ownHome.tab';

// Heuristic: a page draws within a second or two, or is stopped after 15 at
// most (OwnHomeFrame). A mark older than this was left by a page that took
// its tab with it; a younger one of another tab may still be opening there.
const OPENING_ELSEWHERE_MS = 30000;

const quietly = (fn) => { try { return fn(); } catch { return null; } };

// Which browser tab this is. The number stays with the tab when the page in
// it has crashed and is loaded again.
const thisTab = () => {
  if (!sessionStorage.getItem(TAB)) {
    sessionStorage.setItem(TAB, `${Date.now()}-${Math.random()}`);
  }
  return sessionStorage.getItem(TAB);
};
const starting = () => JSON.parse(localStorage.getItem(STARTING));

// Set while a page opens in front of the person, gone once it has drawn
// something, or Home or the tab was left.
export const markStarting = (id) => quietly(
  () => localStorage.setItem(STARTING, JSON.stringify({ id, tab: thisTab(), at: Date.now() })));
export const clearStarting = () => quietly(() => {
  if (starting()?.tab === thisTab()) localStorage.removeItem(STARTING);
});
// Still there at the next visit: the page took the whole browser tab with
// it. Said once.
export const wasStarting = (id) => quietly(() => {
  const mark = starting();
  if (mark?.id !== id
    || (mark.tab !== thisTab() && Date.now() - mark.at < OPENING_ELSEWHERE_MS)) return false;
  localStorage.removeItem(STARTING);
  return true;
}) || false;

export const markStopped = (id, kind, line) => quietly(
  () => sessionStorage.setItem(STOPPED, JSON.stringify({ id, kind, line })));
export const clearStopped = () => quietly(
  () => sessionStorage.removeItem(STOPPED));
export const stoppedBefore = (id) => quietly(() => {
  const mark = JSON.parse(sessionStorage.getItem(STOPPED));
  return mark && mark.id === id ? mark : null;
}) || null;
