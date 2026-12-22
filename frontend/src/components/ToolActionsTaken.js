import React, { useState } from "react";
import { Link } from "react-router-dom";
import api from "../api";
import { refineWordDiffs, collapseUnchanged } from "../utils/diff";
import DiffRows from "./DiffRows";

// What an AI reply's actions read as for someone who is not its owner.
// The server sends them each action's name and outcome only (no search
// query, link, artifact kind or error), so the line names the action and
// links nowhere: a link to /todo or /share would open the viewer's own.
const SHARED_LABELS = {
  propose_todo: () => 'Todo update proposed',
  propose_github_issue: () => 'Issue proposed',
  propose_feedback: () => 'Feedback proposed',
  propose_share: () => 'Share proposed',
  apply_todo_changes: ok => (ok ? 'Todo changes confirmed' : 'Todo apply failed'),
  apply_github_issue: ok => (ok ? 'Issue creation confirmed' : 'Issue creation failed'),
  apply_feedback: ok => (ok ? 'Feedback sent' : 'Feedback send failed'),
  apply_share: ok => (ok ? 'Share saved as a draft' : 'Share save failed'),
  update_ai_preferences: () => 'Preferences updated',
  update_artifact: () => 'Wrote an artifact',
  read_artifact: () => 'Read an artifact',
  read_todo: () => 'Read the todo list',
  semantic_search: () => 'Searched archive & references',
  read_full: ok => (ok ? 'Read in full' : 'Read in full (failed)'),
  // Alchemical Mode (A.230). Which part is locked for a person, or opened,
  // can say how they are, so the name of that action is not said here.
  open_passage: ok => (ok ? 'Opened a passage' : 'Opened no passage'),
  find_in_book: () => 'Looked in the book',
  offer_try: ok => (ok ? 'Something to try' : 'Nothing to try'),
  add_instruction: ok => (ok ? 'Added to My instructions' : 'Not added to My instructions'),
  already_yours: ok => (ok ? 'Found before the book' : 'Not kept'),
  leave_note: ok => (ok ? 'Left a note for next time' : 'Left no note'),
  not_for_me: ok => (ok ? 'Took a passage off the page' : 'Took nothing off the page'),
  set_lock: () => 'Action',
};

export const sharedToolLabel = (tc) => {
  const label = SHARED_LABELS[tc?.name];
  return label ? label(tc.status === 'success') : (tc?.name || 'Action');
};

const KNOWN_TOOLS = ['propose_todo', 'propose_github_issue', 'propose_feedback', 'propose_share', 'apply_todo_changes', 'apply_github_issue', 'apply_feedback', 'apply_share', 'update_ai_preferences', 'update_artifact', 'read_artifact', 'read_todo', 'semantic_search', 'read_full', 'open_passage', 'find_in_book', 'offer_try', 'add_instruction', 'already_yours', 'leave_note', 'not_for_me', 'set_lock'];

// A call that waited for the user's approval (Peter, 2026-11-12): what
// it would do, and that it waits or was declined. Approved, it reads as
// the action it ran.
const HELD_LABELS = {
  apply_todo_changes: () => 'Todo changes',
  apply_github_issue: () => 'Issue creation',
  apply_feedback: () => 'Feedback',
  apply_share: () => 'Share draft',
  update_artifact: (tc) => (tc.kind ? `Change to ${tc.kind}` : 'Artifact change'),
};
export const isHeld = (tc) => ['pending_approval', 'rejected'].includes(tc?.status);
const heldLabel = (tc) => `${(HELD_LABELS[tc.name] || (() => tc.name))(tc)} — ${
  tc.status === 'rejected' ? 'declined' : 'waiting for your approval'}`;

// The section a passage of the book stands in (Alchemical Mode, A.230),
// linked to where its author keeps it.
function PassageName({ tc }) {
  if (!tc.section_title) return null;
  return (
    <> — {tc.link
      ? <a href={tc.link} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--accent)', textDecoration: 'none' }}>{tc.section_title}</a>
      : tc.section_title}</>
  );
}

