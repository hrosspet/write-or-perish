import {
  useEffect, useMemo, useRef, useState,
} from 'react';
import { NOTHING, createChanges } from '../call/changes';

/**
 * What a live conversation changes, for the Voice page (call/changes.js):
 *   proposals, changes, isWaiting   to be shown (call/CallChanges)
 *   look(node, callId)  ask what the thread up to *node* changes
 *   edit(node, text), clear()
 */
export function useCallChanges() {
  const [shown, setShown] = useState(NOTHING);
  const isHere = useRef(true);
  const changes = useMemo(() => createChanges({
    onShow: (now) => { if (isHere.current) setShown(now); },
  }), []);
  useEffect(() => {
    isHere.current = true;
    return () => {
      isHere.current = false;
      changes.clear();
    };
  }, [changes]);
  return { ...shown, ...changes };
}
