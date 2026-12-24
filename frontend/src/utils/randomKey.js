// A random key a page makes for itself (32 hex digits).
export default function makeKey() {
  try {
    // getRandomValues, not randomUUID: it also works on plain http (a phone
    // testing against a LAN address).
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  } catch (_) {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  }
}
