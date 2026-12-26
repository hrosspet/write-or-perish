import { useEffect } from 'react';
import api from '../api';
import { threadShownRequest } from '../utils/circles';

// The ids of the entries the thread's page draws for `node`: the ones above
// it, itself and every one below it. A deleted entry has no text to show.
export function shownIds(node) {
  const ids = [];
  const add = (list) => (list || []).forEach((n) => {
    if (!n.deleted) ids.push(n.id);
    add(n.children);
  });
  add(node.ancestors);
  add([node]);
  return ids;
}

// In a thread of two, the thread's page says which entries it has on the
// screen, and Home has no line about them any more. Only this page says it:
// the Reply and Edit forms read an entry too and show none of the others. A
// page opened in a tab behind another says it once the tab is looked at.
export default function useThreadShown(node) {
  const entryId = typeof node?.audience?.tells === 'boolean'
    ? node.audience.entry_id : null;
  const ids = entryId ? shownIds(node).join(',') : '';
  useEffect(() => {
    if (!ids) return undefined;
    let said = false;
    const say = () => {
      if (said || document.visibilityState === 'hidden') return;
      said = true;
      // Not heard: Home keeps its line, and the next page says it again.
      threadShownRequest(api, entryId, ids.split(',').map(Number))
        .catch(() => {});
    };
    say();
    document.addEventListener('visibilitychange', say);
    return () => document.removeEventListener('visibilitychange', say);
  }, [entryId, ids]);
}
