// The search shortcut as the viewer's system names it (Peter, 2026-12-10:
// "(Cmd+K) for mac, or the appropriate shortcut for the system the user is
// viewing the page on").
import { isApplePlatform, isTouchOnly, searchShortcut } from './searchShortcut';

function withPlatform(platform, fn) {
  const spy = jest.spyOn(window.navigator, 'platform', 'get').mockReturnValue(platform);
  try { fn(); } finally { spy.mockRestore(); }
}

function withTouch(matches, fn) {
  const before = window.matchMedia;
  window.matchMedia = jest.fn().mockReturnValue({ matches });
  try { fn(); } finally { window.matchMedia = before; }
}

test('Apple systems are told ⌘K', () => {
  ['MacIntel', 'iPhone', 'iPad'].forEach((p) => withPlatform(p, () => {
    expect(isApplePlatform()).toBe(true);
    expect(searchShortcut()).toBe('⌘K');
  }));
});

test('other systems are told Ctrl+K', () => {
  ['Win32', 'Linux x86_64'].forEach((p) => withPlatform(p, () => {
    expect(isApplePlatform()).toBe(false);
    expect(searchShortcut()).toBe('Ctrl+K');
  }));
});

test('a touch device without a keyboard gets no shortcut', () => {
  withPlatform('iPhone', () => withTouch(true, () => {
    expect(isTouchOnly()).toBe(true);
    expect(window.matchMedia).toHaveBeenCalledWith('(hover: none) and (pointer: coarse)');
    expect(searchShortcut()).toBeNull();
  }));
});

test('a device with a fine pointer keeps the shortcut', () => {
  withPlatform('Win32', () => withTouch(false, () => {
    expect(searchShortcut()).toBe('Ctrl+K');
  }));
});

test('the platform from userAgentData wins where the browser has it', () => {
  expect(isApplePlatform({ userAgentData: { platform: 'macOS' }, platform: 'Win32' })).toBe(true);
  expect(isApplePlatform({ userAgentData: { platform: 'Windows' }, platform: 'MacIntel' })).toBe(false);
});
