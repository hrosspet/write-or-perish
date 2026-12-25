import { useState, useEffect, useCallback } from 'react';
import api from '../api';
import { discardRecording } from '../utils/leftRecording';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';

// A recording that another tab or device holds is offered in Voice only to
// go on recording it here, which needs its audio format. One that was left
// behind is offered in any case: it can be discarded too.
const canGoOnHere = ({ live_elsewhere: elsewhere, streaming_mime_type: format }) => !elsewhere
  || (typeof MediaRecorder !== 'undefined'
    && MediaRecorder.isTypeSupported(format || 'audio/webm'));

/**
 * The recordings that were left unfinished, whatever thread they belong to,
 * looked up when the page opens: Voice offers them one after the other.
 *
 * @returns {Object}
 *   - interruptedDraft: the one on offer, or null
 *   - checked: whether the server has answered
 *   - problem: a sentence that says why a Discard did not work, or null
 *   - handleDiscard(): discard it, then offer the next one
 *   - leaveThere(): offer the next one, and leave this one where it is
 *   - clearInterrupted(): offer nothing more while this page is open
 */
export function useInterruptedRecovery() {
  const [recordings, setRecordings] = useState([]);
  const [checked, setChecked] = useState(false);
  const [problem, setProblem] = useState(null);

  useEffect(() => {
    const checkInterrupted = async () => {
      try {
        // The key says that this page knows `live_elsewhere`.
        const res = await api.get('/drafts/interrupted', {
          params: { device_key: RECORDING_DEVICE_KEY },
        });
        setRecordings(res.data.filter(canGoOnHere));
      } catch (_) { /* no interrupted drafts */ }
      setChecked(true);
    };
    checkInterrupted();
  }, []);

  const interruptedDraft = recordings[0] || null;
  const sessionId = interruptedDraft?.session_id;

  const leaveThere = useCallback(() => {
    setProblem(null);
    setRecordings((all) => all.filter((one) => one.session_id !== sessionId));
  }, [sessionId]);

  const handleDiscard = useCallback(async () => {
    if (!sessionId) return;
    setProblem(null);
    const refused = await discardRecording(sessionId);
    if (refused) setProblem(refused);
    else leaveThere();
  }, [sessionId, leaveThere]);

  const clearInterrupted = useCallback(() => {
    setProblem(null);
    setRecordings([]);
  }, []);

  return {
    interruptedDraft,
    checked,
    problem,
    handleDiscard,
    leaveThere,
    clearInterrupted,
  };
}
