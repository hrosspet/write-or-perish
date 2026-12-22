import React, { useCallback, useEffect, useRef, useState } from 'react';
import useAutosave from '../../hooks/useAutosave';
import {
  MAX_LINES, MAX_LINE_CHARS, OWN, TEXT, failText,
} from '../../utils/introductions';
import { AskFirst, GrowingText, SaveState } from './parts';

const SIDES = [['after', TEXT.sideAfter], ['has', TEXT.sideHas]];

let keys = 0;
const withKey = (line) => ({ ...line, key: (keys += 1) });
const newLine = (side) => withKey({ side, text: '', from: '', on: true });
// What goes to the server: an added line that is still empty is not one.
const plain = (lines) => lines
  .filter((l) => l.text.trim())
  .map(({ side, text, from, on }) => ({ side, text, from: from || '', on: !!on }));

/**
 * The lines as they are on the server now, when they were changed in
 * another tab or on another device. A line that is the same keeps its
 * field. *typing*: the text of the field that has the focus, or null;
 * while its line isn't among the new ones, everything stays.
 */
function takeOver(was, given, typing) {
  if (JSON.stringify(plain(was)) === JSON.stringify(plain(given))) return was;
  if (typing != null && !given.some((l) => l.text === typing)) return was;
  const rest = [...was];
  return given.map((line) => {
    const at = rest.findIndex((l) => l.side === line.side && l.text === line.text);
    return at < 0 ? withKey(line) : { ...line, key: rest.splice(at, 1)[0].key };
  });
}

function Line({ line, onChange, onLeave, focus }) {
  const ref = useRef(null);
  useEffect(() => { if (focus && ref.current) ref.current.focus(); }, [focus]);
  return (
    <li className="intro-line" data-on={line.on}>
      <GrowingText ref={ref} value={line.text} maxLength={MAX_LINE_CHARS}
        aria-label={line.side === 'after' ? TEXT.sideAfter : TEXT.sideHas}
        onChange={(e) => onChange({ text: e.target.value })} onBlur={onLeave}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.blur(); } }} />
      <div className="intro-line-foot">
        <span className="intro-note">{line.from ? TEXT.from(line.from) : ''}</span>
        {line.text.trim() && (
          <button type="button" className="intro-quiet" onClick={() => onChange({ on: !line.on }, true)}>
            {line.on ? TEXT.leaveOut : TEXT.useAgain}
          </button>
        )}
      </div>
    </li>
  );
}

/**
 * The lines, to be read, changed and left out before anything is compared.
 * Everything typed here saves by itself; "Look for somebody" waits for it.
 * `closed` stands in place of that button while no search can start: the
 * date of the next one, or why this account has none; '' leaves the place
 * empty (the page offers the search elsewhere). `saveFirst`, a ref, is
 * given the save, for a search that is started there. `failed`: why Loore
 * could not write them, said above whatever lines there are. With none
 * there is an empty one, for the person to write their own.
 */
export default function LinesEditor({
  lines: given, account, failed = null, closed = null, saveFirst, onSave, onSearch, onDraft,
}) {
  const saving = useAutosave(useCallback((value) => onSave(value), [onSave]), `${account} lines`);
  const [lines, setLines] = useState(() => {
    const open = (saving.kept || given).map(withKey);
    return open.length || !failed ? open : [newLine('after')];
  });
  const [added, setAdded] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Stays above the lines for the whole visit: were it gone at the first
  // save, what the person is writing would jump.
  const [problem] = useState(failed);
  const root = useRef(null);
  const [left, setLeft] = useState(0);

  const { flush, state, waiting } = saving;
  // What is typed here comes before what was changed elsewhere.
  useEffect(() => {
    if (waiting()) return;
    const at = document.activeElement;
    const typing = at && at.tagName === 'TEXTAREA' && root.current.contains(at) ? at.value : null;
    setLines((was) => takeOver(was, given, typing));
  }, [given, state, left, waiting]);

  useEffect(() => {
    if (!saveFirst) return undefined;
    saveFirst.current = flush;
    return () => { saveFirst.current = null; };
  }, [saveFirst, flush]);

  const put = (next, now = false) => {
    setLines(next);
    setError('');
    saving.changed(plain(next));
    if (now) saving.flush();
  };
  const change = (key, part, now) => put(
    lines.map((l) => (l.key === key ? { ...l, ...part } : l)), now);
  const leave = (line) => {
    // An emptied line is gone; one never written was never there.
    if (!line.text.trim()) setLines((was) => was.filter((l) => l.key !== line.key));
    saving.flush();
    setLeft((n) => n + 1);
  };
  const add = (side) => {
    const line = newLine(side);
    setLines([...lines, line]);
    setAdded(line.key);
  };

  const look = async () => {
    if (!plain(lines).some((l) => l.on)) {
      setError(OWN.noLineOn);
      return;
    }
    setBusy(true);
    setError('');
    if (await saving.flush()) {
      try {
        await onSearch();
      } catch (err) {
        setError(failText(err, OWN.searchNotStarted));
      }
    }
    setBusy(false);
  };
  const again = async () => {
    setBusy(true);
    setError('');
    try {
      // A save that arrived after the request would end the draft, and
      // without the draft these lines are all there is.
      if (await saving.flush()) {
        await onDraft();
        saving.forget();
      }
    } catch (err) {
      setError(failText(err, OWN.linesNotStarted));
    }
    setBusy(false);
  };
  const askAgain = (label, look = undefined) => (
    <AskFirst label={label} question={TEXT.againQuestion} yes={TEXT.againYes} no={TEXT.againNo}
      busy={busy} onYes={again} className={look} />
  );

  return (
    <section className="intro-lines" ref={root} aria-labelledby="intro-lines-heading">
      {problem && (
        <div className="intro-lines-failed">
          <p className="intro-text" role="alert">{problem}</p>
          {plain(lines).length ? askAgain(TEXT.tryAgain, 'intro-btn') : (
            <button type="button" className="intro-btn" onClick={again} disabled={busy}>{TEXT.tryAgain}</button>
          )}
        </div>
      )}
      <h2 id="intro-lines-heading" className="intro-statement intro-statement-small">{TEXT.linesHeading}</h2>
      <p className="intro-text">{TEXT.linesText}</p>
      <div className="intro-spread">
        {SIDES.map(([side, title]) => (
          <div key={side}>
            <h3>{title}</h3>
            <ul>
              {lines.filter((l) => l.side === side).map((line) => (
                <Line key={line.key} line={line} focus={added === line.key}
                  onChange={(part, now) => change(line.key, part, now)}
                  onLeave={() => leave(line)} />
              ))}
            </ul>
            {lines.length < MAX_LINES && (
              <button type="button" className="intro-quiet" onClick={() => add(side)}>{TEXT.addLine}</button>
            )}
          </div>
        ))}
      </div>
      <div className="intro-lines-end">
        {closed != null ? closed && <p className="intro-text">{closed}</p> : (
          <button type="button" className="intro-btn intro-btn-main" onClick={look} disabled={busy}>
            {TEXT.look}
          </button>
        )}
        {!problem && askAgain(TEXT.again)}
        <SaveState state={saving.state} onRetry={saving.flush} />
      </div>
      {error && <p className="intro-error" role="alert">{error}</p>}
    </section>
  );
}
