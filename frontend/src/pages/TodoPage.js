import React, { useState, useEffect, useCallback, useRef } from 'react';
import api from '../api';
import {
  NEWER_MESSAGE_MS, NEWER_TODO_MESSAGE, NEWER_TODO_SHOWN_MESSAGE,
  appendItemToSection, checklistLines, hasCheckboxItem, insertItemAfter, toggleCheckbox,
} from '../utils/markdown';
import { useToast } from '../contexts/ToastContext';
import MarkdownBody from '../components/MarkdownBody';
import { formatDate } from '../utils/date';
import { computeLineDiff } from '../utils/diff';
import VersionHistoryDrawer from '../components/VersionHistoryDrawer';
import ArtifactsNav from '../components/ArtifactsNav';
import BubbleKebabMenu from '../components/BubbleKebabMenu';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import useEscapeKey from '../hooks/useEscapeKey';

/**
 * Parse markdown checklist into sections with nested items.
 * Sections are delimited by ## headings.
 * Items can be checkbox lines (- [ ] or - [x]) or plain list items (- text).
 * Plain items act as category headers — they nest children but have no checkbox.
 * Indentation determines nesting depth (2 spaces per level).
 */
function parseTodoSections(content) {
  if (!content) return [];
  const lines = content.split('\n');
  const sections = [];
  let currentSection = null;
  // A checkbox item's key, which line with that key it is and how many there
  // are: a tick or "+" names its line by these, so equal items are not
  // ticked together (checklistLines in utils/markdown.js).
  const checklist = new Map(checklistLines(content).map((l) => [l.index, l]));

  for (const [lineIndex, line] of lines.entries()) {
    const headingMatch = line.match(/^##\s+(.+)/);
    if (headingMatch) {
      currentSection = { title: headingMatch[1].trim(), items: [] };
      sections.push(currentSection);
      continue;
    }

    // Auto-create a default section if items appear before any heading
    if (!currentSection && (line.match(/^(\s*)- \[([ xX])\]\s+(.+)/) || line.match(/^(\s*)- (.+)/))) {
      currentSection = { title: '', items: [] };
      sections.push(currentSection);
    }

    // Match checkbox items: - [ ] text or - [x] text
    const checkboxMatch = line.match(/^(\s*)- \[([ xX])\]\s+(.+)/);
    // Match plain list items: - text (but not checkbox lines)
    const plainMatch = !checkboxMatch && line.match(/^(\s*)- (.+)/);

    const itemMatch = checkboxMatch || plainMatch;
    if (itemMatch && currentSection) {
      const indent = itemMatch[1].length;
      const depth = Math.floor(indent / 2);
      const item = checkboxMatch
        ? {
            checked: checkboxMatch[2] !== ' ',
            text: checkboxMatch[3].trim(),
            raw: line,
            depth,
            children: [],
            key: checklist.get(lineIndex).key,
            occurrence: checklist.get(lineIndex).occurrence,
            count: checklist.get(lineIndex).count,
          }
        : {
            checked: null, // plain item, no checkbox
            text: plainMatch[2].trim(),
            raw: line,
            depth,
            children: [],
          };

      if (depth === 0) {
        currentSection.items.push(item);
      } else {
        // Find the parent item at (depth - 1) by walking the tree
        let parent = findParentAtDepth(currentSection.items, depth - 1);
        if (parent) {
          parent.children.push(item);
        } else {
          // Fallback: treat as top-level if no parent found
          currentSection.items.push(item);
        }
      }
    }
  }

  return sections;
}

/**
 * Find the last item at the given depth by walking children recursively.
 */
function findParentAtDepth(items, targetDepth) {
  if (items.length === 0) return null;
  const last = items[items.length - 1];
  if (last.depth === targetDepth) return last;
  if (last.children.length > 0) {
    return findParentAtDepth(last.children, targetDepth);
  }
  return null;
}

function countAllItems(items) {
  let count = 0;
  for (const item of items) {
    count += 1 + countAllItems(item.children);
  }
  return count;
}

function TodoItem({ item, onToggle, onInsertAfter, addingKey, setAddingKey, depth = 0 }) {
  const [collapsed, setCollapsed] = useState(true);
  const [hovered, setHovered] = useState(false);
  const [addText, setAddText] = useState('');
  const hasChildren = item.children && item.children.length > 0;
  const childCount = hasChildren ? countAllItems(item.children) : 0;
  const addable = item.checked !== null && typeof onInsertAfter === 'function';
  // Only checkbox items have a "+"; their key and occurrence name the row.
  const rowKey = `${item.occurrence}:${item.key}`;
  const adding = addable && addingKey === rowKey;
  const closeAdd = () => { setAddingKey(null); setAddText(''); };

  const submitAdd = () => {
    const t = addText.trim();
    if (t) onInsertAfter(item, t);
    closeAdd();
  };

  return (
    <div>
      <div
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          gap: '12px',
          padding: '12px 0',
          borderBottom: '1px solid var(--bg-surface)',
          paddingLeft: depth * 24,
        }}
      >
        {item.checked !== null ? (
          <div
            onClick={() => onToggle(item)}
            style={{
              width: '18px', height: '18px', borderRadius: '50%',
              border: `1.5px solid ${item.checked ? 'var(--accent-dim)' : 'var(--border-hover)'}`,
              background: item.checked ? 'var(--accent-dim)' : 'none',
              flexShrink: 0, marginTop: '2px',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              fontSize: '0.6rem', color: 'var(--bg-deep)', fontWeight: 600,
              transition: 'all 0.3s', cursor: 'pointer',
            }}>
            {item.checked && '✓'}
          </div>
        ) : (
          <div style={{ width: '18px', flexShrink: 0 }} />
        )}
        <span style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.92rem',
          fontWeight: item.checked === null ? 400 : 300,
          color: item.checked === null ? 'var(--text-primary)' : 'var(--text-secondary)',
          textDecoration: item.checked ? 'line-through' : 'none',
          opacity: item.checked ? 0.4 : 1,
          lineHeight: 1.5,
        }}>
          <MarkdownBody inline>{item.text}</MarkdownBody>
        </span>
        {hasChildren && (
          <div
            onClick={() => setCollapsed(!collapsed)}
            style={{
              display: 'flex', alignItems: 'center', gap: '4px',
              cursor: 'pointer', userSelect: 'none',
              marginTop: '3px',
            }}
          >
            <span style={{
              color: 'var(--text-muted)', fontSize: '0.55rem',
              transition: 'transform 0.2s',
              transform: collapsed ? 'rotate(0deg)' : 'rotate(90deg)',
              display: 'inline-block',
            }}>
              ▶
            </span>
            <span style={{
              color: 'var(--text-muted)', fontWeight: 300,
              fontSize: '0.65rem', letterSpacing: '0.05em',
            }}>
              {childCount}
            </span>
          </div>
        )}
        {addable && (
          <button
            type="button"
            onMouseDown={(e) => { e.preventDefault(); setAddText(''); setAddingKey(rowKey); }}
            onClick={() => { setAddText(''); setAddingKey(rowKey); }}
            title="Add an item below"
            aria-label="Add an item below"
            style={{
              opacity: hovered ? 1 : 0,
              transition: 'opacity 0.12s ease',
              background: 'none', border: 'none',
              color: 'var(--accent)', cursor: 'pointer',
              fontSize: '1.2rem', lineHeight: 1, padding: '0 4px',
              alignSelf: 'center',
            }}
          >+</button>
        )}
      </div>
      {adding && (
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px', padding: '8px 0', paddingLeft: depth * 24 }}>
          <span style={{ width: '18px', height: '18px', borderRadius: '50%', border: '1.5px dashed var(--border-hover)', flexShrink: 0, opacity: 0.5 }} />
          <input
            autoFocus
            value={addText}
            onChange={(e) => setAddText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') { e.preventDefault(); submitAdd(); }
              else if (e.key === 'Escape') { e.preventDefault(); closeAdd(); }
            }}
            onBlur={() => { if (!addText.trim()) closeAdd(); }}
            placeholder="New item…"
            style={{ flex: 1, minWidth: 0, background: 'var(--bg-card)', border: '1px solid var(--border)', borderRadius: '6px', color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontSize: '0.92rem', padding: '6px 10px' }}
          />
        </div>
      )}
      {hasChildren && !collapsed && (
        <div>
          {item.children.map((child, k) => (
            <TodoItem key={k} item={child} onToggle={onToggle} onInsertAfter={onInsertAfter} addingKey={addingKey} setAddingKey={setAddingKey} depth={depth + 1} />
          ))}
        </div>
      )}
    </div>
  );
}

