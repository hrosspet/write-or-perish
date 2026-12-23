import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { diffWordsWithSpace } from 'diff';
import api from '../api';
import useEscapeKey from '../hooks/useEscapeKey';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import { refineWordDiffs } from '../utils/diff';
import DiffRows from './DiffRows';

// How far below the window a card may still be when its changes are asked
// for, so that they are there when it is scrolled to.
const ASK_AHEAD = '300px';

const FAILED = "Couldn't save this. Nothing was changed.";

const muted = {
  fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
  lineHeight: 1.6, color: 'var(--text-muted)',
};
const lineText = {
  fontFamily: 'var(--sans)', fontSize: '0.9rem', fontWeight: 300,
  lineHeight: 1.6, color: 'var(--text-secondary)',
};
const plainButton = {
  background: 'none', border: 'none', padding: '6px 0', cursor: 'pointer',
  fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
  color: 'var(--accent)', whiteSpace: 'nowrap',
};
const pageLink = {
  color: 'inherit', textDecoration: 'underline',
  textDecorationColor: 'var(--border-hover)', textUnderlineOffset: '3px',
};

// "  - **2026-12-28**: ..." as the page shows it, without its marks.
const LIST_MARK = /^\s*(?:#+\s+|(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?/;
export const withoutMarks = (line) => line.replace(LIST_MARK, '')
  .replace(/(\*\*|__)(.+?)\1/g, '$2').trim();

// A line Loore added words to: from the first new word on.
const changedPart = (oldLine, newLine) => {
  let start = 0;
  for (const part of diffWordsWithSpace(oldLine, newLine)) {
    if (part.added) break;
    if (!part.removed) start += part.value.length;
  }
  return start && start < newLine.length ? `… ${newLine.slice(start).trim()}` : newLine;
};

// The first line that is not a heading: a new page, or a new part of one,
// begins with its name.
// Blank lines between paragraphs are among the lines.
const firstSaid = (lines) => withoutMarks(lines.find((l) => l.trim() && !/^\s*#/.test(l)) || lines[0]);

function shortText(change) {
  const { type, lines, old_lines: old } = change;
  if (type === 'removed') return firstSaid(old);
  if (change.state !== 'changed' && type === 'replaced' && old.length === 1 && lines.length === 1) {
    return changedPart(withoutMarks(old[0]), withoutMarks(lines[0]));
  }
  return firstSaid(lines);
}

const VERB = { added: 'Added to', replaced: 'Changed in', removed: 'Removed from' };
const TAKE_OUT = {
  added: 'Take it out', replaced: 'Put the old words back', removed: 'Put it back',
};

function PageName({ change }) {
  return (
    <Link to={`/artifacts/${change.kind}`} style={pageLink}>{change.title}</Link>
  );
}

// The person's own words for the changed lines, edited as they stand in the
// page, blank lines included. Of a single line only the words are edited: its
// list mark and indentation stay.
function ChangeForm({ change, saving, onSave, onCancel }) {
  const one = change.lines.length === 1;
  const mark = one ? change.lines[0].match(LIST_MARK)[0] : '';
  const [text, setText] = useState(
    one ? change.lines[0].slice(mark.length) : change.lines.join('\n'));
  const fieldRef = useRef(null);
  const canSave = !!text.trim() && !saving;
  const save = () => onSave(one ? mark + text.replace(/\s*\n\s*/g, ' ').trim() : text);
  useSubmitShortcut(fieldRef, save, canSave);
  useEscapeKey(onCancel, !saving);
  useEffect(() => {
    const el = fieldRef.current;
    // As high as the text, on a phone too, up to about ten lines.
    if (el.scrollHeight > el.clientHeight) {
      el.style.height = `${Math.min(el.scrollHeight + 2, 260)}px`;
    }
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, []);
  return (
    <div>
      <textarea
        ref={fieldRef}
        aria-label={`Change this in ${change.title}`}
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={2}
        style={{
          ...lineText, width: '100%', boxSizing: 'border-box', margin: '4px 0',
          padding: '8px 10px', borderRadius: '6px', color: 'var(--text-primary)',
          backgroundColor: 'var(--bg-input)', border: '1px solid var(--border)', resize: 'vertical',
        }}
      />
      <div style={{ display: 'flex', gap: '20px' }}>
        <button type="button" onClick={save} disabled={!canSave} style={plainButton}>Save</button>
        <button
          type="button" onClick={onCancel} disabled={saving}
          style={{ ...plainButton, color: 'var(--text-muted)' }}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

// The changed text: one line, cut where it ends, which opens to all of it.
function ChangedText({ change }) {
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  const textRef = useRef(null);
  const several = change.lines.length + (change.type === 'removed' ? change.old_lines.length : 0) > 1;
  const partly = change.state !== 'changed' && change.type === 'replaced';
  useLayoutEffect(() => {
    if (open) return undefined;
    const measure = () => {
      const el = textRef.current;
      if (el) setCut(el.scrollWidth > el.clientWidth + 1);
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [open, change]);
  if (open) {
    return (
      <button
        type="button" aria-expanded="true" title="Show less" onClick={() => setOpen(false)}
        style={{
          ...lineText, display: 'block', width: '100%', textAlign: 'left',
          background: 'none', border: 'none', padding: 0, cursor: 'pointer',
        }}
      >
        {partly || change.type === 'removed' ? (
          <DiffRows rows={refineWordDiffs([
            ...change.old_lines.map((text) => ({ type: 'del', text })),
            ...change.lines.map((text) => ({ type: 'add', text })),
          ].filter((row) => row.text.trim()))} />
        ) : change.lines.map((line, i) => (
          <span
            key={i}
            style={{
              display: 'block', minHeight: '0.6em', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
            }}
          >
            {withoutMarks(line)}
          </span>
        ))}
      </button>
    );
  }
  const style = {
    ...lineText, display: 'block', width: '100%', textAlign: 'left', padding: 0,
    background: 'none', border: 'none', overflow: 'hidden', textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    ...(change.type === 'removed' && { textDecoration: 'line-through', color: 'var(--text-muted)' }),
  };
  if (!cut && !several && !partly) {
    return <span ref={textRef} style={style}>{shortText(change)}</span>;
  }
  return (
    <button
      ref={textRef} type="button" aria-expanded="false" title="Show all of it"
      onClick={() => setOpen(true)} style={{ ...style, cursor: 'pointer' }}
    >
      {shortText(change)}
    </button>
  );
}

function Change({ change, onAct }) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const act = async (action, text) => {
    setSaving(true);
    setError('');
    const failed = await onAct(change, action, text);
    setSaving(false);
    setError(failed || '');
    if (!failed) setEditing(false);
  };
  const cancel = useCallback(() => setEditing(false), []);
  const button = (label, action) => (
    <button type="button" disabled={saving} onClick={() => act(action)} style={plainButton}>
      {label}
    </button>
  );
  const { state, type } = change;
  const readers = change.private ? ', which no other user can read' : '';
  const isOpen = state === 'stands' || (state === 'changed' && change.lines.length > 0);

  let said;
  if (state === 'gone') {
    said = <>Loore changed <PageName change={change} /> here. It has changed again since.</>;
  } else if (state === 'taken_out') {
    said = type === 'added'
      ? <>Taken out of <PageName change={change} />. The page's history still has it.</>
      : <>Put back in <PageName change={change} />.</>;
  } else if (state === 'changed') {
    said = <>Changed by you in <PageName change={change} />{readers}</>;
  } else {
    said = <>{VERB[type]} <PageName change={change} />{readers}</>;
  }
  return (
    <div data-testid="loore-change" style={{ marginBottom: '6px' }}>
      <div style={muted}>{said}</div>
      {editing ? (
        <ChangeForm
          change={change} saving={saving}
          onSave={(text) => act('change', text)} onCancel={cancel}
        />
      ) : (
        <>
          {isOpen && <ChangedText change={change} />}
          {(state === 'stands' || change.can_undo) && (
            <div style={{ display: 'flex', gap: '20px' }}>
              {state === 'stands' && button(TAKE_OUT[type], 'take_out')}
              {state === 'stands' && type !== 'removed' && (
                <button
                  type="button" disabled={saving}
                  onClick={() => { setError(''); setEditing(true); }} style={plainButton}
                >
                  Change
                </button>
              )}
              {state !== 'stands' && button('Undo', 'undo')}
            </div>
          )}
        </>
      )}
      {error && (
        <div role="alert" style={{ ...muted, color: 'var(--error)' }}>{error}</div>
      )}
    </div>
  );
}

// As the changes first stand here: what can still be taken out comes first,
// and a page that has changed since is named once.
const inOrder = (changes) => {
  const standing = changes.filter((c) => c.state !== 'gone');
  const gone = changes.filter((c, i) => c.state === 'gone'
    && changes.findIndex((o) => o.state === 'gone' && o.kind === c.kind) === i);
  return [...standing, ...gone];
};
const isSame = (a, b) => a.version_id === b.version_id && a.number === b.number;

/**
 * What Loore changed by itself in a reply, under the reply that announces it
 * (A.242, LOORE_CHANGES_V1; backend/utils/loore_changes): the changed line
 * as it stands in the page now, with "Take it out" and "Change". Of several
 * the first, and "2 more". For the reply's owner; the words come by their
 * own request when the card comes near the window, never with the thread.
 */
export default function LooreChanges({ nodeId, style }) {
  const [changes, setChanges] = useState(null);
  const [all, setAll] = useState(false);
  const [near, setNear] = useState(typeof IntersectionObserver === 'undefined');
  const boxRef = useRef(null);
  // After an action every change keeps its place, whatever became of it.
  const update = (now) => setChanges((shown) => shown
    .map((c) => now.find((n) => isSame(n, c))).filter(Boolean));

  useEffect(() => {
    if (near) return undefined;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) setNear(true);
    }, { rootMargin: ASK_AHEAD });
    observer.observe(boxRef.current);
    return () => observer.disconnect();
  }, [near]);

  useEffect(() => {
    if (!near) return undefined;
    let cancelled = false;
    api.get(`/loore-changes/${nodeId}`)
      .then((res) => { if (!cancelled) setChanges(inOrder(res.data.changes || [])); })
      // "Actions taken" on the reply's page still has them.
      .catch(() => { if (!cancelled) setChanges([]); });
    return () => { cancelled = true; };
  }, [near, nodeId]);

  // Returns what to say when it could not be done, else null.
  const act = async (change, action, text) => {
    try {
      const res = await api.post(
        `/loore-changes/${nodeId}/${change.version_id}/${change.number}`,
        { action, ...(text !== undefined && { text }) });
      update(res.data.changes);
      window.dispatchEvent(new CustomEvent('loore_artifacts_changed'));
      return null;
    } catch (err) {
      const data = err.response?.data;
      if (data?.changes) update(data.changes);
      return data?.error || FAILED;
    }
  };

  const shown = all ? changes : changes?.slice(0, 1);
  const more = changes ? changes.length - (shown?.length || 0) : 0;
  return (
    <div ref={boxRef} data-testid="loore-changes">
      {changes?.length > 0 && (
        <div style={{ borderLeft: '2px solid var(--border)', paddingLeft: '14px', ...style }}>
          {shown.map((change) => (
            <Change
              key={`${change.version_id}-${change.number}`} change={change} onAct={act}
            />
          ))}
          {more > 0 && (
            <button
              type="button" onClick={() => setAll(true)}
              style={{ ...plainButton, color: 'var(--text-muted)' }}
            >
              {more} more
            </button>
          )}
        </div>
      )}
    </div>
  );
}
