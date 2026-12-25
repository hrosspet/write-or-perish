// The writing forms open on this page, by place, and what they have on the
// way to the server (#1014, docs/DRAFTS.md).
//
// Send can be answered when its form was closed and another one is open at
// the same place, or when more was typed in the form that sent. The form
// that gets the answer finds the others here.

// A new entry, a reply under one entry, the edit of one entry.
export const placeOf = ({ nodeId, parentId }) => {
  if (nodeId) return `edit:${nodeId}`;
  return parentId ? `reply:${parentId}` : 'new';
};

const open = new Map();

// Registers *form* (a ref to what it can be asked) while it is open; returns
// how to take it out again.
export function addForm(place, form) {
  if (!open.has(place)) open.set(place, new Set());
  open.get(place).add(form);
  return () => { open.get(place).delete(form); };
}

export const formsAt = (place) => [...(open.get(place) || [])];

// Which came first: a change of a text or a press of Send.
let moments = 0;
export const moment = () => { moments += 1; return moments; };

// A form that closes saves what was typed last, and the answer to its Send
// deletes the draft it had. The next form at the place asks for the draft
// after that, or it would show what is there no more. INTRODUCED HEURISTIC:
// it waits at most five seconds, for a connection that hangs.
export const LONGEST_WAIT_MS = 5000;
const underWay = new Map();

export function putUnderWay(place, request) {
  const all = Promise.allSettled([underWay.get(place), request]);
  underWay.set(place, all);
  all.then(() => { if (underWay.get(place) === all) underWay.delete(place); });
}

// Null when nothing is on the way.
export function underWayAt(place) {
  if (!underWay.has(place)) return null;
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, LONGEST_WAIT_MS);
    underWay.get(place).then(() => { clearTimeout(timer); resolve(); });
  });
}

export const forgetUnderWayForTests = () => underWay.clear();