const choiceButtonStyle = (primary, disabled) => ({
  padding: '6px 14px',
  background: primary ? 'var(--accent)' : 'none',
  border: primary ? 'none' : '1px solid var(--border)',
  borderRadius: '6px',
  color: primary ? 'var(--bg-deep)' : 'var(--text-secondary)',
  fontFamily: 'var(--sans)',
  fontSize: '0.8rem',
  fontWeight: 400,
  cursor: disabled ? 'not-allowed' : 'pointer',
  opacity: disabled ? 0.6 : 1,
});

/**
 * Shown in the editor when its Save was refused because the list changed
 * after the editor was opened (#476): what changed, and the two choices.
 */
function EditConflictNotice({ opened, newest, saving, onSaveMine, onShowNewest }) {
  const changes = computeLineDiff(opened ? opened.content : '', newest.content)
    .filter((op) => op.type !== 'same' && op.text.trim());
  return (
    <div role="alert" style={{
      border: '1px solid var(--accent-dim)', borderRadius: '8px',
      padding: '14px 16px', marginBottom: '12px', background: 'var(--bg-card)',
    }}>
      <p style={{
        margin: '0 0 10px', fontFamily: 'var(--sans)', fontSize: '0.85rem',
        fontWeight: 300, color: 'var(--text-primary)', lineHeight: 1.5,
      }}>
        Your todo list changed after you opened the editor, so your text
        wasn&rsquo;t saved. Saving it anyway replaces these changes; the newer
        version stays in history.
      </p>
      {changes.length > 0 && (
        <div style={{ maxHeight: '180px', overflowY: 'auto', marginBottom: '12px' }}>
          {changes.map((op, i) => (
            <div key={i} style={{
              fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
              lineHeight: 1.6, whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              padding: '0 6px', borderRadius: '2px',
              color: op.type === 'add' ? 'var(--text-primary)' : 'var(--text-muted)',
              background: op.type === 'add'
                ? 'color-mix(in srgb, var(--success) 12%, transparent)'
                : 'color-mix(in srgb, var(--error) 10%, transparent)',
              textDecoration: op.type === 'del' ? 'line-through' : 'none',
            }}>
              {op.type === 'add' ? '+ ' : '− '}{op.text}
            </div>
          ))}
        </div>
      )}
      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
        <button onClick={onSaveMine} disabled={saving} style={choiceButtonStyle(true, saving)}>
          {saving ? 'Saving...' : 'Save mine anyway'}
        </button>
        <button onClick={onShowNewest} disabled={saving} style={choiceButtonStyle(false, saving)}>
          Show the newest list
        </button>
      </div>
    </div>
  );
}

