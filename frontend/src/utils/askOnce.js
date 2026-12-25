// The automatic reply to a new entry, where the page asks for it after the
// entry is saved: once per press of Send. Two forms can get the entry of the
// same press (Send, the form closed and opened again, Send: #1008,
// docs/SEND-ONCE.md), and each goes on as after a first answer; the second
// one gets the first one's request. The key alone doesn't say it: a changed
// text has the same key and is an entry of its own. A request that failed
// can be made again.
const asked = new Map();

export default function askOnce(sendKey, entryId, ask) {
  if (!sendKey) return ask();
  const press = `${sendKey} ${entryId}`;
  if (!asked.has(press)) {
    const request = ask();
    asked.set(press, request);
    request.catch(() => asked.delete(press));
  }
  return asked.get(press);
}
