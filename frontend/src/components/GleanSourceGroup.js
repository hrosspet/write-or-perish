import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { FaChevronDown, FaCheck } from 'react-icons/fa';
import api from '../api';
import ModelSelector from './ModelSelector';
import LooreTooltip from './LooreTooltip';
import { gleanLabel } from '../utils/gleanSources';

// Room the list needs below the caret before it opens upward instead
// (as the model list).
const MENU_MAX_HEIGHT = 320;
// The last answer of GET /read/sources ({key: line}), shared by every
// group so a list never opens empty once one answer has arrived.
let lastWaiting = null;

// A visible ring while a control has the keyboard's focus. Buttons carry
// no outline of their own (index.css), and these are joined to their
// neighbours, so the ring is drawn inside the control.
const RING = { outline: '2px solid var(--accent)', outlineOffset: '-2px' };

function useKeyboardRing() {
  const [ring, setRing] = useState(false);
  const onFocus = (e) => {
    let keyboard = true;
    try {
      keyboard = e.target.matches(':focus-visible');
    } catch (err) {
      keyboard = true;
    }
    setRing(keyboard);
  };
  const onBlur = () => setRing(false);
  return [ring ? RING : null, { onFocus, onBlur }];
}

/**
 * Glean's name and its source list, one cell: [Glean: News ▾].
 *
 * The name gleans the chosen source: one press, as the Glean button
 * always did. With more than one enabled source a small caret beside the
 * name opens a list of them, each with what is waiting there (GET
 * /read/sources, asked when the group appears and when the list opens); choosing one makes it
 * the source (`onSourceChange`, which remembers it). With one
 * source there is no caret and the button reads "Glean" as before.
 *
 * The list is the model picker's (ModelSelector): the same look, the same
 * keys (Enter / Space / arrows open it; arrows, Home and End move; Enter
 * or Space chooses; Escape closes), and it opens leftwards when there is
 * no room on the right, upwards when there is none below.
 *
 * The thread page shows it beside a model picker (GleanSourceGroup), the
 * Voice screen alone under the record button: there with its own words
 * while it gleans (`children`), its attributes for screen readers
 * (`buttonProps`) and no tooltips (`title` and `caretTitle` left out).
 */