/**
 * The user's text after "Show the newest list" (#476): kept below the
 * editor (and below the list once the editor closes), read-only, to copy
 * from, until the user discards it. Each "Show the newest list" keeps one
 * more; `label` numbers them when there are several.
 */
function KeptText({ text, label, onCopy, onDiscard }) {
  return (
    <div style={{ marginTop: '20px' }}>
      <p style={{
        margin: '0 0 8px', fontFamily: 'var(--sans)', fontSize: '0.8rem',
        fontWeight: 300, color: 'var(--text-muted)',
      }}>
        {label}. Copy what you need into the todo list.
      </p>
      <textarea
        readOnly
        value={text}
        aria-label={label}
        style={{
          width: '100%', minHeight: '160px', background: 'var(--bg-surface)',
          border: '1px dashed var(--border)', borderRadius: '8px',
          color: 'var(--text-secondary)', fontFamily: 'var(--sans)',
          fontSize: '0.85rem', fontWeight: 300, padding: '16px',
          lineHeight: 1.6, resize: 'vertical',
        }}
      />
      <div style={{ marginTop: '8px', display: 'flex', gap: '8px' }}>
        <button onClick={onCopy} style={choiceButtonStyle(false, false)}>Copy</button>
        <button onClick={onDiscard} style={choiceButtonStyle(false, false)}>Discard</button>
      </div>
    </div>
  );
}

