// The key of a Send (#1008): the same at every press until it is forgotten,
// also after a reload; one per place.
const page = () => {
  let loaded;
  jest.isolateModules(() => { loaded = require('./sendKey'); });
  return loaded;
};

beforeEach(() => localStorage.clear());

test('the same key at every press, and after a reload', () => {
  const before = page();
  const key = before.sendKeyFor(7);
  expect(key).toMatch(/^.{8,64}$/);
  expect(before.sendKeyFor(7)).toBe(key);
  expect(page().sendKeyFor(7)).toBe(key);
});

test('one key per place; a new entry has its own', () => {
  const { sendKeyFor } = page();
  const keys = [sendKeyFor(7), sendKeyFor(8), sendKeyFor(null)];
  expect(new Set(keys).size).toBe(3);
  expect(sendKeyFor(undefined)).toBe(keys[2]);
});

test('forgotten: the next one is new, here and after a reload', () => {
  const { sendKeyFor, forgetSendKey } = page();
  const key = sendKeyFor(7);
  const other = sendKeyFor(8);
  forgetSendKey(7);
  expect(localStorage.length).toBe(1);
  expect(sendKeyFor(7)).not.toBe(key);
  expect(sendKeyFor(8)).toBe(other);
});

test('a Send that arrived in another tab leaves this one its key', () => {
  const here = page();
  const there = page();
  const key = here.sendKeyFor(null);
  there.sendKeyFor(null);
  there.forgetSendKey(null);
  expect(here.sendKeyFor(null)).toBe(key);
});

test('a form that has a key of its own gets that one, and a reload finds it', () => {
  const { sendKeyFor, forgetSendKey } = page();
  const own = sendKeyFor(null);
  forgetSendKey(null);
  expect(sendKeyFor(null, own)).toBe(own);
  expect(page().sendKeyFor(null)).toBe(own);
});

test('without storage the key lasts as long as the page', () => {
  const broken = ['getItem', 'setItem', 'removeItem'].map((name) => jest
    .spyOn(Storage.prototype, name).mockImplementation(() => { throw new Error('blocked'); }));
  const { sendKeyFor, forgetSendKey } = page();
  const key = sendKeyFor(7);
  expect(sendKeyFor(7)).toBe(key);
  forgetSendKey(7);
  expect(sendKeyFor(7)).not.toBe(key);
  broken.forEach((spy) => spy.mockRestore());
});
