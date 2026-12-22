import { useCallback, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import { OPEN_FAILED, openFirstReflection } from '../utils/freePeriod';
import { firstQuestionWaits } from '../utils/entryPrompt';

// Home for a person who signed up uninvited and has written nothing yet
// (Peter, 2026-12-22: "Normal Loore home page should be displayed, with
// this text inside the reflection"): its Voice and Text open the thread
// whose first message is the question Loore prepares for everyone (POST
// /api/free-period/reflection; no model call): Voice says it and then waits
// at the record button, Text shows it above the reply. *waits* false: the
// cards do what they always do.
export default function useFirstQuestion() {
  const { user, setUser } = useUser();
  const navigate = useNavigate();
  const [error, setError] = useState(null);
  const opening = useRef(false);

  const open = useCallback(async (mode) => {
    if (opening.current) return;
    opening.current = true;
    setError(null);
    try {
      const res = await openFirstReflection(mode);
      const data = (res && res.data) || {};
      // The question no longer waits, and its thread's node is known.
      if (data.free_period) setUser({ ...user, free_period: data.free_period });
      navigate((data.open && data.open[mode]) || `/node/${data.question_node_id}`);
    } catch (e) {
      const said = e && e.response && e.response.data && e.response.data.error;
      setError(typeof said === 'string' ? said : OPEN_FAILED);
    } finally {
      opening.current = false;
    }
  }, [user, setUser, navigate]);

  return { waits: firstQuestionWaits(user), open, error };
}
