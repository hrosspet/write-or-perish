// The mark on a changelog section's links (utils/fromChangelog): the tab
// such a link opens shows its page without asking for unread updates.
import { changelogLinkHref, openedFromChangelog, takeChangelogMark } from './fromChangelog';

const loadAt = (address) => {
  window.history.replaceState({ idx: 0 }, '', address);
  takeChangelogMark();
  return window.location.pathname + window.location.search + window.location.hash;
};

afterEach(() => { loadAt('/'); });

test.each([
  ['/pricing', '/pricing?from=changelog'],
  ['/vision#find-your-people', '/vision?from=changelog#find-your-people'],
  ['/log?view=all#top', '/log?view=all&from=changelog#top'],
  [`${window.location.origin}/account#model`, '/account?from=changelog#model'],
])('a page of this Loore, %s, carries the mark', (href, marked) => {
  expect(changelogLinkHref(href)).toBe(marked);
});

test.each(['https://example.com/page?a=1#b', '//example.com/x', 'mailto:someone@example.com', 'http://'])(
  'any other address, %s, stays as it is', (href) => {
    expect(changelogLinkHref(href)).toBe(href);
  });

test('the load notes the mark and takes it off the address, keeping the rest', () => {
  expect(loadAt('/vision?from=changelog#find-your-people')).toBe('/vision#find-your-people');
  expect(openedFromChangelog()).toBe(true);
  expect(window.history.state).toEqual({ idx: 0 });
  expect(loadAt('/log?view=all&from=changelog')).toBe('/log?view=all');
  expect(openedFromChangelog()).toBe(true);
});

test('a reload, or any visit without the mark, is an ordinary one', () => {
  loadAt('/vision?from=changelog');
  expect(loadAt(window.location.href)).toBe('/vision');
  expect(openedFromChangelog()).toBe(false);
  expect(loadAt('/references?from=%2Flog')).toBe('/references?from=%2Flog');
  expect(openedFromChangelog()).toBe(false);
});
