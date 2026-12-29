import { useState, useEffect, useCallback, useRef } from 'react';
import api from '../api';
import { discardRecording } from '../utils/leftRecording';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';
import { AUDIO_ARRIVED, isRecordedHere } from '../utils/unsentAudio';

// A recording that another tab or device holds is offered in Voice only to
// go on recording it here, which needs its audio format. One that was left
// behind is offered in any case: it can be discarded too.
const canGoOnHere = ({ live_elsewhere: elsewhere, streaming_mime_type: format }) => !elsewhere
  || (typeof MediaRecorder !== 'undefined'
    && MediaRecorder.isTypeSupported(format || 'audio/webm'));

/**
 * The recordings that were left unfinished, whatever thread they belong to,
 * looked up when the page opens: Voice offers them one after the other, but
 * none that this page still sends. They are looked up again when the last
 * audio of one, which this browser still had, has reached Loore; not in the
 * middle of a conversation.
 *
 * @returns {Object}
 *   - interruptedDraft: the one on offer, or null
 *   - checked: whether the server has answered
 *   - checkInterrupted(): look them up again now
 *   - problem: a sentence that says why a Discard did not work, or null
 *   - handleDiscard(): discard it, then offer the next one
 *   - leaveThere(): offer the next one, and leave this one where it is
 *   - clearInterrupted(): offer nothing more while this page is open
 *   - setAtStart(atStart): Voice says whether it waits for a first turn
 */
export function useInterruptedRecovery() {
  const [recordings, setRecordings] = useState([]);
  const [checked, setChecked] = useState(false);
  const [problem, setProblem] = useState(null);
  const atStartRef = useRef(true);
  const arrivedRef = useRef(false);
  // The ones the person is done with here.
  const doneRef = useRef(new Set());

  const check = useCallback(async () => {
    try {
      // The key says that this page knows `live_elsewhere`.
      const res = await api.get('/drafts/interrupted', {
        params: { device_key: RECORDING_DEVICE_KEY },
      });
      const found = res.data.filter((one) => canGoOnHere(one)
        && !doneRef.current.has(one.session_id) && !isRecordedHere(one.session_id));
      // The one on offer stays in its place.
      setRecordings((shown) => {
        const isShown = (one) => shown.some((other) => other.session_id === one.session_id);
        return [...found.filter(isShown), ...found.filter((one) => !isShown(one))];
      });
    } catch (_) { /* no interrupted drafts */ }
    setChecked(true);
  }, []);

  const checkArrived = useCallback(() => {
    if (!arrivedRef.current || !atStartRef.current) return;
    arrivedRef.current = false;
    check();
  }, [check]);

  const setAtStart = useCallback((atStart) => {
    atStartRef.current = atStart;
    checkArrived();
  }, [checkArrived]);

  useEffect(() => {
    check();
    const onArrived = () => {
      arrivedRef.current = true;
      checkArrived();
    };
    window.addEventListener(AUDIO_ARRIVED, onArrived);
    return () => window.removeEventListener(AUDIO_ARRIVED, onArrived);
  }, [check, checkArrived]);

  const interruptedDraft = recordings[0] || null;
  const sessionId = interruptedDraft?.session_id;

  const leaveThere = useCallback(() => {
    setProblem(null);
    doneRef.current.add(sessionId);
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
    recordings.forEach((one) => doneRef.current.add(one.session_id));
    setRecordings([]);
  }, [recordings]);

  return {
    interruptedDraft,
    checked,
    checkInterrupted: check,
    problem,
    handleDiscard,
    leaveThere,
    clearInterrupted,
    setAtStart,
  };
}
