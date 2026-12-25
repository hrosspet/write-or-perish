// The mark that a page took the browser tab with it (docs/OWN-HOME.md, "When a page doesn't run").
import { clearStarting, markStarting, wasStarting } from './marks';

// Another tab: the same localStorage, its own sessionStorage.
const inAnotherTab = (fn) => {
  const mine = { ...sessionStorage };
  sessionStorage.clear();
  const result = fn();
  sessionStorage.clear();
  Object.entries(mine).forEach(([key, value]) => sessionStorage.setItem(key, value));
  return result;
};

beforeEach(() => { localStorage.clear(); sessionStorage.clear(); });
afterEach(() => { jest.restoreAllMocks(); });

test('the same tab, opened again: the page did not finish opening', () => {
  markStarting(7);
  expect(wasStarting(8)).toBe(false);
  expect(wasStarting(7)).toBe(true);
  expect(wasStarting(7)).toBe(false); // said once
});

test('a page that is opening in another tab has not failed; one that never finished there has', () => {
  inAnotherTab(() => markStarting(7));
  expect(wasStarting(7)).toBe(false);
  const now = Date.now();
  jest.spyOn(Date, 'now').mockReturnValue(now + 60000);
  expect(wasStarting(7)).toBe(true);
});

test("a tab clears only its own mark", () => {
  markStarting(7);
  inAnotherTab(clearStarting);
  expect(wasStarting(7)).toBe(true);
  markStarting(7);
  clearStarting();
  expect(wasStarting(7)).toBe(false);
});
