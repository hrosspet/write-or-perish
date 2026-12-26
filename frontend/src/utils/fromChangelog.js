// Links in a changelog section open in a new tab (2026-12-22). The
// announcement stays open and unread in the first tab, so a link to a page
// of Loore carries a mark in its address, and the new tab shows that page
// without asking for unread updates again: the same window would open over
// it. The mark is in the address because a tab opened with noopener shares
// no sessionStorage, and because it then works for every way to open a
// link (a click, a middle click, Cmd-click, the browser's menu) without
// anything left behind for another visit.
const PARAM = 'from';
const VALUE = 'changelog';

// The address a changelog link opens: with the mark when it is a page of
// this Loore, unchanged when it is anything else.
export function changelogLinkHref(href) {
  let url;
  try {
    url = new URL(href, window.location.origin);
  } catch (e) {
    return href;
  }
  if (url.origin !== window.location.origin) return href;
  url.searchParams.set(PARAM, VALUE);
  return url.pathname + url.search + url.hash;
}

let opened = false;

// Called once per page load, before the router reads the address
// (index.js): notes the mark and takes it off the address, so a reload, a
// bookmark or a copied address is an ordinary visit.
export function takeChangelogMark() {
  const url = new URL(window.location.href);
  opened = url.searchParams.get(PARAM) === VALUE;
  if (!opened) return;
  url.searchParams.delete(PARAM);
  window.history.replaceState(
    window.history.state, '', url.pathname + url.search + url.hash);
}

// Whether this page load came from a changelog section's link.
export function openedFromChangelog() {
  return opened;
}
