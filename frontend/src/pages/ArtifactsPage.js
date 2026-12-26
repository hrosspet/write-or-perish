import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import MarkdownBody from '../components/MarkdownBody';
import IntentionsView from '../components/IntentionsView';
import IntroductionsLink from '../components/introductions/IntroductionsLink';
import api from '../api';
import ArtifactsNav from '../components/ArtifactsNav';
import BubbleKebabMenu from '../components/BubbleKebabMenu';
import DeleteConfirmDialog from '../components/DeleteConfirmDialog';
import VersionHistoryDrawer from '../components/VersionHistoryDrawer';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import useEscapeKey from '../hooks/useEscapeKey';
import { compareArtifacts, neighborAfterDelete } from '../utils/artifactKinds';
import {
  NEWER_ARTIFACT_EDIT_MESSAGE, NEWER_ARTIFACT_MESSAGE, insertEdit, isContentChanged,
  tickEdit, useChecklistEdits,
} from '../utils/markdown';
import { NewerVersionNotice } from '../components/NewerVersionNotice';
import { formatDate } from '../utils/date';
import { whenShown } from '../utils/whenOpened';

const MatchingSwitch = whenShown(() => import('../components/intentions/MatchingSwitch'));
const YourIntentions = whenShown(() => import('../components/intentions/YourIntentions'));

const KIND_BLURBS = {
  memory: "Durable facts the AI remembers about you across sessions. It updates this on its own as you talk.",
  scratchpad: "The AI's working notes for ongoing threads — where it left off, open questions.",
  intentions: "Your longer-running aspirations — noticed, clarified, and tracked together with the AI. Fulfilled or consciously released, both count.",
};

// Longer intro shown in a kind's empty state (above the generic "Nothing
// here yet"). Distilled from the agentic prompt's description of the kind.
const KIND_EMPTY_INTROS = {
  intentions: "Intentions are your longer-running aspirations — the communication layer between your conscious goals and your subconscious orientation: directional rather than specific, quietly shaping which opportunities you notice and reach for.",
  ai_preferences: "AI Interaction Preferences are your standing notes on how the AI should work with you — tone, style, boundaries, topics to leave alone — written by you or noted by the AI when you express one, and honored in every conversation.",
  external_digest: "The Saved References Digest is a compact topic map of the tweets and bookmarks you saved elsewhere and imported into Loore — the AI reads it to judge whether your references hold something relevant before searching them, and it rebuilds itself after each import.",
};