export const GleanSourceCell = ({
  sources, source, onSourceChange, onGlean, busy = false,
  title, caretTitle, buttonProps, buttonStyle, caretStyle, caretColor = 'var(--text-muted)',
  nameStyle, children,
}) => {
  const [open, setOpen] = useState(false);
  const [activeKey, setActiveKey] = useState(null);
  const [dropUp, setDropUp] = useState(false);
  const [alignRight, setAlignRight] = useState(false);
  const [waiting, setWaiting] = useState(lastWaiting);
  const rootRef = useRef(null);
  const caretRef = useRef(null);
  const listRef = useRef(null);
  // The lines are asked for as soon as the group shows (and again each
  // time the list opens), and the last answer is kept for every group on
  // the page and the next ones, so an opened list has its lines at once
  // instead of filling in a moment later.
  const loadWaiting = () => {
    Promise.resolve(api.get('/read/sources'))
      .then((res) => {
        const rows = (res && res.data && res.data.sources) || [];
        lastWaiting = Object.fromEntries(rows.map((r) => [r.key, r.waiting || '']));
        setWaiting(lastWaiting);
      })
      .catch(() => {});
  };
  const hasChoice = sources.length > 1;
  useEffect(() => {
    if (hasChoice) loadWaiting();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasChoice]);
  const listId = useId();
  const rowId = (key) => `${listId}-${key}`;
  const [nameRing, nameRingHandlers] = useKeyboardRing();
  const [caretRing, caretRingHandlers] = useKeyboardRing();

  const several = sources.length > 1;
  const keys = sources.map((s) => s.key);
  const label = gleanLabel(sources, source);
  const current = sources.find((s) => s.key === source);

  const closeMenu = (refocus = true) => {
    setOpen(false);
    if (refocus) caretRef.current?.focus();
  };

  const openMenu = () => {
    if (busy) return;
    const rect = caretRef.current?.getBoundingClientRect();
    if (rect) {
      const below = window.innerHeight - rect.bottom;
      setDropUp(below < MENU_MAX_HEIGHT && rect.top > below);
    }
    setActiveKey(keys.includes(source) ? source : keys[0]);
    setOpen(true);
    loadWaiting();
  };

  const choose = (key) => {
    if (key !== source) onSourceChange(key);
    closeMenu();
  };

  // As the model list: wider than the room right of the caret, it opens
  // from the caret's right edge.
  useLayoutEffect(() => {
    if (!open || !listRef.current || !rootRef.current) return;
    const listWidth = listRef.current.getBoundingClientRect().width;
    const { left } = rootRef.current.getBoundingClientRect();
    setAlignRight(left + listWidth > document.documentElement.clientWidth);
  }, [open, waiting]);

  useEffect(() => {
    if (open) listRef.current?.focus({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    if (!open || !activeKey) return;
    const el = document.getElementById(rowId(activeKey));
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeKey]);

  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (e) => {
      if (rootRef.current && !rootRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('touchstart', onPointer);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('touchstart', onPointer);
    };
  }, [open]);

  const onCaretKeyDown = (e) => {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) {
      e.preventDefault();
      openMenu();
    }
  };

  const onListKeyDown = (e) => {
    const i = keys.indexOf(activeKey);
    const move = (to) => {
      e.preventDefault();
      setActiveKey(keys[Math.max(0, Math.min(keys.length - 1, to))]);
    };
    switch (e.key) {
      case 'ArrowDown': move(i + 1); break;
      case 'ArrowUp': move(i - 1); break;
      case 'Home': move(0); break;
      case 'End': move(keys.length - 1); break;
      case 'Enter':
      case ' ':
        e.preventDefault();
        if (activeKey) choose(activeKey);
        break;
      case 'Escape':
        e.preventDefault();
        closeMenu();
        break;
      case 'Tab':
        setOpen(false);
        break;
      default:
    }
  };

  const rowStyle = (key) => ({
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
    padding: '8px 12px',
    borderRadius: '5px',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
    fontSize: '14px',
    color: key === source ? 'var(--text-primary)' : 'var(--text-secondary)',
    backgroundColor: key === activeKey ? 'var(--accent-subtle)' : 'transparent',
  });

  const nameButton = (
    <button
      type="button"
      className="glean-cell-part"
      onClick={onGlean}
      disabled={busy}
      {...buttonProps}
      {...nameRingHandlers}
      style={{
        display: 'inline-flex', alignItems: 'center', gap: '8px',
        whiteSpace: 'nowrap', ...buttonStyle,
        ...(several ? { borderTopRightRadius: 0, borderBottomRightRadius: 0, borderRight: 'none', paddingRight: '6px' } : null),
        ...nameRing,
      }}
    >
      {children || label}
    </button>
  );

  return (
    <span
      ref={rootRef}
      className="glean-cell"
      style={{ position: 'relative', display: 'inline-flex', alignItems: 'stretch', ...nameStyle }}
    >
      {title ? <LooreTooltip text={title}>{nameButton}</LooreTooltip> : nameButton}
      {several && (
        <button
          ref={caretRef}
          type="button"
          className="glean-cell-part"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          aria-label={`Glean source: ${current ? current.name : ''}`}
          title={caretTitle}
          disabled={busy}
          onClick={() => (open ? closeMenu() : openMenu())}
          onKeyDown={onCaretKeyDown}
          {...caretRingHandlers}
          style={{
            display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
            padding: '0 10px 0 0', borderRadius: 0,
            ...caretStyle,
            // After caretStyle: its `border` shorthand would otherwise bring
            // the left border back and draw a line between the name and
            // the arrow. The name and its arrow read as one cell, like the
            // model picker's name and arrow.
            borderLeft: 'none',
            ...caretRing,
          }}
        >
          <FaChevronDown aria-hidden="true" size={10} style={{ color: caretColor, flexShrink: 0 }} />
        </button>
      )}
      {open && (
        <div
          ref={listRef}
          id={listId}
          role="listbox"
          aria-label="Glean source"
          aria-activedescendant={activeKey ? rowId(activeKey) : undefined}
          tabIndex={-1}
          onKeyDown={onListKeyDown}
          style={{
            position: 'absolute',
            [dropUp ? 'bottom' : 'top']: 'calc(100% + 4px)',
            [alignRight ? 'right' : 'left']: 0,
            minWidth: '100%',
            maxHeight: `${MENU_MAX_HEIGHT}px`,
            overflowY: 'auto',
            padding: '4px',
            background: 'var(--bg-card)',
            border: '1px solid var(--border)',
            borderRadius: '8px',
            boxShadow: '0 8px 32px rgba(0,0,0,0.4)',
            zIndex: 1000,
            fontFamily: 'var(--sans)',
            fontWeight: 300,
            outline: 'none',
            textAlign: 'left',
          }}
        >
          {sources.map((s) => (
            <div
              key={s.key}
              id={rowId(s.key)}
              role="option"
              aria-selected={s.key === source}
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActiveKey(s.key)}
              onClick={() => choose(s.key)}
              style={rowStyle(s.key)}
            >
              <span>{s.name}</span>
              {waiting && waiting[s.key] ? (
                <span style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                  {waiting[s.key]}
                </span>
              ) : null}
              <span style={{ marginLeft: 'auto', width: '10px', display: 'inline-flex' }}>
                {s.key === source && (
                  <FaCheck aria-hidden="true" size={10} style={{ color: 'var(--accent)' }} />
                )}
              </span>
            </div>
          ))}
        </div>
      )}
    </span>
  );
};

/**
 * The Glean group (NEWS_GLEAN_V1): [Glean: News ▾ | model ▾], the cell
 * above and the model picker.
 *
 * `groupStyle`, `buttonStyle` and `pickerStyle` place it: in the action
 * row (stacked on a phone, the name and the picker each fill a column of
 * the row's grid; the group is one of the row's `data-action-group`s) or
 * among the thread's top-right controls (`inActionRow` false).
 */
const GleanSourceGroup = ({
  busy = false, starting = false, nodeId, readModel, onReadModelChange, readDefaultKey,
  groupStyle, pickerStyle, inActionRow = true, ...cell
}) => (
  <span data-action-group={inActionRow ? '' : undefined} style={groupStyle}>
    <GleanSourceCell {...cell} busy={busy} caretTitle="Choose what Glean reads">
      {starting ? 'Starting…' : null}
    </GleanSourceCell>
    <ModelSelector
      nodeId={nodeId}
      purpose="read"
      selectedModel={readModel}
      onModelChange={onReadModelChange}
      refreshKey={readDefaultKey}
      disabled={busy}
      style={pickerStyle}
    />
  </span>
);

export default GleanSourceGroup;
