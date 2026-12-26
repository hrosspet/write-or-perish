import React, { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../api';
import StreamingMicButton from '../StreamingMicButton';
import useSubmitShortcut from '../../hooks/useSubmitShortcut';
import { useUser } from '../../contexts/UserContext';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff } from '../../utils/aiUsage';
import { errorText } from '../../utils/fixRequests';
import { discardRecording, recordingText } from '../../utils/leftRecording';

/**
 * "Not yet" and "It works", beside the copy (`open`) or on the request's page: what the person writes or says
 * goes to the people who build Loore when they press the button, and the
 * small print names all of it that anybody else can see.
 *
 * `recording` stands with the page (`setRecording`): while it is true, from
 * the start until the words are written down, nothing there may close this
 * panel, because the recorder would go with it.
 *
 * `recorded` stands with the page too: for each answer, the recordings whose
 * words are in its text. They go when it is sent. One that was left without
 * being sent is offered here again.
 */
const PANELS = {
  not_yet: {
    title: 'Not yet',
    ask: 'What is wrong? Write it, or record it.',
    askOpen: ' You can go on using the copy meanwhile.',
    send: 'Send “Not yet”',
    label: 'What is wrong',
  },
  works: {
    title: 'It works',
    ask: 'Anything to add? You can leave this empty.',
    send: 'Send “It works”',
    label: 'Anything to add',
  },
};

export default function AnswerPanel({
  request, version, verdict, text, setText, onSent, onClose, recording, setRecording, recorded, open = false,
}) {
  const { user } = useUser() || {};
  const panel = PANELS[verdict];
  const field = useRef(null);
  const before = useRef('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { if (field.current) field.current.focus(); }, [verdict]);
  useEffect(() => () => setRecording(false), [setRecording]);
  const [left, setLeft] = useState([]);
  const [recovering, setRecovering] = useState(false);
  const gone = useRef(false);
  useEffect(() => {
    gone.current = false;
    api.get(`/fix-requests/${request.id}/recordings`)
      .then((res) => {
        const here = [...recorded.works, ...recorded.not_yet];
        if (!gone.current) setLeft(res.data.recordings.filter((one) => !here.includes(one.session_id)));
      })
      .catch(() => { /* offered the next time */ });
    return () => { gone.current = true; };
  }, [request.id, recorded]);

  const may = !sending && !recording && (verdict === 'works' || !!text.trim());
  const send = () => {
    if (!may) return;
    setSending(true);
    setError('');
    api.post(`/fix-requests/${request.id}/answer`, {
      version_id: version.id, answer: verdict, text,
    })
      .then((res) => {
        // The recording was a way to write this text: nothing of it stays.
        recorded[verdict].splice(0).forEach((s) => {
          api.delete(`/drafts/streaming/${s}/discard`).catch(() => {});
        });
        onSent(res.data.request, verdict);
      })
      .catch((err) => {
        setSending(false);
        setError(errorText(err, "It couldn't be sent. Your text is still here; try again."));
      });
  };
  useSubmitShortcut(field, send, may);

  const add = (said) => setText(
    before.current + (before.current && said ? '\n\n' : '') + said);
  const recover = async () => {
    const [one, ...others] = left;
    before.current = text;
    setError('');
    setLeft(others);
    setRecovering(true);
    setRecording(true);
    const { text: said, problem, stays } = await recordingText(one, {
      onStart: () => {}, onText: add, isOver: () => gone.current,
    });
    if (gone.current) return;
    setRecovering(false);
    setRecording(false);
    if (said === null) {
      setText(before.current);
      if (stays) setLeft(left);
      setError(problem);
      return;
    }
    recorded[verdict].push(one.session_id);
    add(said);
    if (!said) setError("Loore didn't hear any words in this recording.");
  };
  const discard = async () => {
    const problem = await discardRecording(left[0].session_id);
    if (gone.current) return;
    setError(problem || '');
    if (!problem) setLeft((all) => all.slice(1));
  };
  // From the recorder's own state: an error of one part is no end of it.
  const phase = useRef('idle');
  const onRecorder = useCallback((state) => {
    phase.current = state;
    setRecording(['initializing', 'recording', 'finalizing'].includes(state));
  }, [setRecording]);
  const aiOff = accountAiOff(user);
  const sentence = request.public_sentences && request.public_sentences[verdict];
  return (
    <>
      <div className="try-side-head">
        <h2>{panel.title}</h2>
        <button type="button" onClick={onClose} disabled={recording}>Close</button>
      </div>
      <p>{panel.ask}{open && panel.askOpen}</p>
      <textarea
        ref={field}
        value={text}
        aria-label={panel.label}
        onChange={(e) => setText(e.target.value)}
        readOnly={recording}
      />
      {left.length > 0 && !recording && (
        <div className="asked-row" style={{ marginTop: '0.7rem' }}>
          <span className="try-small" style={{ marginTop: 0 }}>You recorded an answer here and didn&apos;t send it.</span>
          <button type="button" className="btn-plain" onClick={recover} disabled={sending}>Recover</button>
          <button type="button" className="btn-plain" onClick={discard} disabled={sending}>Discard</button>
        </div>
      )}
      <div className="asked-row" style={{ marginTop: '0.7rem' }}>
        <StreamingMicButton
          aiUsage="chat"
          label={`Answer ${request.id}`}
          disabled={aiOff || sending || recovering}
          disabledReason={aiOff ? ACCOUNT_AI_OFF_TEXT : ''}
          onRecordingStart={() => { before.current = text; }}
          onStateChange={onRecorder}
          onTranscriptUpdate={add}
          onComplete={(data) => {
            if (data && data.sessionId) recorded[verdict].push(data.sessionId);
            if (data && data.content) add(data.content);
          }}
          onError={(err) => {
            // The request that ends a recording failed: its words may never
            // come, and nobody has to wait for them.
            if (phase.current === 'finalizing' && err && err.config) {
              setRecording(false);
              setError("The rest of your recording couldn't be written down. Write what is missing, or "
                + 'record it again.');
            }
          }}
        />
        <button type="button" className="btn-main" onClick={send} disabled={!may}>
          {sending ? 'Sending…' : panel.send}
        </button>
      </div>
      {recording && (
        <p className="try-small" role="status">
          The other buttons wait until your recording is written down.
        </p>
      )}
      {error && <p className="asked-error" role="alert">{error}</p>}
      <p className="try-small">
        The people who build Loore get this text, and which of your requests it is
        about. Nobody looks into your copy.
      </p>
      {sentence && (
        <p className="try-small">
          On GitHub, where everybody can read it, appears only this, without your
          name: <q>{sentence}</q>
        </p>
      )}
    </>
  );
}
