import React, { useEffect, useId, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import NodeOpeningSpinner from '../components/NodeOpeningSpinner';
import useNodePrefetch from '../hooks/useNodePrefetch';
import useSubmitShortcut, { submitShortcutHint } from '../hooks/useSubmitShortcut';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff } from '../utils/aiUsage';
import { notifySpendBlocked } from '../utils/spendCap';
import { noteSkippedReply } from '../utils/subscription';
import { replySkippedForLength } from '../utils/threadLength';
import { meetInText, refusalText } from './alchemy';
import { meetingQuestion } from './meeting';

/**
 * The start of a meeting: its question, and the two ways to answer it. By
 * voice opens the Voice page for this walk; in text opens a writing box
 * here, which starts the thread and goes to it.
 */
export default function AlchemyMeet({ path }) {
  const navigate = useNavigate();
  const { user, markHasOwnEntries } = useUser() || {};
  const { addToast } = useToast();
  const [writing, setWriting] = useState(false);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const fieldRef = useRef(null);
  const questionId = useId();
  const { pending: opening, openNode } = useNodePrefetch();

  useEffect(() => {
    if (writing && fieldRef.current) fieldRef.current.focus();
  }, [writing]);

  const canSend = !!text.trim() && !busy;
  const send = async () => {
    if (!canSend) return;
    setBusy(true);
    setError('');
    try {
      const { data } = await meetInText(path.id, text.trim());
      if (markHasOwnEntries) markHasOwnEntries();
      // Saved, but no reply is coming: said as Text mode says it.
      if (data.spend_capped) {
        notifySpendBlocked(data.spend_cap_lifts_on, data.spend_cap_lifts_with_payment);
      }
      noteSkippedReply(data);
      if (data.llm_error && !replySkippedForLength(data)) addToast(data.llm_error, 10000);
      // As Text mode opens a new thread: on the person's own words, with
      // the reply still being written.
      const node = data.node_id || data.thread_id;
      const reply = data.task_node_id;
      openNode(node, () => navigate(`/node/${node}${reply ? `?awaitLlm=${reply}` : ''}`));
    } catch (err) {
      setError(refusalText(err, 'The session did not start. Your words are still here: try again.'));
      setBusy(false);
    }
  };
  useSubmitShortcut(fieldRef, send, canSend);

  const byVoice = () => navigate(`/voice?alchemy=${path.id}`);

  return (
    <section className="alchemy-meet" aria-labelledby={questionId}>
      <h2 id={questionId}>{meetingQuestion(path)}</h2>
      {accountAiOff(user) ? <p className="alchemy-text">{ACCOUNT_AI_OFF_TEXT}</p> : writing ? (
        <>
          <textarea
            ref={fieldRef}
            className="alchemy-field alchemy-meet-field"
            rows={5}
            value={text}
            onChange={(e) => setText(e.target.value)}
            aria-labelledby={questionId}
            readOnly={busy}
          />
          {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
          <div className="alchemy-buttons">
            <button
              type="button" className="alchemy-button" onClick={send}
              disabled={!canSend} title={submitShortcutHint()}
            >
              {busy ? 'Sending…' : 'Send'}
            </button>
            <button type="button" className="alchemy-quiet" onClick={byVoice} disabled={busy}>
              Speak instead
            </button>
          </div>
        </>
      ) : (
        <div className="alchemy-buttons">
          <button type="button" className="alchemy-button" onClick={byVoice}>Answer by voice</button>
          <button type="button" className="alchemy-button" onClick={() => setWriting(true)}>Answer in text</button>
        </div>
      )}
      {opening && <NodeOpeningSpinner />}
    </section>
  );
}
