import { useCallback, useEffect, useRef, useState } from 'react';
import { failText } from '../../utils/introductions';

/**
 * One request of a button at a time, and what to say when it failed.
 * `act(work, fallback)` resolves to whether it worked.
 */
export default function useAct() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  const act = useCallback(async (work, fallback) => {
    setBusy(true);
    setError('');
    try {
      await work();
      return true;
    } catch (err) {
      if (alive.current) setError(failText(err, fallback));
      return false;
    } finally {
      if (alive.current) setBusy(false);
    }
  }, []);
  return { busy, error, act };
}
