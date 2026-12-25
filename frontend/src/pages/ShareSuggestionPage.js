import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import api from '../api';
import MarkdownBody from '../components/MarkdownBody';
import WhoGetsIt from '../components/WhoGetsIt';
import isOut from '../utils/shareIsOut';
import { formatLongDate } from '../utils/date';
import { onPageReturn } from '../utils/pageReturn';
import {
  countWords, errorOf, foldLong, namesSentences, whyItStays,
} from '../utils/shareSuggestions';
import '../components/shareSuggestions.css';

const SAVE_AFTER_MS = 700;

// A name or two needs no reason behind it; a sentence does.
const saysWhy = (text) => countWords(text) > 3;
const IN_TEXT = { all: 'This stands in the text.', part: 'Part of this stands in the text.' };

function Segment({ segment }) {
  const [open, setOpen] = useState(false);
  if (segment.kind === 'used') return <span className="share-used">{segment.text}</span>;
  if (segment.kind === 'stays') {
    const why = whyItStays(segment.why);
    return (
      <>
        <mark className="share-stays" title={`Should stay with you: ${why}`}>
          {segment.parts ? segment.parts.map((p, i) => (p.in_text
            ? <span key={i} className="share-used">{p.text}</span>
            : <React.Fragment key={i}>{p.text}</React.Fragment>)) : segment.text.trimEnd()}
        </mark>
        {saysWhy(segment.text) && <span className="share-why">{` ${why}`}</span>}
        {segment.in_text && <> <span className="share-why share-in-text">{IN_TEXT[segment.in_text]}</span></>}
        {segment.text.slice(segment.text.trimEnd().length)}
      </>
    );
  }
  const folded = open ? null : foldLong(segment.text);
  if (!folded) return <span>{segment.text}</span>;
  return (
    <span>
      {folded.head}
      <button type="button" className="share-quiet share-fold" onClick={() => setOpen(true)}>
        Show {folded.words} more words that were left out
      </button>
      {folded.tail}
    </span>
  );
}

function Source({ source }) {
  return (
    <article className="share-source">
      <h3>
        <Link to={`/node/${source.id}`}>
          {formatLongDate(`${source.date}T12:00:00Z`, { timeZone: 'UTC' })}
        </Link>
        {!source.used && <span className="share-source-none">nothing of it is in the text word for word</span>}
      </h3>
      <p>{source.segments.map((s, i) => <Segment key={i} segment={s} />)}</p>
    </article>
  );
}

