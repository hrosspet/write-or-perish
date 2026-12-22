import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import useEscapeKey from '../hooks/useEscapeKey';
import usePairMovement from './usePairMovement';
import { changeStep, refusalText } from './alchemy';

/** In the place of the book's words, while the passage's lock is closed. */
function LockedAgain({ pair }) {
  if (!pair.locked) return null;
  return (
    <p className="alchemy-small alchemy-locked-again">
      Locked at the moment. “What is locked, and why”, below, says what opens it.
    </p>
  );
}

/** A section of the book, linked to where the author keeps it. */
export function SectionLink({ title, link, prefix = '' }) {
  if (!title && !link) return null;
  const name = title || 'The passage';
  return (
    <span data-part="section" className="alchemy-section">
      {prefix}
      {link ? (
        <a href={link} target="_blank" rel="noopener noreferrer" className="alchemy-link">
          {name}
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      ) : name}
    </span>
  );
}

// A field as tall as what is in it. Measured without the stretching that
// fills the empty place, or the place would grow by its own height.
function useGrowingField(ref, value) {
  useLayoutEffect(() => {
    const field = ref.current;
    if (!field) return;
    field.style.flex = 'none';
    field.style.height = 'auto';
    if (field.scrollHeight) field.style.height = `${field.scrollHeight}px`;
    field.style.flex = '';
  }, [ref, value]);
}

/**
 * The place for the person's own words: empty and outlined until they
 * write into it, then with Save and Cancel. Also what "Change" opens.
 */
