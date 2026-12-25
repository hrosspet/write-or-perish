import { useCallback, useState } from 'react';
import { useAppDialogOpen } from '../contexts/AppDialogContext';

// Home shows one line at a time, in this order:
//  1. A person: they wrote in a thread of two, then somebody who waits for an
//     answer to an introduction. These two are lines on Home itself.
//  2. What the person sent for and waits for: a fix that is ready to try, an
//     errand that is back.
//  3. Loore's own line, the look back on the year. Nobody waits for it, so
//     after anything of 1 or 2 it comes only at the next visit, also when the
//     message was read by then.
// An introduction, a shared entry and all of 2 are told in the window "While
// you were away", which opens over Home. A visit is one load of the app, as
// for the updates (hooks/useSessionUpdates).

const BEFORE_LOORES_OWN = [
  'introduction_request', 'introduction_made', 'circle_share',
  'fix_ready_to_try', 'errand',
];

// Who had such a message in this visit.
let told = null;

export function holdOwnLine(username) { told = username; }

export function noteUpdates(updates, username) {
  if ((updates?.notifications || []).some((n) => BEFORE_LOORES_OWN.includes(n.type))) {
    holdOwnLine(username);
  }
}

/**
 * The lines on Home, asked for one after the other. *onThread* goes to
 * HomeThreadLine and hears what the server answered. *requestTurn* is true
 * when nobody wrote in a thread of two: then HomeRequestLine is asked, and
 * *onRequest* hears its answer. *ownTurn* is true when Loore's own line may
 * stand on Home: both answers are there, and nothing that comes before it was
 * told in this visit.
 */
export function useHomeLine(user) {
  useAppDialogOpen(); // the updates opened: look at `told` again
  const name = user?.username;
  const [said, setSaid] = useState({}); // which line there is; undefined before the answer
  const hear = useCallback((which, line) => {
    if (line) holdOwnLine(name);
    setSaid((before) => ({ ...before, [which]: !!line }));
  }, [name]);
  const onThread = useCallback((line) => hear('thread', line), [hear]);
  const onRequest = useCallback((line) => hear('request', line), [hear]);
  const noThread = !user?.circles_enabled || said.thread === false;
  const requestTurn = noThread && !!user?.introductions_available;
  const ownTurn = noThread && (!requestTurn || said.request === false)
    && !(name && told === name);
  return { onThread, requestTurn, onRequest, ownTurn };
}