// The text that would leave, as it would be read, or open for changes.
// What the person writes is saved while they write.
function Sheet({ suggestion, locked, onSaved, settleRef }) {
  const { id, piece, original } = suggestion;
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(piece);
  const [mine, setMine] = useState(null);   // what they had, while Loore's is back
  const [state, setState] = useState('');   // '' | 'saving' | 'saved' | a sentence
  const [copied, setCopied] = useState('');
  const box = useRef(null);
  const waiting = useRef(null);             // { timer, text } not saved yet
  const saved = useRef(piece);

  const lastSave = useRef(Promise.resolve());  // one after the other, in the order they were typed
  const store = useCallback(async (value) => {
    if (!value.trim()) { setState('An empty text is not saved.'); return; }
    if (value === saved.current) { setState(''); return; }
    setState('saving');
    try {
      const { data } = await api.put(`/share-suggestions/${id}/text`, { text: value });
      saved.current = value;
      onSaved(value, data);
      setState(waiting.current ? 'saving' : 'saved');
    } catch (err) {
      setState(errorOf(err, 'Your change could not be saved. It is still here: change it again to try once more.'));
    }
  }, [id, onSaved]);
  const save = useCallback((value) => {
    waiting.current = null;
    lastSave.current = lastSave.current.then(() => store(value));
    return lastSave.current;
  }, [store]);
  const flush = useCallback(() => {
    if (!waiting.current) return lastSave.current;
    clearTimeout(waiting.current.timer);
    return save(waiting.current.text);
  }, [save]);
  // Before the text is kept or given: saved, and shown as it will be read.
  useEffect(() => {
    settleRef.current = async () => {
      await flush();
      const ok = text === saved.current;
      if (ok) setEditing(false);
      return { text, saved: ok };
    };
  });
  // Leaving the page saves what was typed last.
  const flushRef = useRef(flush);
  useEffect(() => { flushRef.current = flush; });
  useEffect(() => () => flushRef.current(), []);

  const change = (value) => {
    setText(value);
    clearTimeout(waiting.current?.timer);
    waiting.current = { text: value, timer: setTimeout(() => save(value), SAVE_AFTER_MS) };
  };
  useEffect(() => {
    if (!editing || !box.current) return;
    box.current.style.height = 'auto';
    box.current.style.height = `${box.current.scrollHeight + 2}px`;
  }, [editing, text]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied('Copied');
    } catch (err) {
      setCopied('Copying did not work here. You can select the text.');
    }
  };
  const swap = () => {
    if (mine === null) { setMine(text); change(original); } else { change(mine); setMine(null); }
  };

  return (
    <>
      <div className="share-sheet">
        {editing ? (
          <textarea
            ref={box} value={text} aria-label="The text that would leave" autoFocus
            onChange={(e) => { setMine(null); change(e.target.value); }}
          />
        ) : (
          <MarkdownBody>{text}</MarkdownBody>
        )}
      </div>
      <div className="share-row share-sheet-row">
        {!locked && (
          <button
            type="button" className="share-quiet"
            onClick={() => { if (editing) flush(); setEditing(!editing); }}
          >
            {editing ? 'Done' : 'Change the text'}
          </button>
        )}
        {editing && original && (mine !== null || text !== original) && (
          <button type="button" className="share-quiet" onClick={swap}>
            {mine === null ? 'Put back what Loore wrote' : 'Put back what I wrote'}
          </button>
        )}
        <button type="button" className="share-quiet" onClick={copy}>Copy the text</button>
        <a href="#stays-here" className="share-quiet share-below">What stays with you</a>
        <span className="share-state" role="status">
          {state === 'saving' ? 'Saving' : state === 'saved' ? 'Saved' : state || copied}
        </span>
      </div>
    </>
  );
}

/**
 * One thing Loore found to give: what would leave, for whom, and beside
 * it the person's own entries with what stays. Nothing here publishes;
 * a kept draft gets its own step for who reads it.
 */
