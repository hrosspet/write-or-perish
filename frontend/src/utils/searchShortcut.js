// The search shortcut, as the viewer's system names it. App.js opens search
// on Cmd+K and on Ctrl+K alike; a page that names the shortcut shows the one
// the viewer presses: "⌘K" on Apple systems, "Ctrl+K" elsewhere. On a touch
// device without a keyboard there is no shortcut to name, so the helper
// gives null and the page names the search icon instead.

const APPLE = /Mac|iPhone|iPad|iPod/i;

/** True on macOS and Apple's mobile systems. */
export function isApplePlatform(nav = typeof navigator !== 'undefined' ? navigator : null) {
  if (!nav) return false;
  const platform = (nav.userAgentData && nav.userAgentData.platform)
    || nav.platform || nav.userAgent || '';
  return APPLE.test(platform);
}

/**
 * True on a device taken to have no keyboard.
 *
 * HEURISTIC: a device whose main pointer is coarse and cannot hover (a phone,
 * a tablet without a trackpad) is taken to have no keyboard. A web page
 * cannot tell whether a hardware keyboard is attached, so an iPad with a
 * keyboard but no trackpad is shown the search icon, not the shortcut.
 */
export function isTouchOnly(win = typeof window !== 'undefined' ? window : null) {
  if (!win || typeof win.matchMedia !== 'function') return false;
  return win.matchMedia('(hover: none) and (pointer: coarse)').matches;
}

/** "⌘K", "Ctrl+K", or null on a touch device without a keyboard. */
export function searchShortcut() {
  if (isTouchOnly()) return null;
  return isApplePlatform() ? '⌘K' : 'Ctrl+K';
}
