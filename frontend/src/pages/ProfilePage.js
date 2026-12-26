import React, { useState, useEffect, useCallback, useRef } from 'react';
import MarkdownBody from '../components/MarkdownBody';
import api from '../api';
import VersionHistoryDrawer from '../components/VersionHistoryDrawer';
import ArtifactsNav from '../components/ArtifactsNav';
import BubbleKebabMenu from '../components/BubbleKebabMenu';
import SpeakerIcon from '../components/SpeakerIcon';
import RegenerateTtsDialog from '../components/RegenerateTtsDialog';
import { useUser } from '../contexts/UserContext';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import useEscapeKey from '../hooks/useEscapeKey';
import { formatDate } from '../utils/date';

// Share of imported sources in the profile's corpus, by tokens — e.g.
// " (96% public tweets)". Loore-native writing is the default and stays
// unmarked, so this renders nothing for a pure-Loore profile.
const ORIGIN_LABELS = {
  twitter: 'public tweets',
  chatgpt: 'ChatGPT imports',
  claude: 'Claude imports',
  markdown: 'markdown imports',
};
function formatSourceMix(stats) {
  if (!stats) return '';
  const total = Object.values(stats).reduce((a, s) => a + (s.tokens || 0), 0);
  if (!total) return '';
  const parts = Object.entries(stats)
    .filter(([origin]) => origin !== 'loore')
    .map(([origin, s]) => [origin, Math.round((s.tokens || 0) / total * 100)])
    .filter(([, pct]) => pct > 0)
    .sort((a, b) => b[1] - a[1])
    .map(([origin, pct]) => `${pct}% ${ORIGIN_LABELS[origin] || origin}`);
  return parts.length ? ` (${parts.join(', ')})` : '';
}