export default function ShareSuggestionPage() {
  const { id } = useParams();
  const [suggestion, setSuggestion] = useState(null);
  const [giving, setGiving] = useState(null);    // { share, canPeople, canPublish }
  const [error, setError] = useState('');
  const [missing, setMissing] = useState('');
  const [busy, setBusy] = useState(false);

  const loadShare = useCallback(async (draftId) => {
    const { data } = await api.get('/share');
    const share = data.shares.find((s) => s.id === draftId);
    setGiving(share ? {
      share, canPeople: data.can_give_to_people, canPublish: data.can_publish,
    } : null);
  }, []);
  // In another window it may have been given, or taken back.
  const draftId = suggestion?.share_draft_id;
  useEffect(() => (draftId
    ? onPageReturn(() => { loadShare(draftId).catch(() => {}); }) : undefined), [draftId, loadShare]);
  const load = useCallback(async () => {
    try {
      const { data } = await api.get(`/share-suggestions/${id}`);
      if (data.share_draft_id) await loadShare(data.share_draft_id);
      setSuggestion(data);
    } catch (err) {
      setMissing(errorOf(err, 'This could not be loaded.'));
    }
  }, [id, loadShare]);
  useEffect(() => { load(); }, [load]);

  const act = async (work) => {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (err) {
      setError(errorOf(err));
    }
    setBusy(false);
  };
  const settle = useRef(null);
  const keep = () => act(async () => {
    if (!(await settle.current()).saved) return;  // the page says why, under the text
    const { data } = await api.post(`/share-suggestions/${id}/keep`);
    await loadShare(data.share_draft_id);
    setSuggestion((s) => ({ ...s, state: 'kept', share_draft_id: data.share_draft_id }));
  });
  const move = (step, state) => act(async () => {
    await api.post(`/share-suggestions/${id}/${step}`);
    setSuggestion((s) => ({ ...s, state }));
  });
  const onSaved = useCallback((piece, { look_over: lookOver, sources }) => setSuggestion((s) => ({
    ...s, look_over: lookOver, sources: sources || s.sources, piece, original: s.original || s.piece,
  })), []);

  const back = <Link to="/share" className="share-back">Back to Share</Link>;
  if (missing) {
    return (
      <div className="share-page">
        {back}
        <p className="share-note" role="alert">{missing}</p>
      </div>
    );
  }
  if (!suggestion) return <div className="share-page">{back}</div>;

  if (suggestion.state === 'put_away') {
    return (
      <div className="share-page">
        {back}
        <h1 className="share-put-title">{suggestion.title}</h1>
        <p className="share-note">
          You put this away. Loore will not suggest it again, nor anything close to it.
        </p>
        <button type="button" className="share-quiet" onClick={() => move('bring-back', 'new')} disabled={busy}>
          Bring it back
        </button>
        {error && <p className="share-note share-warn" role="alert">{error}</p>}
      </div>
    );
  }

  const { sources, names } = suggestion;
  const out = isOut(giving?.share);
  const stays = sources.some((s) => s.segments.some((x) => x.kind === 'stays'));
  return (
    <div className="share-page">
      {back}
      <div className="share-columns">
        <section aria-labelledby="would-leave">
          <h2 id="would-leave">
            {giving?.share.unknown ? 'The text' : out ? 'What left' : 'What would leave'}
          </h2>
          <Sheet key={out ? 'out' : 'in'} suggestion={suggestion} locked={out} onSaved={onSaved} settleRef={settle} />
          {suggestion.about_own && <p className="share-note">{suggestion.about_own}</p>}
          {namesSentences(names, suggestion.look_over).map((s) => (
            <p key={s.text} className={s.warn ? 'share-note share-warn' : 'share-note'} role="status">{s.text}</p>
          ))}

          {(suggestion.for_whom || suggestion.why) && (
            <div className="share-for">
              <h2>Who it could help</h2>
              <p>{suggestion.for_whom}</p>
              <p>{suggestion.why}</p>
            </div>
          )}

          {giving ? (
            <div className="share-decide">
              <h2>Who gets it?</h2>
              <WhoGetsIt
                share={giving.share} canPeople={giving.canPeople} canPublish={giving.canPublish}
                settle={() => settle.current()}
                onChanged={(share) => (share ? setGiving((g) => ({ ...g, share })) : load())}
              />
            </div>
          ) : (
            <div className="share-decide">
              <div className="share-row">
                <button type="button" className="share-do" onClick={keep} disabled={busy}>Keep as a draft</button>
                <button type="button" className="share-other" onClick={() => move('put-away', 'put_away')} disabled={busy}>
                  Not this
                </button>
              </div>
              <p className="share-note">A draft is still only yours. Who gets it is the next step.</p>
            </div>
          )}
          {error && <p className="share-note share-warn" role="alert">{error}</p>}
        </section>

        <section aria-labelledby="stays-here">
          <h2 id="stays-here">What stays with you</h2>
          {sources.length > 0 && (
            <p className="share-note">
              The entries it was made from. No other user sees them. What is{' '}
              <span className="share-used">underlined</span> stands in the text in the same words.
              {stays && <> What is <mark className="share-stays">marked</mark> should stay with you.</>}
              {' '}The rest was left out or put into other words.
            </p>
          )}
          {suggestion.sources_gone > 0 && (
            <p className="share-note">
              {suggestion.sources_gone === 1 ? 'One entry' : `${suggestion.sources_gone} entries`} it was made
              from {suggestion.sources_gone === 1 ? 'is' : 'are'} deleted or set to None since.
            </p>
          )}
          {sources.map((s) => <Source key={s.id} source={s} />)}
        </section>
      </div>
    </div>
  );
}