export default function TodoPage() {
  const [todo, setTodo] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [saving, setSaving] = useState(false);

  // The editor's Save is checked against the version it was opened on
  // (#476). When the list changed meanwhile (a todo merge, a tick on
  // another device), the server refuses with the newest version, and the
  // editor shows the choice instead of dropping those changes: save the
  // user's text anyway, or show the newest list with the user's text kept
  // below it to copy from. Nothing typed is thrown away without a click:
  // every "Show the newest list" keeps one more text, oldest first, and
  // each stays (also after the editor closes) until the user discards it.
  const [editBase, setEditBase] = useState(null);
  const [editConflict, setEditConflict] = useState(null);
  const [keptTexts, setKeptTexts] = useState([]);

  // Which per-row "+" inline add-input is open (keyed by the item's
  // occurrence and key, so of equal items only one opens it). Lifted so
  // opening one closes any other, and clicking a second "+" switches to it.
  const [addingKey, setAddingKey] = useState(null);

  // Quick-add task (#108): reveal a small input that appends to "## Today".
  const [quickAddOpen, setQuickAddOpen] = useState(false);
  const [quickAddText, setQuickAddText] = useState('');
  const [quickAddSaving, setQuickAddSaving] = useState(false);
  const quickAddInputRef = useRef(null);
  const editTextareaRef = useRef(null);

  // Version history
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [versions, setVersions] = useState([]);
  const [selectedVersionId, setSelectedVersionId] = useState(null);
  const [versionContent, setVersionContent] = useState(null);
  const [previousVersionContent, setPreviousVersionContent] = useState(null);

  const { addToast } = useToast();

  // In-place edits (tick, row "+", quick-add) are shown at once and saved
  // one at a time, in order (#430). A save applies its edit to the list the
  // server last returned to this page and sends that list's revision, so
  // quick ticks each build on the one before. When the list changed
  // elsewhere in between (a todo merge, another device or tab), the server
  // refuses (409) and saves nothing:
  // - a tick or the row "+" (`onShownVersion`) is saved only on the version
  //   the page shows (#795, Peter 2026-11-24): it is undone, with every tick
  //   still waiting, and a toast says there is a newer version and to
  //   reload. The page keeps showing its list.
  // - quick-add is applied to the newest list the 409 carries and saved
  //   again (#430), which the page then shows: it adds a line to Today and
  //   changes none. An edit whose item is no longer in that list is dropped
  //   rather than guessed. Ticks tapped while it was saving wait for it
  //   (the queue) and were made on the list the page showed then, not on
  //   that newer one: they are undone with the same toast (#799 review).
  // What the page shows is the server's list with the edits still being
  // saved applied on top. An edit is a function from a list's content to the
  // new content, or to null when its item isn't in that list.
  const serverTodoRef = useRef(null);
  const pendingEditsRef = useRef([]);
  const saveChainRef = useRef(Promise.resolve());

  const showTodo = useCallback((server) => {
    serverTodoRef.current = server;
    if (!server) {
      setTodo(null);
      return;
    }
    const content = pendingEditsRef.current.reduce(
      (text, entry) => entry.edit(text) ?? text, server.content);
    setTodo({ ...server, content });
  }, []);

  const saveEdit = useCallback(async (edit, onShownVersion) => {
    let base = serverTodoRef.current;
    if (!base) return { ok: false, reason: 'error', newest: null };
    // Whether the page's base moved to a list it never showed (a 409's).
    let moved = false;
    // The first try, and (quick-add) one more on the newest list after a 409.
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const content = edit(base.content);
      if (content === null) return { ok: false, reason: 'gone', newest: base, moved };
      // Already so in the list (e.g. ticked on another device).
      if (content === base.content) return { ok: true, newest: base, moved };
      try {
        const res = await api.patch('/todo', { content, base_revision: base.revision });
        return { ok: true, newest: res.data.todo, moved };
      } catch (err) {
        const newest = err.response?.status === 409 ? err.response.data?.todo : null;
        if (!newest) return { ok: false, reason: 'error', err, newest: base, moved };
        // Nothing saved; the page keeps the list it shows (#795).
        if (onShownVersion) return { ok: false, reason: 'newer', newest: base };
        base = newest;
        moved = true;
      }
    }
    return { ok: false, reason: 'changed', newest: base, moved };
  }, []);

  // Resolves to whether the edit was saved. `failure` names the action in
  // the toast ("Couldn't save change"); without it nothing is toasted.
  // `onShownVersion`: saved only on the version the page shows (a tick, the
  // row "+"), see above.
  const applyEdit = useCallback((edit, { failure, gone, onShownVersion = false } = {}) => {
    if (!serverTodoRef.current) return Promise.resolve(false);
    const entry = { edit, onShownVersion };
    pendingEditsRef.current = [...pendingEditsRef.current, entry];
    showTodo(serverTodoRef.current);
    const run = saveChainRef.current.then(async () => {
      // Undone already: a tick before it on the same version was refused.
      if (!pendingEditsRef.current.includes(entry)) return false;
      const result = await saveEdit(edit, onShownVersion);
      if (result.reason === 'newer') {
        // The ticks still waiting were made on the same version: undone
        // too, with one toast.
        pendingEditsRef.current = pendingEditsRef.current.filter((e) => !e.onShownVersion);
        showTodo(result.newest);
        addToast(NEWER_TODO_MESSAGE, NEWER_MESSAGE_MS);
        return false;
      }
      pendingEditsRef.current = pendingEditsRef.current.filter((e) => e !== entry);
      if (result.moved && pendingEditsRef.current.some((e) => e.onShownVersion)) {
        // A quick-add landed on a newer list than the page showed: the
        // ticks waiting behind it were made on the older one. Undone, with
        // one toast; the page shows the newer list (#799 review).
        pendingEditsRef.current = pendingEditsRef.current.filter((e) => !e.onShownVersion);
        addToast(NEWER_TODO_SHOWN_MESSAGE, NEWER_MESSAGE_MS);
      }
      showTodo(result.newest);
      if (!result.ok && failure) {
        if (result.reason === 'gone') {
          addToast(gone || `${failure}: the item changed since this page loaded. Showing the newest list.`);
        } else if (result.reason === 'changed') {
          addToast(`${failure}: the list changed again while saving. Showing the newest list.`);
        } else {
          console.error(`${failure}:`, result.err);
          const reason = result.err?.response?.data?.error
            || result.err?.response?.statusText
            || result.err?.message
            || 'Unknown error';
          addToast(`${failure} — reverted (${reason})`);
        }
      }
      return result.ok;
    });
    saveChainRef.current = run.catch(() => false);
    return run;
  }, [showTodo, saveEdit, addToast]);

  const fetchTodo = useCallback(async () => {
    try {
      const res = await api.get('/todo');
      showTodo(res.data.todo);
      if (res.data.todo) {
        setEditContent(res.data.todo.content);
      }
      setLoading(false);
    } catch (err) {
      console.error('Failed to load todo:', err);
      setLoading(false);
    }
  }, [showTodo]);

  useEffect(() => {
    fetchTodo();
  }, [fetchTodo]);

  // A checkbox item carries its key (the label with inline markdown
  // stripped, which the markdown helpers match lines by) and which line with
  // that key it is, so only the clicked one of several equal items changes.
  const handleToggle = (item) => {
    const { key, occurrence, count } = item;
    const checked = item.checked;
    applyEdit(
      (content) => (hasCheckboxItem(content, key, occurrence, count)
        ? toggleCheckbox(content, key, checked, occurrence, count)
        : null),
      { failure: "Couldn't save change", onShownVersion: true },
    );
  };
  const handleInsertAfter = (item, text) => {
    const { key, occurrence, count } = item;
    applyEdit(
      (content) => {
        const next = insertItemAfter(content, key, text, occurrence, count);
        return next === content ? null : next;
      },
      {
        failure: "Couldn't add task",
        gone: `Couldn't add "${text}": the item above it changed since this page loaded. Showing the newest list.`,
        onShownVersion: true,
      },
    );
  };

  const openEditor = () => {
    setEditContent(todo.content);
    setEditBase(serverTodoRef.current);
    setEditConflict(null);
    setEditing(true);
  };

  const closeEditor = () => {
    setEditing(false);
    setEditConflict(null);
    if (todo) setEditContent(todo.content);
  };

  // Saves the editor's text over `base`: the version the editor was opened
  // on, or, for "Save mine anyway", the newest one the server showed. No
  // base (Create) saves without the check.
  const saveEditor = async (base) => {
    if (!editContent.trim()) return;
    setSaving(true);
    try {
      const body = { content: editContent, generated_by: 'user' };
      if (base) body.base_revision = base.revision;
      const res = await api.put('/todo', body);
      showTodo(res.data.todo);
      setEditing(false);
      setEditConflict(null);
    } catch (err) {
      const newest = err.response?.status === 409 ? err.response.data?.todo : null;
      if (newest) {
        // The text stays in the editor; the page header shows the newest version.
        showTodo(newest);
        setEditConflict(newest);
      } else {
        console.error('Failed to save todo:', err);
        const reason = err.response?.data?.error || err.message || 'Unknown error';
        addToast(`Couldn't save the todo list (${reason})`);
      }
    }
    setSaving(false);
  };
  const handleSave = () => saveEditor(editBase);
  const handleSaveMineAnyway = () => saveEditor(editConflict);
  const handleShowNewest = () => {
    // One more kept text; an identical one is already there.
    const mine = editContent;
    setKeptTexts((kept) => (kept.includes(mine) ? kept : [...kept, mine]));
    setEditContent(editConflict.content);
    setEditBase(editConflict);
    setEditConflict(null);
  };
  const handleCopyKept = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      addToast('Copied your text');
    } catch (err) {
      addToast("Couldn't copy; select the text and copy it instead");
    }
  };
  const handleDiscardKept = (index) => {
    setKeptTexts((kept) => kept.filter((_, i) => i !== index));
  };

  const handleQuickAdd = async () => {
    const task = quickAddText.trim();
    if (!task || quickAddSaving || !todo) return;
    setQuickAddSaving(true);
    setQuickAddText('');
    // Shown at once; on failure the typed text comes back (no toast).
    const saved = await applyEdit(
      (content) => appendItemToSection(content, 'Today', task, { createAtStart: true }),
    );
    if (saved) {
      // Keep the input open and focused for rapid entry of multiple tasks.
      if (quickAddInputRef.current) quickAddInputRef.current.focus();
    } else {
      setQuickAddText(task);
    }
    setQuickAddSaving(false);
  };

  const handleCreate = async () => {
    const defaultContent = `## Today\n\n- [ ] \n\n## Upcoming\n\n- [ ] \n\n## Completed recently\n`;
    setEditContent(defaultContent);
    setEditBase(null);
    setEditConflict(null);
    setEditing(true);
  };

  const handleOpenHistory = async () => {
    setDrawerOpen(true);
    try {
      const res = await api.get('/todo/versions');
      setVersions(res.data.versions);
    } catch (err) {
      console.error('Failed to load versions:', err);
    }
  };

  const handleSelectVersion = async (id) => {
    setSelectedVersionId(id);
    setVersionContent(null);
    setPreviousVersionContent(null);
    try {
      // versions is newest-first; the next entry is the previous version,
      // fetched alongside so the drawer can render a diff.
      const idx = versions.findIndex(v => v.id === id);
      const prev = idx >= 0 ? versions[idx + 1] : null;
      const [res, prevRes] = await Promise.all([
        api.get(`/todo/versions/${id}`),
        prev ? api.get(`/todo/versions/${prev.id}`) : Promise.resolve(null),
      ]);
      setVersionContent(res.data.todo.content);
      if (prevRes) setPreviousVersionContent(prevRes.data.todo.content);
    } catch (err) {
      console.error('Failed to load version:', err);
    }
  };

  const handleRevert = async (id) => {
    try {
      const res = await api.post(`/todo/revert/${id}`);
      showTodo(res.data.todo);
      setEditContent(res.data.todo.content);
      setDrawerOpen(false);
      setSelectedVersionId(null);
      setVersionContent(null);
    } catch (err) {
      console.error('Failed to revert:', err);
    }
  };

  // Cmd+Return / Ctrl+Enter primary-submit (#129): save the edit textarea,
  // or add the quick-add task. Plain Enter still inserts a newline in the
  // textarea; the quick-add input handles plain Enter itself.
  // While the editor shows the choice after a refused Save, the shortcut
  // does nothing: the user picks one of the two buttons.
  useSubmitShortcut(editTextareaRef, () => handleSave(), editing && !saving && !editConflict && !!editContent.trim());
  useSubmitShortcut(quickAddInputRef, () => handleQuickAdd(), quickAddOpen && !quickAddSaving && !!quickAddText.trim());
  // Esc cancels the edit (matches the Cancel button). The quick-add input
  // handles its own Esc inline.
  useEscapeKey(closeEditor, editing && !saving);

  const generatedByLabel = (g) => {
    if (g === 'user' || g === 'manual') return 'edited manually';
    if (g === 'orient_session') return 'Orient session';
    if (g === 'voice_session') return 'Voice';
    if (g === 'revert') return 'reverted';
    if (g === 'import') return 'imported';
    return g;
  };

  const sections = todo ? parseTodoSections(todo.content) : [];

  if (loading) {
    return (
      <div style={{ padding: '60px 24px', maxWidth: '800px', margin: '0 auto' }}>
        <ArtifactsNav />
      </div>
    );
  }

  return (
    <div style={{ padding: '60px 24px', maxWidth: '800px', margin: '0 auto' }}>
      <ArtifactsNav />
      {/* Header */}
      <div style={{ marginBottom: '8px', display: 'flex', alignItems: 'baseline', gap: '16px', flexWrap: 'wrap' }}>
        <h1 style={{
          fontFamily: 'var(--serif)',
          fontSize: '2rem',
          fontWeight: 300,
          color: 'var(--text-primary)',
          margin: 0,
        }}>
          Todo
        </h1>

        {todo && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px', flex: '1 1 auto' }}>
            <button
              onClick={() => {
                if (editing) { if (!editConflict) handleSave(); } else { openEditor(); }
              }}
              style={{
                background: 'none', border: 'none', cursor: 'pointer', padding: 0,
                fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
                color: 'var(--text-muted)',
                display: 'flex', alignItems: 'center', gap: '6px',
              }}
            >
              <span style={{
                width: '6px', height: '6px', borderRadius: '50%',
                background: 'var(--success)', display: 'inline-block',
              }} />
              v{todo.version_number} &middot; {formatDate(todo.created_at)}
            </button>
            <button
              onClick={handleOpenHistory}
              style={{
                background: 'none', border: 'none', cursor: 'pointer', padding: 0,
                fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
                color: 'var(--text-muted)', opacity: 0.7,
                textDecoration: 'underline',
              }}
            >
              history
            </button>
            {/* Quick-add task (#108) */}
            {!editing && (
              <button
                onClick={() => {
                  setQuickAddOpen(v => !v);
                  // Focus the input on the next tick once it's mounted.
                  setTimeout(() => {
                    if (quickAddInputRef.current) quickAddInputRef.current.focus();
                  }, 0);
                }}
                aria-label="Quick-add task"
                title="Quick-add task to Today"
                style={{
                  background: 'none',
                  border: '1px solid var(--border)',
                  borderRadius: '50%',
                  width: '24px', height: '24px',
                  cursor: 'pointer', padding: 0,
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontFamily: 'var(--sans)', fontSize: '1rem', fontWeight: 300,
                  lineHeight: 1,
                  color: quickAddOpen ? 'var(--accent)' : 'var(--text-muted)',
                  borderColor: quickAddOpen ? 'var(--accent)' : 'var(--border)',
                  transition: 'all 0.2s ease',
                }}
              >
                {quickAddOpen ? '×' : '+'}
              </button>
            )}
            {/* ⋮ with Edit only, like a built-in artifact (#603; Peter:
                the todo list behaves like Predictions, editable, never
                deleted). */}
            {!editing && (
              <BubbleKebabMenu
                inline
                visible
                items={[{ label: 'Edit', action: openEditor, color: 'var(--text-primary)' }]}
                style={{ marginLeft: 'auto' }}
              />
            )}
          </div>
        )}
      </div>

      {/* Quick-add input row (#108) */}
      {todo && quickAddOpen && !editing && (
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', marginBottom: '8px' }}>
          <input
            ref={quickAddInputRef}
            value={quickAddText}
            onChange={(e) => setQuickAddText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {
                e.preventDefault();
                handleQuickAdd();
              } else if (e.key === 'Escape') {
                setQuickAddOpen(false);
                setQuickAddText('');
              }
            }}
            placeholder="Add a task to Today and press Enter"
            disabled={quickAddSaving}
            style={{
              flex: 1,
              background: 'var(--bg-input)',
              border: '1px solid var(--border)',
              borderRadius: '6px',
              color: 'var(--text-primary)',
              fontFamily: 'var(--sans)',
              fontSize: '0.85rem',
              fontWeight: 300,
              padding: '8px 12px',
            }}
          />
        </div>
      )}

      {/* Meta line */}
      {todo && (
        <p style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.75rem',
          fontWeight: 300,
          color: 'var(--text-muted)',
          margin: '0 0 16px 0',
          opacity: 0.7,
        }}>
          Last updated by {generatedByLabel(todo.generated_by)} &middot; {formatDate(todo.created_at)}
        </p>
      )}

      {/* Accent divider */}
      <div style={{ height: '1px', background: 'var(--accent-dim)', opacity: 0.3, marginBottom: '24px' }} />

      {/* No todo yet */}
      {!todo && !editing && (
        <div style={{ textAlign: 'center', padding: '40px 0' }}>
          <p style={{
            color: 'var(--text-secondary)', fontFamily: 'var(--sans)',
            fontSize: '0.9rem', fontWeight: 300, lineHeight: 1.7,
            maxWidth: '38em', margin: '0 auto 16px',
          }}>
            Your todo list is the concrete counterpart to intentions — specific,
            finishable tasks; as you write and talk, the AI notices completions,
            new items, and priorities, and proposes updates that apply only when
            you confirm.
          </p>
          <p style={{ color: 'var(--text-muted)', fontFamily: 'var(--sans)', fontSize: '0.9rem', marginBottom: '16px' }}>
            No todo list yet. Create one to track your tasks.
          </p>
          <button
            onClick={handleCreate}
            style={{
              padding: '10px 24px',
              background: 'var(--accent)',
              border: 'none',
              borderRadius: '6px',
              color: 'var(--bg-deep)',
              fontFamily: 'var(--sans)',
              fontSize: '0.85rem',
              fontWeight: 400,
              cursor: 'pointer',
            }}
          >
            Create Todo
          </button>
        </div>
      )}

      {/* Editing mode */}
      {editing && (
        <div>
          {editConflict && (
            <EditConflictNotice
              opened={editBase}
              newest={editConflict}
              saving={saving}
              onSaveMine={handleSaveMineAnyway}
              onShowNewest={handleShowNewest}
            />
          )}
          <textarea
            ref={editTextareaRef}
            value={editContent}
            onChange={(e) => setEditContent(e.target.value)}
            style={{
              width: '100%',
              minHeight: '400px',
              background: 'var(--bg-input)',
              border: '1px solid var(--border)',
              borderRadius: '8px',
              color: 'var(--text-primary)',
              fontFamily: 'var(--sans)',
              fontSize: '0.85rem',
              fontWeight: 300,
              padding: '16px',
              lineHeight: 1.6,
              resize: 'vertical',
            }}
          />
          <div style={{ marginTop: '12px', display: 'flex', gap: '8px' }}>
            {!editConflict && (
              <button
                onClick={handleSave}
                disabled={saving}
                style={{
                  padding: '8px 20px',
                  background: 'var(--accent)',
                  border: 'none',
                  borderRadius: '6px',
                  color: 'var(--bg-deep)',
                  fontFamily: 'var(--sans)',
                  fontSize: '0.85rem',
                  fontWeight: 400,
                  cursor: saving ? 'not-allowed' : 'pointer',
                  opacity: saving ? 0.6 : 1,
                }}
              >
                {saving ? 'Saving...' : 'Save'}
              </button>
            )}
            <button
              onClick={closeEditor}
              style={{
                padding: '8px 20px',
                background: 'none',
                border: '1px solid var(--border)',
                borderRadius: '6px',
                color: 'var(--text-muted)',
                fontFamily: 'var(--sans)',
                fontSize: '0.85rem',
                cursor: 'pointer',
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Rendered checklist */}
      {todo && !editing && (
        <div>
          {sections.map((section, i) => (
            <div key={i} style={{ marginBottom: '2.5rem' }}>
              <div style={{
                fontSize: '0.68rem', letterSpacing: '0.18em', textTransform: 'uppercase',
                color: 'var(--accent)', opacity: 0.6, marginBottom: '1.2rem',
                display: 'flex', alignItems: 'center', gap: '8px',
                fontFamily: 'var(--sans)', fontWeight: 500,
              }}>
                <span>{section.title}</span>
                <span style={{
                  color: 'var(--text-muted)', fontWeight: 300,
                  fontSize: '0.65rem', letterSpacing: '0.05em',
                  textTransform: 'none',
                }}>
                  {countAllItems(section.items)}
                </span>
              </div>
              {section.items.map((item, j) => (
                <TodoItem key={j} item={item} onToggle={handleToggle} onInsertAfter={handleInsertAfter} addingKey={addingKey} setAddingKey={setAddingKey} />
              ))}
              {section.items.length === 0 && (
                <p style={{ color: 'var(--text-muted)', fontSize: '0.8rem', fontStyle: 'italic', padding: '4px 0' }}>
                  No items
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {/* The user's texts kept by "Show the newest list" (#476): under the
          editor, and still here after it closes, until each is discarded. */}
      {keptTexts.map((text, i) => (
        <KeptText
          key={text}
          text={text}
          label={keptTexts.length > 1
            ? `Your text, not saved (${i + 1} of ${keptTexts.length})`
            : 'Your text, not saved'}
          onCopy={() => handleCopyKept(text)}
          onDiscard={() => handleDiscardKept(i)}
        />
      ))}

      {/* Version History Drawer */}
      <VersionHistoryDrawer
        isOpen={drawerOpen}
        onClose={() => { setDrawerOpen(false); setSelectedVersionId(null); setVersionContent(null); setPreviousVersionContent(null); }}
        title="Todo History"
        versions={versions}
        selectedVersionId={selectedVersionId}
        onSelectVersion={handleSelectVersion}
        versionContent={versionContent}
        previousVersionContent={previousVersionContent}
        onRevert={handleRevert}
        documentName="todo list"
      />
    </div>
  );
}
