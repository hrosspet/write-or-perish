// What a live conversation changes, for its screen (docs/LIVE-CALL.md,
// "Changes during the conversation"): the living proposals, one of each kind,
// and a line for each text Loore is changing. The server knows it; it is
// asked when an answer is there to stay, and again while something is under
// way.

import { fetchChanges, mayPass } from './server';

// INTRODUCED HEURISTICS.
const BUSY_MS = 1000; // asked again while something is under way
const SOON_MS = 300; // the first time: a proposal is there by then
const TROUBLE_MS = 3000; // and after a request that failed
// A proposal that was applied says so for this long, and then goes.
export const DONE_MS = 4000;

export const NOTHING = { proposals: [], changes: [], isWaiting: false };

const isDone = (proposal, kind) => (proposal.tool_calls_meta || [])
  .some((entry) => entry.name === kind && entry.apply_status === 'completed');

/**
 * onShow({proposals: [{node_id, content, tool_calls_meta, kinds}], changes:
 * [{kind, state, text}], isWaiting}): what to show now. isWaiting: a change
 * waits for the person's approval.
 */
export function createChanges({ onShow, ask = fetchChanges }) {
  let at = null; // {nodeId, callId}
  let asked = 0; // only the newest answer counts
  let found = NOTHING;
  let isFirst = false; // of this answer
  let askTimer = null;
  let doneTimer = null;
  const edited = {}; // {node: its text as the person has changed it here}
  const doneAt = {};

  const show = () => {
    clearTimeout(doneTimer);
    let next = null;
    const isShown = (proposal, kind) => {
      if (!isDone(proposal, kind)) return true;
      const key = `${proposal.node_id} ${kind}`;
      doneAt[key] = doneAt[key] || Date.now();
      const left = doneAt[key] + DONE_MS - Date.now();
      if (left > 0) next = Math.min(next ?? left, left);
      return left > 0;
    };
    const proposals = found.proposals.map((p) => ({
      ...p, content: edited[p.node_id] ?? p.content, kinds: p.kinds.filter((k) => isShown(p, k)),
    })).filter((p) => p.kinds.length);
    if (next !== null) doneTimer = setTimeout(show, next);
    onShow({
      proposals,
      changes: found.changes.filter((c) => c.state !== 'waiting'),
      isWaiting: found.changes.some((c) => c.state === 'waiting'),
    });
  };

  const again = (ms) => { askTimer = setTimeout(() => look(), ms); };

  // What the thread up to *nodeId* changes; without it, asked again there.
  // Without a call: the last one's, which may just have ended.
  async function look(nodeId = null, callId = null) {
    if (nodeId) {
      at = { nodeId, callId: callId ?? (at ? at.callId : null) };
      isFirst = true;
    }
    if (!at) return;
    clearTimeout(askTimer);
    asked += 1;
    const mine = asked;
    try {
      const answer = await ask(at.nodeId, at.callId);
      if (mine !== asked) return;
      found = answer;
      show();
      if (found.busy) again(isFirst ? SOON_MS : BUSY_MS);
      isFirst = false;
    } catch (error) {
      if (mine === asked && mayPass(error)) again(TROUBLE_MS);
    }
  }

  return {
    look,
    // The person ticks or adds something in the proposal: *text* is its
    // reply's text now.
    edit(nodeId, text) {
      edited[nodeId] = text;
      show();
    },
    // Another thread, or the page closes.
    clear() {
      asked += 1;
      at = null;
      found = NOTHING;
      clearTimeout(askTimer);
      clearTimeout(doneTimer);
      onShow(NOTHING);
    },
  };
}
