import { useCallback, useRef, useState } from 'react';
import { errandProblem } from '../utils/errands';

/** A press and its answer: until the answer is there a second press does
 * nothing, and when it did not work *problem* says so. */
export default function usePress() {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const waits = useRef(false);
  const press = useCallback(async (request) => {
    if (waits.current) return;
    waits.current = true;
    setBusy(true);
    setProblem('');
    try {
      await request();
    } catch (err) {
      setProblem(errandProblem(err));
    } finally {
      waits.current = false;
      setBusy(false);
    }
  }, []);
  return { busy, problem, press };
}