// The owner's line: the action with its details and links.
function OwnerToolLabel({ tc }) {
  if (isHeld(tc)) return <>{heldLabel(tc)}</>;
  return (
    <>
      {tc.name === 'propose_todo' && (
        <>Todo update proposed{tc.apply_status === 'completed' && ' (applied)'}{tc.apply_status === 'started' && ' (applying...)'}{tc.apply_status === 'failed' && ' (failed)'}</>
      )}
      {tc.name === 'propose_github_issue' && (
        <>Issue proposed{tc.apply_status === 'completed' && ' (created)'}{tc.apply_status === 'failed' && ' (failed)'}</>
      )}
      {tc.name === 'propose_feedback' && (
        <>Feedback proposed{tc.apply_status === 'completed' && ' (sent)'}{tc.apply_status === 'failed' && ' (failed)'}</>
      )}
      {tc.name === 'propose_share' && (
        <>Share proposed{tc.apply_status === 'completed' && ' (saved as draft)'}{tc.apply_status === 'failed' && ' (failed)'}</>
      )}
      {tc.name === 'apply_todo_changes' && (
        tc.status !== 'success' ? 'Todo apply failed'
          : tc.apply_status === 'completed' ? 'Todo changes applied'
          : tc.apply_status === 'failed' ? `Todo apply failed${tc.apply_error ? ': ' + tc.apply_error : ''}`
          : 'Todo apply in progress...'
      )}
      {tc.name === 'apply_github_issue' && (
        tc.status === 'success' ? 'Issue creation confirmed' : 'Issue creation failed'
      )}
      {tc.name === 'apply_feedback' && (
        tc.status === 'success' ? 'Feedback sent' : 'Feedback send failed'
      )}
      {tc.name === 'apply_share' && (
        tc.status === 'success'
          ? <>Share saved as a draft — <Link to="/share" style={{ color: 'var(--accent)', textDecoration: 'none' }}>Share page</Link></>
          : 'Share save failed'
      )}
      {tc.name === 'update_ai_preferences' && 'Preferences updated'}
      {tc.name === 'update_artifact' && (
        <>{tc.created ? 'Created' : 'Updated'} artifact{tc.kind ? <> <Link to={`/artifacts/${tc.kind}`} style={{ color: 'var(--accent)', textDecoration: 'none' }}><code style={{ fontSize: '0.95em' }}>{tc.kind}</code></Link></> : ''}{tc.status === 'success' && tc.version ? ` ${tc.created ? 'as' : 'to'} v${tc.version}` : ''}</>
      )}
      {tc.name === 'read_artifact' && tc.kind !== 'todo' && (
        <>Read artifact{tc.kind ? <> <Link to={`/artifacts/${tc.kind}`} style={{ color: 'var(--accent)', textDecoration: 'none' }}><code style={{ fontSize: '0.95em' }}>{tc.kind}</code></Link></> : ''}</>
      )}
      {/* The todo list is read with read_artifact since #218; read_todo is
          the tool before it, still in older replies. */}
      {(tc.name === 'read_todo' || (tc.name === 'read_artifact' && tc.kind === 'todo')) && (
        <>Read <Link to="/todo" style={{ color: 'var(--accent)', textDecoration: 'none' }}>todo list</Link></>
      )}
      {tc.name === 'semantic_search' && (
        <>Searched archive & references{tc.query ? <> — <span style={{ fontStyle: 'italic' }}>“{tc.query}”</span></> : ''}</>
      )}
      {tc.name === 'read_full' && (
        tc.status !== 'success' ? 'Read in full (failed)'
          : tc.kind === 'external' ? (
            tc.url
              ? <>Read in full — <a href={tc.url} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--accent)', textDecoration: 'none' }}>{tc.author_handle ? `@${tc.author_handle}'s post` : 'saved reference'}</a></>
              : <>Read a saved reference in full</>
          ) : (
            <>Read in full — <Link to={`/node/${tc.ref_id}`} style={{ color: 'var(--accent)', textDecoration: 'none' }}>entry #{tc.ref_id}</Link></>
          )
      )}
      {tc.name === 'open_passage' && (
        tc.status !== 'success' ? 'Opened no passage'
          : <>Opened a passage<PassageName tc={tc} /></>
      )}
      {tc.name === 'find_in_book' && 'Looked in the book'}
      {tc.name === 'offer_try' && (
        tc.status !== 'success' ? 'Nothing to try'
          : <>Something to try<PassageName tc={tc} /></>
      )}
      {tc.name === 'add_instruction' && (
        // Without a new line, the call only crossed out an earlier one.
        <>{tc.status !== 'success' ? 'Not added to '
          : tc.input?.instead_of && !tc.line ? 'Crossed out a line in ' : 'Added to '}
          <Link to={`/artifacts/${tc.kind || 'my-instructions'}`} style={{ color: 'var(--accent)', textDecoration: 'none' }}>My instructions</Link></>
      )}
      {tc.name === 'already_yours' && (
        tc.status !== 'success' ? 'This was not kept'
          : <>You had found this yourself<PassageName tc={tc} /></>
      )}
      {tc.name === 'not_for_me' && (
        // Their own words stand beside it: such a pair stays.
        tc.kept ? <>Stays on your page, beside your own words<PassageName tc={tc} /></>
          : tc.status !== 'success' ? 'Nothing taken off your page'
          : <>Not for you, taken off your page<PassageName tc={tc} /></>
      )}
      {tc.name === 'leave_note' && (
        tc.status === 'success' ? 'Left a note for next time' : 'Left no note'
      )}
      {tc.name === 'set_lock' && (
        tc.status !== 'success' || tc.same ? 'The lock stayed as it was'
          : tc.input?.open ? 'Opened a locked part' : 'Locked a part'
      )}
      {!KNOWN_TOOLS.includes(tc.name) && tc.name}
      {tc.error && <span style={{ color: 'var(--accent)', marginLeft: '8px' }}> — {tc.error}</span>}
    </>
  );
}

const toggleStyle = {
  background: 'none', border: 'none', cursor: 'pointer', padding: 0,
  marginLeft: '8px', fontFamily: 'var(--sans)', fontSize: '0.75rem',
  fontWeight: 300, color: 'var(--accent)',
};

const noteStyle = { color: 'var(--text-muted)', fontSize: '0.78rem', margin: 0 };

// "Show changes" on an artifact write, for the reply's owner (#604): the
// diff of the version the write saved against the one before it, built by
// the server from the ids the write stored (GET
// /artifacts/versions/<id>/changes) and fetched the first time it opens.
function ArtifactWriteChanges({ tc }) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (!next || rows) return;
    setError(null);
    try {
      const res = await api.get(`/artifacts/versions/${tc.artifact_id}/changes`, {
        params: tc.previous_artifact_id ? { from: tc.previous_artifact_id } : undefined,
      });
      setRows(collapseUnchanged(refineWordDiffs(res.data.lines || []), 2));
    } catch (e) {
      setError(e?.response?.status === 404
        ? 'This version is no longer available.'
        : "Couldn't load the changes. Try again.");
    }
  };

  return (
    <>
      <button type="button" onClick={toggle} aria-expanded={open} style={toggleStyle}>
        {open ? 'Hide changes' : 'Show changes'}
      </button>
      {open && (
        <div style={{
          marginTop: '6px', paddingTop: '6px', borderTop: '1px solid var(--border)',
          maxHeight: '320px', overflowY: 'auto',
        }}>
          {error ? <p style={noteStyle}>{error}</p>
            : rows ? <DiffRows rows={rows} />
            : <p style={noteStyle}>Loading...</p>}
        </div>
      )}
    </>
  );
}

// "▸ Actions taken (N)" under an AI reply and, expanded, one line per
// action. *detailed* is true for the reply's owner, whose payload carries
// every field; anyone else gets the shared line (sharedToolLabel). The
// owner can open what an artifact write changed (ArtifactWriteChanges).
export default function ToolActionsTaken({ toolCallsMeta, detailed, expanded, onToggle }) {
  const visibleTools = (Array.isArray(toolCallsMeta) ? toolCallsMeta : [])
    .filter(tc => tc && (!tc.name || !tc.name.startsWith('_')));
  if (visibleTools.length === 0) return null;
  return (
    <div style={{ marginTop: '12px', borderTop: '1px solid var(--border)', paddingTop: '8px' }}>
      <button
        onClick={onToggle}
        style={{
          background: 'none', border: 'none', cursor: 'pointer', padding: 0,
          fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
          color: 'var(--text-muted)',
        }}
      >
        {expanded ? '▾' : '▸'} Actions taken ({visibleTools.length})
      </button>
      {expanded && (
        <div style={{ marginTop: '8px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
          {visibleTools.map((tc, i) => (
            <div key={i} style={{
              fontFamily: 'var(--sans)', fontSize: '0.78rem', fontWeight: 300,
              color: 'var(--text-secondary)', padding: '6px 10px',
              background: 'var(--bg-surface)', borderRadius: '6px',
              border: '1px solid var(--border)',
            }}>
              {tc.status === 'success' ? '✓' : isHeld(tc) ? '…' : '✗'}{' '}
              {detailed ? <OwnerToolLabel tc={tc} /> : sharedToolLabel(tc)}
              {detailed && tc.name === 'update_artifact' && tc.status === 'success'
                && tc.artifact_id && <ArtifactWriteChanges tc={tc} />}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