export default function ProfilePage() {
  const { user } = useUser();
  const [profile, setProfile] = useState(null);
  const [versionNumber, setVersionNumber] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [saving, setSaving] = useState(false);
  const editTextareaRef = useRef(null);
  // Ask whether to keep/regenerate stale TTS when editing a profile that
  // has generated audio (#66).
  const [showTtsDialog, setShowTtsDialog] = useState(false);

  // Version history drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [versions, setVersions] = useState([]);
  const [selectedVersionId, setSelectedVersionId] = useState(null);
  const [versionContent, setVersionContent] = useState(null);
  const [previousVersionContent, setPreviousVersionContent] = useState(null);

  // Profile generation in progress — either pipeline (#258): the backend
  // user payload says so on load, the watcher's events afterwards.
  const [generating, setGenerating] = useState(false);
  const [failMessage, setFailMessage] = useState('');

  useEffect(() => {
    if (user?.profile_generation_task_id || user?.profile_batch_pending
        || user?.profile_merge_pending) {
      setGenerating(true);
    }
  }, [user]);

  // Listen for generation started from the UI (handles already-mounted case)
  useEffect(() => {
    const handler = () => setGenerating(true);
    window.addEventListener('loore_profile_started', handler);
    return () => window.removeEventListener('loore_profile_started', handler);
  }, []);

  // Progress + completion arrive from the app-wide
  // ProfileGenerationWatcher (#131) — this page no longer polls.
  const [genProgress, setGenProgress] = useState(0);
  const [genData, setGenData] = useState(null);

  // The user's edit wins (#420): while the editor holds text that differs
  // from the version it started from, a version that lands (a build saves one
  // per chunk) is held here instead of replacing the editor's text or the
  // version the edit is based on. Cancel or Save then shows the latest.
  const [newerProfile, setNewerProfile] = useState(null);
  const editStateRef = useRef({ editing: false, dirty: false, baseId: null });

  const fetchProfile = useCallback(async ({ force = false } = {}) => {
    try {
      const res = await api.get('/dashboard');
      const latestProfile = res.data.latest_profile;
      const { editing: isEditing, dirty, baseId } = editStateRef.current;
      if (!force && isEditing && dirty) {
        if (latestProfile && latestProfile.id !== baseId) {
          setNewerProfile(latestProfile);
        }
        setLoading(false);
        return;
      }
      setNewerProfile(null);
      setProfile(latestProfile);
      if (latestProfile) {
        setEditContent(latestProfile.content);
      }
      setLoading(false);
    } catch (err) {
      console.error('Failed to load profile:', err);
      setLoading(false);
    }
  }, []);

  // Id of the version on screen, for the chunk-landed check below without
  // re-subscribing on every profile change.
  const shownProfileIdRef = useRef(null);
  const newerIdRef = useRef(null);
  useEffect(() => {
    newerIdRef.current = newerProfile?.id ?? null;
  }, [newerProfile]);
  useEffect(() => {
    shownProfileIdRef.current = profile?.id ?? null;
  }, [profile]);

  useEffect(() => {
    editStateRef.current = {
      editing,
      dirty: editing && editContent !== (profile?.content ?? ''),
      baseId: profile?.id ?? null,
    };
  }, [editing, editContent, profile]);

  useEffect(() => {
    const onProgress = (e) => {
      const d = e.detail || {};
      if (d.running) {
        setGenerating(true);
        setGenProgress(d.progress || 0);
        setGenData(d.message ? { message: d.message, source: d.source } : null);
        // A chunked build saves a version per chunk; show each as it lands.
        if (d.latestProfileId && d.latestProfileId !== shownProfileIdRef.current
            && d.latestProfileId !== newerIdRef.current) {
          fetchProfile();
        }
        return;
      }
      if (d.status === 'failed' || d.status === 'stalled') {
        setFailMessage(d.status === 'failed'
          ? 'Generation failed'
          : 'Generation stopped before finishing');
        setTimeout(() => setFailMessage(''), 5000);
      }
    };
    const onDone = () => {
      setGenerating(false);
      setGenProgress(0);
      setGenData(null);
      fetchProfile();
    };
    window.addEventListener('loore_profile_progress', onProgress);
    window.addEventListener('loore_profile_done', onDone);
    return () => {
      window.removeEventListener('loore_profile_progress', onProgress);
      window.removeEventListener('loore_profile_done', onDone);
    };
  }, [fetchProfile]);

  useEffect(() => {
    fetchProfile();
  }, [fetchProfile]);

  // Fetch version count when profile loads
  useEffect(() => {
    if (profile) {
      api.get('/profile/versions').then(res => {
        setVersions(res.data.versions);
        setVersionNumber(res.data.versions.length);
      }).catch(() => {});
    }
  }, [profile]);

  const handleSave = async (regenerateTts) => {
    if (!editContent.trim()) return;

    // Editing a profile that has generated TTS and whose text changed:
    // ask whether to keep or regenerate the now-stale audio first (#66).
    if (
      profile && profile.has_tts && regenerateTts === undefined
      && editContent !== profile.content
    ) {
      setShowTtsDialog(true);
      return;
    }

    setSaving(true);
    try {
      if (profile) {
        await api.put(`/profile/${profile.id}`, {
          content: editContent,
          ...(regenerateTts && { regenerate_tts: true }),
        });
      } else {
        await api.post('/profile', { content: editContent });
      }
      setEditing(false);
      await fetchProfile({ force: true });
    } catch (err) {
      console.error('Failed to save profile:', err);
    }
    setSaving(false);
  };

  const handleOpenHistory = async () => {
    setDrawerOpen(true);
    try {
      const res = await api.get('/profile/versions');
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
        api.get(`/profile/versions/${id}`),
        prev ? api.get(`/profile/versions/${prev.id}`) : Promise.resolve(null),
      ]);
      setVersionContent(res.data.profile.content);
      if (prevRes) setPreviousVersionContent(prevRes.data.profile.content);
    } catch (err) {
      console.error('Failed to load version:', err);
    }
  };

  const handleRevert = async (id) => {
    try {
      await api.post(`/profile/revert/${id}`);
      await fetchProfile({ force: true });
      setDrawerOpen(false);
      setSelectedVersionId(null);
      setVersionContent(null);
      setPreviousVersionContent(null);
    } catch (err) {
      console.error('Failed to revert:', err);
    }
  };

  // Cancel leaves the editor and shows the latest version, including one that
  // landed while the user was editing.
  const cancelEdit = useCallback(() => {
    setEditing(false);
    if (newerProfile) {
      setProfile(newerProfile);
      setEditContent(newerProfile.content);
      setNewerProfile(null);
    }
  }, [newerProfile]);

  // Cmd+Return / Ctrl+Enter saves the profile while editing (#129).
  useSubmitShortcut(editTextareaRef, () => handleSave(), editing && !saving && !!editContent.trim());
  // Esc cancels the edit (matches the Cancel button).
  useEscapeKey(cancelEdit, editing && !saving);

  // Edit from the version badge or the ⋮ menu: the same form.
  const openEditor = () => {
    if (!profile) return;
    setEditing(true);
    setEditContent(profile.content);
  };

  // Generation progress indicator: in the meta line once a profile
  // exists, on its own before the first one.
  const progress = (generating || failMessage) && (
    <span style={{
      fontFamily: 'var(--sans)',
      fontSize: '0.85rem',
      fontWeight: 300,
      color: failMessage ? 'var(--text-muted)' : 'var(--accent)',
      animation: generating ? 'pulse 2s ease-in-out infinite' : 'none',
    }}>
      {failMessage || (genData?.message
        // Only the sync task reports a within-step percentage; a batch
        // step's label already reads "Chunk n of ~N", and a late final
        // merge (#731) is one call.
        ? (genData.source === 'sync'
          ? `${genData.message} \u00b7 ${genProgress || 0}%`
          : genData.message)
        : 'Starting generation...')}
    </span>
  );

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
          Profile
        </h1>

        {profile && (
          <SpeakerIcon
            profileId={profile.id}
            content={profile.content}
            isPublic={profile.privacy_level === 'public'}
            aiUsage={profile.ai_usage}
            hasTts={!!profile.has_tts}
            onTtsGenerated={() => setProfile(prev => prev ? { ...prev, has_tts: true } : prev)}
          />
        )}

        {profile && (
          <div style={{
            display: 'flex', alignItems: 'center', gap: '12px', flex: '1 1 auto', flexWrap: 'wrap',
          }}>
            <button
              onClick={() => {
                if (editing) { handleSave(); } else { openEditor(); }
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
              v{versionNumber} &middot; {formatDate(profile.created_at)}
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
            {progress}
            {/* ⋮ with Edit only, like a built-in artifact (#603; Peter:
                the profile behaves like Predictions, editable, never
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

        {/* Before the first profile there is no meta line to sit in. */}
        {!profile && progress}
      </div>

      {/* Meta line */}
      {profile && (
        <p style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.75rem',
          fontWeight: 300,
          color: 'var(--text-muted)',
          margin: '0 0 16px 0',
          opacity: 0.7,
        }}>
          {profile.source_tokens_used
            ? `Built from ~${profile.source_tokens_used.toLocaleString()} tokens of writing`
            : `Generated from ${profile.tokens_used?.toLocaleString() || 0} tokens`}
          {formatSourceMix(profile.source_origin_stats)}
          {' '}&middot; {profile.generated_by}
          {profile.source_data_cutoff && (
            <> &middot; Data through {formatDate(profile.source_data_cutoff, { relative: false })}</>
          )}
        </p>
      )}

      {/* While a rebuild runs, the page can show a text that lacks an
          earlier edit (#619). */}
      {profile?.edits_waiting && (
        <p role="status" style={{
          fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
          color: 'var(--accent)', margin: '0 0 16px 0',
        }}>
          Some of your edits are not in this version yet. The next update
          adds them.
        </p>
      )}

      {/* Accent divider */}
      <div style={{ height: '1px', background: 'var(--accent-dim)', opacity: 0.3, marginBottom: '24px' }} />

      {/* Content — the empty state doubles as the first-visit explainer for
          the artifacts workspace (the top-nav "Artifacts" link lands here). */}
      {!profile && !editing && (
        <div style={{ textAlign: 'center', padding: '40px 0' }}>
          <p style={{
            color: 'var(--text-secondary)',
            fontFamily: 'var(--sans)',
            fontSize: '0.9rem',
            fontWeight: 300,
            lineHeight: 1.7,
            maxWidth: '38em',
            margin: '0 auto 16px',
          }}>
            Your profile is a living document the AI writes about you as you
            use Loore — what you're working on, what you care about, how
            you've changed.
          </p>
          <p style={{
            color: 'var(--text-muted)',
            fontFamily: 'var(--sans)',
            fontSize: '0.9rem',
            fontWeight: 300,
            lineHeight: 1.7,
            maxWidth: '38em',
            margin: '0 auto 16px',
          }}>
            It's the first of your artifacts — the row above: documents you
            and the AI keep together. Todo and Intentions hold what you mean
            to do; Memory holds what the AI has learned. They start empty and
            fill in as you write and talk.
          </p>
          <p style={{
            color: 'var(--text-muted)',
            fontFamily: 'var(--sans)',
            fontSize: '0.9rem',
            fontWeight: 300,
            marginBottom: '20px',
          }}>
            There's nothing to set up. Start writing, and this page will
            follow — or write the first version yourself.
          </p>
          <button
            onClick={() => { setEditing(true); setEditContent(''); }}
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
            Write Profile
          </button>
        </div>
      )}

      {editing && (
        <div>
          {newerProfile && (
            <p role="status" style={{
              fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
              color: 'var(--accent)', margin: '0 0 12px 0',
            }}>
              A newer version of your profile was saved while you were editing.
              Your text is unchanged. Saving keeps it as a new version; cancel
              to see the newer one.
            </p>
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
            <button
              onClick={() => handleSave()}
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
            <button
              onClick={cancelEdit}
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

      {profile && !editing && (
        <div className="loore-profile" style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.9rem',
          fontWeight: 300,
          color: 'var(--text-secondary)',
          lineHeight: 1.7,
        }}>
          <MarkdownBody>{profile.content}</MarkdownBody>
        </div>
      )}

      {/* Version History Drawer */}
      <VersionHistoryDrawer
        isOpen={drawerOpen}
        onClose={() => { setDrawerOpen(false); setSelectedVersionId(null); setVersionContent(null); setPreviousVersionContent(null); }}
        title="Profile History"
        versions={versions}
        selectedVersionId={selectedVersionId}
        onSelectVersion={handleSelectVersion}
        versionContent={versionContent}
        previousVersionContent={previousVersionContent}
        onRevert={handleRevert}
        documentName="profile"
      />
      <RegenerateTtsDialog
        open={showTtsDialog}
        onClose={() => setShowTtsDialog(false)}
        onChoice={(regenerate) => {
          setShowTtsDialog(false);
          handleSave(regenerate);
        }}
      />
    </div>
  );
}