function OwnWordsField({
  value, onChange, onSave, onCancel, saving, error, autoFocus, bookWords,
  question = 'In your words',
}) {
  const fieldRef = useRef(null);
  const errorId = useId();
  useGrowingField(fieldRef, value);
  const canSave = !saving && onSave !== null;
  useSubmitShortcut(fieldRef, onSave || (() => {}), canSave);
  useEscapeKey(onCancel, autoFocus && !saving);
  useEffect(() => {
    const field = fieldRef.current;
    if (!autoFocus || !field) return;
    field.focus();
    field.setSelectionRange(field.value.length, field.value.length);
  }, [autoFocus]);

  return (
    <>
      <textarea
        ref={fieldRef}
        data-part="own-words"
        className="alchemy-own-field"
        rows={1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={question}
        aria-label={bookWords ? `${question}${/\?$/.test(question) ? '' : ':'} ${bookWords}` : question}
        aria-describedby={error ? errorId : undefined}
        readOnly={saving}
      />
      {error && <p id={errorId} role="alert" className="alchemy-small">{error}</p>}
      {(onSave || autoFocus) && (
        <div className="alchemy-buttons alchemy-own-buttons">
          <button type="button" className="alchemy-button" onClick={onSave || undefined} disabled={!canSave}>
            {saving ? 'Saving…' : 'Save'}
          </button>
          <button type="button" className="alchemy-quiet" onClick={onCancel} disabled={saving}>
            Cancel
          </button>
        </div>
      )}
    </>
  );
}

/**
 * One passage the person met: the book's words on the left, theirs on the
 * right. While they have none, the book's are large and their side is an
 * empty outlined place, which also takes "I already do this": a passage can
 * meet something they found by themselves (`found_before`). Once they have
 * words, theirs take the space and the book's shrink to a line in the
 * margin, which opens again on a press. `readOnly`: a stopped walk, where
 * the book's line still opens and nothing is changed.
 */
export default function AlchemyPair({ pair, onChanged, readOnly = false }) {
  const own = (pair.my_words || '').trim();
  const pairRef = useRef(null);
  const ownRef = useRef(null);
  const remember = usePairMovement(pairRef, !!own);
  const [editing, setEditing] = useState(false);
  // "I already do this" was pressed: the same place, with its question.
  const [found, setFound] = useState(false);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(null); // 'save' | 'aside'
  const [error, setError] = useState('');
  const [asideError, setAsideError] = useState('');
  const [bookOpen, setBookOpen] = useState(false);
  const foundRef = useRef(null);
  const focusNext = useRef(null); // 'own' | 'found'

  // When the field closes, the focus goes to what stands in its place:
  // their words, or the button that opened it.
  useEffect(() => {
    const target = { own: ownRef, found: foundRef }[focusNext.current];
    if (!target || !target.current) return;
    focusNext.current = null;
    target.current.focus({ preventScroll: true });
  });

  const close = () => {
    setEditing(false);
    setFound(false);
    setDraft('');
    setError('');
  };
  const cancel = () => {
    focusNext.current = editing ? 'own' : 'found';
    close();
  };

  const words = draft.trim();
  // An empty field takes words back only where there were some.
  const canSave = own ? words !== own : !!words;
  const save = async () => {
    if (!canSave || busy) return;
    setBusy('save');
    setError('');
    // Changing the words leaves where they come from; taking them back
    // takes that back too.
    const foundBefore = words ? found || (!!own && !!pair.found_before) : false;
    const changes = { my_words: words };
    if (found || foundBefore !== !!pair.found_before) changes.found_before = foundBefore;
    let kept;
    try {
      kept = ((await changeStep(pair.step_id, changes)) || {}).data;
    } catch (err) {
      setError(refusalText(err, 'Your words were not saved. They are still here: try again.'));
      setBusy(null);
      return;
    }
    if (!!own !== !!words) remember();
    focusNext.current = words ? 'own' : null;
    setBusy(null);
    close();
    setBookOpen(false);
    // What is being tried goes on being tried.
    const state = pair.state === 'trying' ? 'trying' : words ? 'mine' : 'met';
    onChanged({
      ...pair, my_words: words, found_before: foundBefore, state,
      // As the server keeps it: one line, without line breaks.
      ...(kept && kept.step),
    });
  };

  const setAside = async () => {
    if (busy) return;
    setBusy('aside');
    setAsideError('');
    try {
      await changeStep(pair.step_id, { state: 'set_aside' });
      onChanged({ ...pair, state: 'set_aside' });
    } catch (err) {
      setAsideError(refusalText(err, 'This was not set aside. Try again.'));
      setBusy(null);
    }
  };

  const showsField = !own || editing;

  return (
    <li ref={pairRef} className="alchemy-pair" data-own={own ? 'true' : 'false'}>
      <div className="alchemy-pair-book">
        {own ? (
          <>
            {pair.book_words && (
              <button
                type="button"
                data-part="book-line"
                className="alchemy-book-line"
                data-open={bookOpen}
                aria-expanded={bookOpen}
                onClick={() => setBookOpen((open) => !open)}
              >
                {`“${pair.book_words}”`}
              </button>
            )}
            <LockedAgain pair={pair} />
            <SectionLink title={pair.section_title} link={pair.link} />
          </>
        ) : (
          <>
            {pair.book_words && (
              <blockquote data-part="book-words" className="alchemy-book-words">
                {`“${pair.book_words}”`}
              </blockquote>
            )}
            <LockedAgain pair={pair} />
            <div className="alchemy-pair-foot">
              <SectionLink title={pair.section_title} link={pair.link} />
              {!readOnly && (
                <button type="button" data-part="later" className="alchemy-quiet" onClick={setAside} disabled={!!busy}>
                  Not for me
                </button>
              )}
            </div>
            {asideError && <p role="alert" className="alchemy-small">{asideError}</p>}
          </>
        )}
      </div>
      {(own || !readOnly) && <div data-part="own" className="alchemy-pair-own" data-writing={showsField}>
        <span data-part="own-edge" className="alchemy-own-edge" aria-hidden="true" />
        {showsField ? (<>
          <OwnWordsField
            key={found ? 'found' : 'own'}
            question={found ? 'How do you do it?' : undefined}
            value={draft}
            onChange={setDraft}
            onSave={canSave ? save : null}
            onCancel={cancel}
            saving={busy === 'save'}
            error={error}
            autoFocus={editing || found}
            bookWords={pair.book_words || pair.section_title}
          />
          {!own && !found && !draft && (
            <button ref={foundRef} type="button" className="alchemy-quiet alchemy-found" onClick={() => setFound(true)}>
              I already do this
            </button>
          )}
        </>) : (
          <>
            {pair.found_before && (
              <p data-part="later" className="alchemy-small alchemy-found-before">
                You had found this yourself
              </p>
            )}
            <p ref={ownRef} data-part="own-words" className="alchemy-own-words" tabIndex={-1}>
              {own}
            </p>
            {!readOnly && (
              <button
                type="button"
                data-part="later"
                className="alchemy-quiet"
                onClick={() => { setDraft(own); setEditing(true); }}
              >
                Change
              </button>
            )}
          </>
        )}
      </div>}
    </li>
  );
}

/** What was not for them, folded at the end; each can come back, where `onChanged` is there. */
export function SetAside({ pairs, onChanged }) {
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState('');
  if (pairs.length === 0) return null;
  const bringBack = async (pair) => {
    setBusyId(pair.step_id);
    setError('');
    try {
      const { data } = await changeStep(pair.step_id, { state: 'met' });
      onChanged({ ...pair, state: 'met', ...(data && data.step) });
    } catch (err) {
      setError(refusalText(err, 'This did not come back. Try again.'));
    }
    setBusyId(null);
  };
  return (
    <Folded title="Set aside">
      <ul className="alchemy-list">
        {pairs.map((pair) => (
          <li key={pair.step_id} className="alchemy-aside">
            <span>
              {pair.book_words && <span className="alchemy-aside-words">{`“${pair.book_words}”`}</span>}
              {' '}
              <SectionLink title={pair.section_title} link={pair.link} />
            </span>
            {onChanged && (
              <button
                type="button"
                className="alchemy-quiet"
                disabled={busyId === pair.step_id}
                onClick={() => bringBack(pair)}
              >
                Bring it back
              </button>
            )}
          </li>
        ))}
      </ul>
      {error && <p role="alert" className="alchemy-small">{error}</p>}
    </Folded>
  );
}

/** A quiet part that opens on a press. */
export function Folded({ title, children, startsOpen = false }) {
  const [open, setOpen] = useState(startsOpen);
  const partId = useId();
  return (
    <section className="alchemy-folded">
      <button
        type="button"
        className="alchemy-fold"
        aria-expanded={open}
        aria-controls={partId}
        onClick={() => setOpen((was) => !was)}
      >
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" data-open={open}>
          <path d="M4 2 L8 6 L4 10" fill="none" stroke="currentColor" strokeWidth="1.4"
            strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        {title}
      </button>
      <div id={partId} hidden={!open}>{children}</div>
    </section>
  );
}
