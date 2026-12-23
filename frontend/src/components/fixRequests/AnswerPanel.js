import React, { useEffect, useRef, useState } from 'react';
import api from '../../api';
import StreamingMicButton from '../StreamingMicButton';
import useSubmitShortcut from '../../hooks/useSubmitShortcut';
import { useUser } from '../../contexts/UserContext';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff } from '../../utils/aiUsage';
import { errorText } from '../../utils/fixRequests';

/**
 * "Not yet" and "It works", beside the copy (`open`) or on the request's page: what the person writes or says
 * goes to the people who build Loore when they press the button, and the
 * small print names all of it that anybody else can see.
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
  request, version, verdict, text, setText, onSent, onClose, open = false,
}) {
  const { user } = useUser() || {};
  const panel = PANELS[verdict];
  const field = useRef(null);
  const before = useRef('');
  const sessions = useRef([]);
  const [recording, setRecording] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { if (field.current) field.current.focus(); }, [verdict]);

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
        sessions.current.forEach((s) => {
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
  const aiOff = accountAiOff(user);
  const sentence = request.public_sentences && request.public_sentences[verdict];
  return (
    <>
      <div className="try-side-head">
        <h2>{panel.title}</h2>
        <button type="button" onClick={onClose}>Close</button>
      </div>
      <p>{panel.ask}{open && panel.askOpen}</p>
      <textarea
        ref={field}
        value={text}
        aria-label={panel.label}
        onChange={(e) => setText(e.target.value)}
        readOnly={recording}
      />
      <div className="asked-row" style={{ marginTop: '0.7rem' }}>
        <StreamingMicButton
          aiUsage="chat"
          disabled={aiOff || sending}
          disabledReason={aiOff ? ACCOUNT_AI_OFF_TEXT : ''}
          onRecordingStart={() => {
            before.current = text;
            setRecording(true);
          }}
          onTranscriptUpdate={add}
          onComplete={(data) => {
            setRecording(false);
            if (data && data.sessionId) sessions.current.push(data.sessionId);
            if (data && data.content) add(data.content);
          }}
          onError={() => setRecording(false)}
        />
        <button type="button" className="btn-main" onClick={send} disabled={!may}>
          {sending ? 'Sending…' : panel.send}
        </button>
      </div>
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