const titleFromKind = (k) =>
  k.replace(/[-_]/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

export default function ArtifactsPage() {
  const { kind: kindParam } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { addToast } = useToast();
  // The buttons of the intentions and the switch above them exist only
  // where Introductions is available to the account.
  const { user } = useUser() || {};
  const ownsIntentions = !!(user && user.introductions_available);
  const [artifacts, setArtifacts] = useState([]);
  // Kinds the user deleted (#603): a link to one says so instead of
  // opening an empty artifact under its name.
  const [deletedKinds, setDeletedKinds] = useState([]);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [activeKind, setActiveKind] = useState(kindParam || 'memory');
  const [versionNumber, setVersionNumber] = useState(null);
  const [pendingNav, setPendingNav] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [editDescription, setEditDescription] = useState('');
  // The text the edit form was opened on ('' for an artifact with no version
  // yet; null while creating a new kind): its Save is refused when the
  // artifact changed since (#799), and the form keeps its text.
  const [editBase, setEditBase] = useState(null);
  const [editConflict, setEditConflict] = useState(false);
  const [saving, setSaving] = useState(false);
  const [creatingKind, setCreatingKind] = useState(false);
  const [newKind, setNewKind] = useState('');

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [versions, setVersions] = useState([]);
  const [selectedVersionId, setSelectedVersionId] = useState(null);
  const [versionContent, setVersionContent] = useState(null);
  const [previousVersionContent, setPreviousVersionContent] = useState(null);

  const editTextareaRef = useRef(null);
  const editDescRef = useRef(null);
  const newKindRef = useRef(null);

  const fetchArtifacts = useCallback(async () => {
    try {
      const res = await api.get('/artifacts');
      setArtifacts(res.data.artifacts);
      setDeletedKinds(res.data.deleted_kinds || []);
      setLoading(false);
    } catch (err) {
      console.error('Failed to load artifacts:', err);
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchArtifacts();
  }, [fetchArtifacts]);

  // View ping for the admin Activity tab — once per kind per visit,
  // fire-and-forget (a failure must never affect the page).
  // Not for a deleted artifact (#603): a view of it would name it again
  // after the cleanup removed its views. So the ping waits for the list.
  const viewedKindsRef = useRef(new Set());
  const activeDeleted = deletedKinds.includes(activeKind)
    && !artifacts.some((a) => a.kind === activeKind);
  useEffect(() => {
    if (loading || !activeKind || creatingKind || activeDeleted
        || viewedKindsRef.current.has(activeKind)) return;
    viewedKindsRef.current.add(activeKind);
    api.post(`/artifacts/${activeKind}/viewed`).catch(() => {});
  }, [activeKind, creatingKind, loading, activeDeleted]);

  // Deep-link: /artifacts/:kind selects that artifact (e.g. predictions, or
  // a custom one opened from the nav dropdown). Switching kinds always
  // leaves edit mode so one artifact's draft can't leak onto another.
  useEffect(() => {
    if (kindParam) {
      setActiveKind(kindParam);
      setEditing(false);
      setCreatingKind(false);
    }
  }, [kindParam]);

  // The nav "+" (on any page) routes here with ?create=1 — open the inline
  // create form, then clear the flag.
  useEffect(() => {
    if (searchParams.get('create') === '1') {
      setCreatingKind(true);
      setNewKind('');
      setEditContent('');
      setEditBase(null);
      setEditConflict(false);
      setEditDescription('');
      setEditing(true);
      const next = new URLSearchParams(searchParams);
      next.delete('create');
      setSearchParams(next, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Version count for the active artifact's header badge (only when it has
  // content). Refetched on kind switch and whenever the current version row
  // changes (a save, a revert, or a checklist click that started a new
  // version) — not on every content change, so ticking boxes doesn't
  // refetch the version list each click.
  const activeRow = artifacts.find((x) => x.kind === activeKind);
  const activeVersionId = activeRow && activeRow.created_at ? activeRow.id : null;
  useEffect(() => {
    if (activeVersionId == null) { setVersionNumber(null); return; }
    api.get(`/artifacts/${activeKind}/versions`)
      .then((res) => setVersionNumber(res.data.versions.length))
      .catch(() => setVersionNumber(null));
  }, [activeKind, activeVersionId]);

  // Clickable checklists and the hover "+" in the rendered artifact, as on
  // a node. PATCH edits the user's own latest version in place, or starts
  // a new version when the AI wrote the latest one or a session pinned it;
  // the response's row metadata replaces ours either way (content stays
  // the optimistic local copy, so a slow response can't undo a later click).
  // Each click is saved only over the text the page shows (base_content,
  // #795), one after the other: when the artifact changed elsewhere (the
  // AI wrote a version, another tab ticked a box) nothing is saved, the
  // click is undone and a toast asks for a reload.
  const artifactsRef = useRef(artifacts);
  artifactsRef.current = artifacts;
  const applyChecklistEdit = useChecklistEdits({
    getContent: (kind) => artifactsRef.current.find((a) => a.kind === kind)?.content,
    setContent: (kind, content) => {
      setArtifacts((prev) => prev.map((a) => (a.kind === kind ? { ...a, content } : a)));
    },
    save: (kind, content, base) => api.patch(`/artifacts/${kind}`, { content, base_content: base })
      .then((res) => {
        const saved = res.data.artifact;
        setArtifacts((prev) => prev.map((a) => (a.kind === saved.kind
          ? { ...a, id: saved.id, generated_by: saved.generated_by, created_at: saved.created_at }
          : a)));
      }),
    newerMessage: NEWER_ARTIFACT_MESSAGE,
    notify: addToast,
  });
  // `occurrence` of `count`: which of the lines with this text was clicked,
  // so equal lines are not ticked together (MarkdownBody, toggleCheckbox).
  const handleCheckboxToggle = useCallback((itemText, checked, occurrence, count) => applyChecklistEdit(
    activeKind, tickEdit(itemText, checked, occurrence, count), "Couldn't save change",
  ), [applyChecklistEdit, activeKind]);
  const handleTaskInsert = useCallback((afterItemText, newText, occurrence, count) => applyChecklistEdit(
    activeKind, insertEdit(afterItemText, newText, occurrence, count), "Couldn't add task",
  ), [applyChecklistEdit, activeKind]);

  // The list as the server has it, after one of the Intentions page's
  // buttons (or when it turned out to have changed elsewhere).
  const showIntentions = useCallback((saved) => {
    setArtifacts((prev) => (prev.some((a) => a.kind === saved.kind)
      ? prev.map((a) => (a.kind === saved.kind ? { ...a, ...saved } : a))
      : [...prev, saved]));
    window.dispatchEvent(new CustomEvent('loore_artifacts_changed'));
  }, []);

  // Surface a kind that has no row yet (not a default, not created) as an
  // empty, editable artifact so deep links never land on a blank page —
  // unless the user deleted it (#603): that link says so instead.
  const synthetic = !artifacts.some((a) => a.kind === activeKind) && !activeDeleted
    ? {
        id: null, kind: activeKind, title: titleFromKind(activeKind),
        content: '', generated_by: null, created_at: null,
        privacy_level: 'private', ai_usage: 'chat',
      }
    : null;
  // Built-in kinds first (canonical order), then custom kinds alphabetically
  // — same ordering as the nav dropdown.
  const tabArtifacts = (synthetic ? [...artifacts, synthetic] : artifacts)
    .slice()
    .sort(compareArtifacts);
  const active = tabArtifacts.find((a) => a.kind === activeKind) || null;

  // Unsaved-changes guard: block in-app navigation (bubble clicks, top nav,
  // back) while the edit UI holds changes, so edits aren't silently lost or
  // misattributed to whatever the user navigates to.
  const dirty = editing && (
    creatingKind
      ? !!(newKind || editContent.trim() || editDescription.trim())
      : (editContent !== (active?.content || '')
         || editDescription !== (active?.description || ''))
  );
  // The app uses a component <BrowserRouter>, so router-level useBlocker
  // isn't available. Guard the ArtifactsNav bubbles directly (the reported
  // vector) and use beforeunload for tab close — same pattern as
  // useVoiceSession. Switching kinds also resets edit state (see the
  // kindParam effect), so a draft can never be saved to the wrong artifact.
  const handleNavGuard = (to) => {
    if (dirty) setPendingNav(to);
    else navigate(to);
  };

  // Warn on tab close / reload while editing with unsaved changes.
  useEffect(() => {
    if (!dirty) return undefined;
    const handler = (e) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty]);

  const handleSave = async (kind) => {
    setSaving(true);
    setEditConflict(false);
    try {
      await api.put(`/artifacts/${kind}`, {
        content: editContent,
        description: editDescription.trim(),
        generated_by: 'user',
        ...(!creatingKind && editBase !== null && { base_content: editBase }),
      });
      await fetchArtifacts();
      window.dispatchEvent(new CustomEvent('loore_artifacts_changed'));
      setEditing(false);
      setCreatingKind(false);
      setActiveKind(kind);
      // Keep the URL in sync with the active artifact (a fresh create came
      // from a different kind's URL) so only one bubble highlights.
      navigate(`/artifacts/${kind}`);
    } catch (err) {
      if (isContentChanged(err)) {
        // Nothing saved: the artifact changed since the form was opened
        // (the AI wrote a version, a box was ticked in another tab). The
        // form stays open with the person's text.
        setEditConflict(true);
      } else {
        console.error('Failed to save artifact:', err);
      }
    }
    setSaving(false);
  };

  // Cmd+Return / Ctrl+Enter saves while editing (#129), from any of the edit
  // fields. Matches the Save button's enabled state: a description is always
  // required, and a new kind also needs a name (content stays optional).
  const saveEnabled = editing && !saving
    && !(creatingKind && !newKind) && !!editDescription.trim();
  const saveShortcut = () => handleSave(creatingKind ? newKind : activeKind);
  useSubmitShortcut(newKindRef, saveShortcut, saveEnabled);
  useSubmitShortcut(editDescRef, saveShortcut, saveEnabled);
  useSubmitShortcut(editTextareaRef, saveShortcut, saveEnabled);
  // Esc cancels the edit/create form (matches the Cancel button at l.343).
  useEscapeKey(() => { setEditing(false); setCreatingKind(false); }, editing && !saving);

  const handleOpenHistory = async () => {
    setDrawerOpen(true);
    try {
      const res = await api.get(`/artifacts/${activeKind}/versions`);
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
      // versions is newest-first, so the next entry is the previous
      // version — fetched alongside so the drawer can render a diff.
      const idx = versions.findIndex(v => v.id === id);
      const prev = idx >= 0 ? versions[idx + 1] : null;
      const [res, prevRes] = await Promise.all([
        api.get(`/artifacts/versions/${id}`),
        prev ? api.get(`/artifacts/versions/${prev.id}`) : Promise.resolve(null),
      ]);
      setVersionContent(res.data.artifact.content);
      if (prevRes) setPreviousVersionContent(prevRes.data.artifact.content);
    } catch (err) {
      console.error('Failed to load version:', err);
    }
  };

  const handleRevert = async (id) => {
    try {
      await api.post(`/artifacts/${activeKind}/revert/${id}`);
      await fetchArtifacts();
      window.dispatchEvent(new CustomEvent('loore_artifacts_changed'));
      setDrawerOpen(false);
      setSelectedVersionId(null);
      setVersionContent(null);
      setPreviousVersionContent(null);
    } catch (err) {
      console.error('Failed to revert:', err);
    }
  };

  // Edit from the version badge or the ⋮ menu: the same form.
  const startEdit = () => {
    if (editing || !active) return;
    setEditing(true);
    setEditContent(active.content || '');
    setEditBase(active.content || '');
    setEditConflict(false);
    setEditDescription(active.description || '');
  };

  // Delete (#603): a soft delete of every version on the server. The
  // tab to the right is selected next (the left one when it was the
  // last), and the URL follows.
  const handleConfirmDelete = async () => {
    const target = active;
    setConfirmDelete(false);
    if (!target) return;
    const next = neighborAfterDelete(tabArtifacts, target.kind);
    try {
      await api.delete(`/artifacts/${target.kind}`);
    } catch (err) {
      const data = err.response && err.response.data;
      // Deleted already, in another tab or on the phone: the server says
      // so (404, "deleted": true), and the delete counts as done here too.
      if (!(data && data.deleted)) {
        addToast((data && data.error) || 'Could not delete the artifact.', 4000);
        return;
      }
    }
    addToast(`${target.title} deleted`, 3000);
    setArtifacts((prev) => prev.filter((a) => a.kind !== target.kind));
    setDeletedKinds((prev) => (prev.includes(target.kind) ? prev : [...prev, target.kind]));
    window.dispatchEvent(new CustomEvent('loore_artifacts_changed', {
      detail: { deletedKind: target.kind },
    }));
    if (next) {
      // Selected in the same render as the removal, so the page never
      // shows the deleted kind's "was deleted" state in between.
      setActiveKind(next.kind);
      navigate(`/artifacts/${next.kind}`, { replace: true });
    }
    fetchArtifacts();
  };

  const menuItems = active ? [
    { label: 'Edit', action: startEdit, color: 'var(--text-primary)' },
    ...(active.deletable
      ? [{ label: 'Delete', action: () => setConfirmDelete(true), color: 'var(--accent)' }]
      : []),
  ] : [];

  const generatedByLabel = (g) => {
    if (!g) return null;
    if (g === 'user' || g === 'manual') return 'edited manually';
    if (g === 'agentic_session') return 'AI session';
    return g;
  };

  if (loading) {
    return (
      <div style={{ padding: '60px 24px', maxWidth: '800px', margin: '0 auto' }}>
        <ArtifactsNav activeKind={activeKind} onNavigate={handleNavGuard} creating={creatingKind} />
      </div>
    );
  }

  return (
    <div style={{ padding: '60px 24px', maxWidth: '800px', margin: '0 auto' }}>
      <ArtifactsNav activeKind={activeKind} onNavigate={handleNavGuard} creating={creatingKind} />

      {/* Header: artifact title + version (click -> edit) + date + history */}
      <div style={{ marginBottom: '8px', display: 'flex', alignItems: 'baseline', gap: '16px', flexWrap: 'wrap' }}>
        <h1 style={{
          fontFamily: 'var(--serif)', fontSize: '2rem', fontWeight: 300,
          color: 'var(--text-primary)', margin: 0,
        }}>
          {creatingKind ? 'New artifact' : (active ? active.title : 'Artifacts')}
        </h1>

        {active && !creatingKind && active.created_at && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px', flex: '1 1 auto' }}>
            <button
              onClick={startEdit}
              title="Edit"
              style={{
                background: 'none', border: 'none',
                cursor: editing ? 'default' : 'pointer', padding: 0,
                fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
                color: editing ? 'var(--accent)' : 'var(--text-muted)',
                display: 'flex', alignItems: 'center', gap: '6px',
              }}
            >
              <span style={{
                width: '6px', height: '6px', borderRadius: '50%',
                background: 'var(--success)', display: 'inline-block',
              }} />
              v{versionNumber || 1}
            </button>
            <span style={{
              fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
              color: 'var(--text-muted)', opacity: 0.7,
            }}>
              {formatDate(active.created_at)}
            </span>
            <button
              onClick={handleOpenHistory}
              style={{
                background: 'none', border: 'none', cursor: 'pointer', padding: 0,
                fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
                color: 'var(--text-muted)', opacity: 0.7, textDecoration: 'underline',
              }}
            >
              history
            </button>
            {/* ⋮ at the right end of the meta line (#603): Edit, and
                Delete for custom artifacts. Hidden while the edit form
                is open, so a delete never drops a draft. */}
            {!editing && (
              <BubbleKebabMenu
                inline
                visible
                items={menuItems}
                style={{ marginLeft: 'auto' }}
              />
            )}
          </div>
        )}

      </div>

      {/* Subtitle: description + provenance */}
      {active && !creatingKind && (
        <p style={{
          fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
          color: 'var(--text-muted)', margin: '0 0 16px 0', opacity: 0.7,
        }}>
          {active.description || KIND_BLURBS[active.kind] || 'A persistent document shared between you and the AI.'}
          {active.created_at && (
            <> &middot; last updated by {generatedByLabel(active.generated_by)}</>
          )}
        </p>
      )}

      <div style={{ height: '1px', background: 'var(--accent-dim)', opacity: 0.3, marginBottom: '24px' }} />

      {/* New-kind name input */}
      {creatingKind && editing && (
        <input
          ref={newKindRef}
          value={newKind}
          onChange={(e) => setNewKind(e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, '-'))}
          placeholder="artifact-name (lowercase, dashes)"
          style={{
            width: '100%', marginBottom: '12px',
            background: 'var(--bg-input)', border: '1px solid var(--border)',
            borderRadius: '8px', color: 'var(--text-primary)',
            fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 300,
            padding: '10px 16px',
          }}
        />
      )}

      {/* Editing mode */}
      {editing && (
        <div>
          <input
            ref={editDescRef}
            value={editDescription}
            onChange={(e) => setEditDescription(e.target.value)}
            placeholder="One-line description — what this artifact is for"
            style={{
              width: '100%', marginBottom: '12px',
              background: 'var(--bg-input)', border: '1px solid var(--border)',
              borderRadius: '8px', color: 'var(--text-primary)',
              fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 300,
              padding: '10px 16px',
            }}
          />
          <textarea
            ref={editTextareaRef}
            value={editContent}
            onChange={(e) => setEditContent(e.target.value)}
            placeholder={activeKind === 'memory' && !creatingKind
              ? 'Facts the AI should remember about you...'
              : 'Artifact content (markdown)...'}
            style={{
              width: '100%', minHeight: '300px',
              background: 'var(--bg-input)', border: '1px solid var(--border)',
              borderRadius: '8px', color: 'var(--text-primary)',
              fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 300,
              padding: '16px', lineHeight: 1.6, resize: 'vertical',
            }}
          />
          {editConflict && (
            <NewerVersionNotice message={NEWER_ARTIFACT_EDIT_MESSAGE} text={editContent} />
          )}
          <div style={{ marginTop: '12px', display: 'flex', gap: '8px' }}>
            <button
              onClick={() => handleSave(creatingKind ? newKind : activeKind)}
              disabled={!saveEnabled}
              style={{
                padding: '8px 20px', background: 'var(--accent)', border: 'none',
                borderRadius: '6px', color: 'var(--bg-deep)',
                fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 400,
                cursor: !saveEnabled ? 'not-allowed' : 'pointer', opacity: !saveEnabled ? 0.6 : 1,
              }}
            >
              {saving ? 'Saving...' : 'Save'}
            </button>
            <button
              onClick={() => { setEditing(false); setCreatingKind(false); }}
              style={{
                padding: '8px 20px', background: 'none',
                border: '1px solid var(--border)', borderRadius: '6px',
                color: 'var(--text-muted)', fontFamily: 'var(--sans)',
                fontSize: '0.85rem', cursor: 'pointer',
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {ownsIntentions && active && !editing && active.kind === 'intentions' && (
        <MatchingSwitch />
      )}

      {/* Rendered content */}
      {active && !editing && (
        active.content ? (
          <div className="loore-profile" style={{
            fontFamily: 'var(--sans)', fontSize: '0.92rem', fontWeight: 300,
            color: 'var(--text-secondary)', lineHeight: 1.7,
          }}>
            {active.kind === 'intentions'
              ? (
                <>
                  {ownsIntentions
                    ? <YourIntentions content={active.content} onArtifact={showIntentions} />
                    : <IntentionsView content={active.content} />}
                  <IntroductionsLink />
                </>
              )
              : (
                <MarkdownBody
                  onCheckboxToggle={active.created_at ? handleCheckboxToggle : undefined}
                  onAddTask={active.created_at ? handleTaskInsert : undefined}
                >
                  {active.content}
                </MarkdownBody>
              )}
          </div>
        ) : (
          <div style={{ textAlign: 'center', padding: '40px 0' }}>
            {KIND_EMPTY_INTROS[active.kind] && (
              <p style={{
                color: 'var(--text-secondary)', fontFamily: 'var(--sans)',
                fontSize: '0.9rem', fontWeight: 300, lineHeight: 1.7,
                maxWidth: '38em', margin: '0 auto 16px',
              }}>
                {KIND_EMPTY_INTROS[active.kind]}
              </p>
            )}
            <p style={{ color: 'var(--text-muted)', fontFamily: 'var(--sans)', fontSize: '0.9rem', marginBottom: '16px' }}>
              Nothing here yet. The AI fills this in during Voice and Text sessions,
              <br />or write your own.
            </p>
            <button
              onClick={() => {
                setEditing(true); setEditContent(''); setEditBase('');
                setEditConflict(false); setEditDescription(active.description || '');
              }}
              style={{
                padding: '10px 24px', background: 'var(--accent)', border: 'none',
                borderRadius: '6px', color: 'var(--bg-deep)',
                fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 400,
                cursor: 'pointer',
              }}
            >
              Write {active.title}
            </button>
          </div>
        )
      )}

      {/* A link to an artifact the user deleted (#603). */}
      {activeDeleted && !creatingKind && (
        <p style={{
          textAlign: 'center', padding: '40px 0', margin: 0,
          color: 'var(--text-muted)', fontFamily: 'var(--sans)',
          fontSize: '0.9rem', fontWeight: 300,
        }}>
          This artifact was deleted.
        </p>
      )}

      <DeleteConfirmDialog
        open={confirmDelete && !!active}
        mode="artifact"
        itemTitle={active ? active.title : ''}
        onClose={() => setConfirmDelete(false)}
        onConfirm={handleConfirmDelete}
      />

      {pendingNav && (
        <div style={{
          position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.6)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          zIndex: 2000, padding: '24px',
        }}>
          <div style={{
            background: 'var(--bg-card)', border: '1px solid var(--border)',
            borderRadius: '12px', padding: '24px', width: 'min(420px, 92vw)',
            boxShadow: '0 8px 32px rgba(0,0,0,0.4)',
          }}>
            <h2 style={{
              fontFamily: 'var(--serif)', fontWeight: 300, fontSize: '1.3rem',
              color: 'var(--text-primary)', margin: '0 0 12px 0',
            }}>
              Unsaved changes
            </h2>
            <p style={{
              fontFamily: 'var(--sans)', fontSize: '0.9rem', fontWeight: 300,
              color: 'var(--text-secondary)', margin: '0 0 20px 0', lineHeight: 1.5,
            }}>
              You have unsaved edits to this artifact. Leave without saving?
            </p>
            <div style={{ display: 'flex', gap: '8px', justifyContent: 'flex-end' }}>
              <button
                onClick={() => setPendingNav(null)}
                style={{
                  padding: '8px 18px', background: 'none',
                  border: '1px solid var(--border)', borderRadius: '6px',
                  color: 'var(--text-muted)', fontFamily: 'var(--sans)',
                  fontSize: '0.85rem', cursor: 'pointer',
                }}
              >
                Cancel
              </button>
              <button
                onClick={() => { setEditing(false); setCreatingKind(false); const to = pendingNav; setPendingNav(null); navigate(to); }}
                style={{
                  padding: '8px 18px', background: 'var(--accent)', border: 'none',
                  borderRadius: '6px', color: 'var(--bg-deep)',
                  fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 400,
                  cursor: 'pointer',
                }}
              >
                Leave
              </button>
            </div>
          </div>
        </div>
      )}

      <VersionHistoryDrawer
        isOpen={drawerOpen}
        onClose={() => { setDrawerOpen(false); setSelectedVersionId(null); setVersionContent(null); setPreviousVersionContent(null); }}
        title={`${active ? active.title : ''} History`}
        versions={versions}
        selectedVersionId={selectedVersionId}
        onSelectVersion={handleSelectVersion}
        versionContent={versionContent}
        previousVersionContent={previousVersionContent}
        onRevert={handleRevert}
        documentName={active ? active.title : undefined}
      />
    </div>
  );
}
