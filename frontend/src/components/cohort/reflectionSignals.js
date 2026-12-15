import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../api';
import { useUser } from '../../contexts/UserContext';

// The private reflection's part of the reading record (first letters,
// COHORT_V1; docs/experiments/FIRST-LETTERS.md, "The reading record"):
// three signals the server cannot see, from the Voice and Text pages of
// the reflection thread only. "reply_heard": Loore's reply played to its
// end in Voice. "recording_started": the person started recording a
// turn. "draft_started": the person started typing a reply in Text. No
// text, no length, nothing of what was said or typed: the kind and the
// thread's node, which the server checks is in the person's own
// reflection and does not keep. The server keeps no time for them either,
// only the turn they came before (a time beside the turn's own would
// tell how long it took to say or type). Turns themselves (writes,
// voice) are counted on the server from the thread's rows, as the
// Activity tab counts them.
//
// Active only for an invited account (the current user's `cohort.role`,
// sent while COHORT_V1 is on) and only in its reflection thread: the Text
// page knows it from the thread's root (`isReflection`), the Voice page
// asks the server once (GET /api/cohort/reflection/tracking).

export const REFLECTION_PROMPT_KEY = 'cohort_first_reflection';

function send(nodeId, kind) {
  // Never in the way: a failure (or a test's api mock) is ignored.
  Promise.resolve()
    .then(() => api.post('/cohort/reflection/signals', { node_id: Number(nodeId), kind }))
    .catch(() => {});
}

/**
 * `nodeId`: the thread's node the page is on. `isReflection`: true or
 * false when the page knows (the thread's root's prompt key), undefined to
 * ask the server. Voice: `phase` (useVoiceSession's) and `heardCount`
 * (the player's count of queues played to their end). Returns
 * `onDraftInput` for the Text page's reply form.
 */
export function useReflectionSignals({ nodeId, isReflection, phase, heardCount }) {
  const { user } = useUser() || {};
  const invited = !!(user && user.cohort && user.cohort.role === 'invited');
  const [asked, setAsked] = useState(null);

  const queued = useRef([]);
  useEffect(() => {
    setAsked(null);
    queued.current = [];
    if (!invited || !nodeId || isReflection !== undefined) return undefined;
    let alive = true;
    Promise.resolve()
      .then(() => api.get('/cohort/reflection/tracking', { params: { node: Number(nodeId) } }))
      .then((res) => { if (alive) setAsked(!!(res && res.data && res.data.tracking)); })
      .catch(() => {});
    return () => { alive = false; };
  }, [invited, nodeId, isReflection]);

  const active = invited && !!nodeId && (isReflection === undefined ? asked === true : !!isReflection);
  // The Voice page's question not answered yet: what happens meanwhile
  // waits for the answer (a recording can start before it comes).
  const waiting = invited && !!nodeId && isReflection === undefined && asked === null;

  const signal = useRef(null);
  signal.current = (kind) => {
    if (active) send(nodeId, kind);
    else if (waiting) queued.current.push(kind);
  };
  useEffect(() => {
    const kinds = queued.current;
    if (asked === null) return;
    queued.current = [];
    if (asked && active) kinds.forEach((kind) => send(nodeId, kind));
  }, [asked, active, nodeId]);

  // Voice: a recording starts; a reply is heard to its end.
  const lastPhase = useRef(phase);
  const lastHeard = useRef(heardCount);
  useEffect(() => {
    const before = lastPhase.current;
    lastPhase.current = phase;
    if (phase === 'recording' && before !== 'recording') signal.current('recording_started');
  }, [phase]);
  useEffect(() => {
    const before = lastHeard.current;
    lastHeard.current = heardCount;
    if (typeof heardCount === 'number' && typeof before === 'number' && heardCount > before) {
      signal.current('reply_heard');
    }
  }, [heardCount]);

  // Text: the first input in the reply form, once per node shown.
  const drafted = useRef(null);
  return useCallback(() => {
    if (!active || drafted.current === nodeId) return;
    drafted.current = nodeId;
    send(nodeId, 'draft_started');
  }, [active, nodeId]);
}

/** Whether the Text page's node is in a reflection thread, from its root. */
export function isReflectionThread(node) {
  if (!node) return false;
  const root = (node.ancestors && node.ancestors.length) ? node.ancestors[0] : node;
  return !!root && root.prompt_key === REFLECTION_PROMPT_KEY;
}
