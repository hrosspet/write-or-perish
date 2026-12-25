// Who a new entry's draft is to be shared with ("Circles" in the form): kept
// in this browser per place, like the draft's key (utils/sendKey), and gone
// with it. A form that opens with the draft takes both: with the text alone
// it would show "Only me", and Send would save the text a second time instead
// of finding the entry the first press shared (docs/SEND-ONCE.md). Only for
// the account that chose them.
const nameOf = (parentId) => `loore_draft_readers:${parentId || 'new'}`;

export function keptReaders(parentId, userId) {
  try {
    const kept = JSON.parse(localStorage.getItem(nameOf(parentId)));
    if (!kept || kept.user === userId) return kept;
    localStorage.removeItem(nameOf(parentId));
  } catch (_) { /* no storage */ }
  return null;
}

// `choice` is { circleIds, namesText, threadOnly, sharePath, aiUsage }, the
// last only when it was chosen by hand: another AI usage would be another
// entry for the same people. null forgets.
export function keepReaders(parentId, userId, choice) {
  try {
    if (choice) localStorage.setItem(nameOf(parentId), JSON.stringify({ user: userId, ...choice }));
    else localStorage.removeItem(nameOf(parentId));
  } catch (_) { /* no storage */ }
}
