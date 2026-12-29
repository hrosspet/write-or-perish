import React, { useState, useEffect } from 'react';
import { useParams, useNavigate, useLocation, Navigate } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import MarkdownBody from '../components/MarkdownBody';
import InterruptedAnswer from '../components/InterruptedAnswer';
import { formatDate } from '../utils/date';
import { here, signInPath } from '../utils/destination';
import NotSharedNotice from '../components/NotSharedNotice';

/**
 * PublicThreadPage — the logged-out view of /node/:id (#228)
 *
 * A public node and its public discussion, readable without an account —
 * the funnel. Self-contained shell like PublicSharePage: fonts and CSS
 * vars load globally for logged-out visitors too.
 */

function authorLine(node) {
  if (node.node_type === 'llm') {
    return node.username
      ? `${node.llm_model} · via ${node.username}`
      : `Loore AI · ${node.llm_model}`;
  }
  return node.username;
}

/**
 * One node's card. The focused node (deep-link target) gets a faint accent
 * border so arriving readers land visibly.
 */
function ThreadNode({ node, focusId, isRoot, pieceAuthor }) {
  const focused = node.id === focusId;
  return (
    <>
      <div style={{
        background: 'var(--bg-card)',
        // Faint accent border marks the deep-link target so arriving
        // readers land visibly.
        border: focused
          ? '1px solid var(--accent)'
          : '1px solid var(--border)',
        borderRadius: '12px',
        padding: isRoot ? '32px 36px' : '20px 24px',
        marginBottom: '16px',
      }}>
        <div style={{
          fontFamily: 'var(--sans)',
          fontSize: isRoot ? '0.8rem' : '0.75rem',
          fontWeight: 300,
          color: 'var(--text-muted)',
          marginBottom: isRoot ? '14px' : '10px',
        }}>
          {node.username ? (
            <a
              href={`/@${node.username}`}
              style={{ color: 'inherit', textDecoration: 'none' }}
              onMouseEnter={(e) => { e.currentTarget.style.color = 'var(--accent)'; }}
              onMouseLeave={(e) => { e.currentTarget.style.color = 'inherit'; }}
            >
              {authorLine(node)}
            </a>
          ) : authorLine(node)}
        </div>
        <div style={{
          fontFamily: 'var(--sans)',
          fontSize: isRoot ? '1rem' : '0.95rem',
          fontWeight: 300,
          color: 'var(--text-secondary)',
          lineHeight: 1.75,
        }}>
          {/* A reply by someone other than the piece's author: search
              engines do not follow its links. */}
          {node.interrupted ? (
            <InterruptedAnswer
              parts={node.interrupted}
              render={(text) => (
                <MarkdownBody guestLinks={node.username !== pieceAuthor}>{text}</MarkdownBody>
              )}
            />
          ) : <MarkdownBody guestLinks={node.username !== pieceAuthor}>{node.content}</MarkdownBody>}
        </div>
        <div style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.7rem',
          fontWeight: 300,
          color: 'var(--text-muted)',
          opacity: 0.7,
          marginTop: '14px',
        }}>
          {formatDate(node.created_at, { relative: false })}
        </div>
      </div>
      {node.children && node.children.length > 0 && (
        <div style={{
          marginLeft: isRoot ? '0' : '20px',
          paddingLeft: '16px',
          borderLeft: '2px solid var(--border)',
        }}>
          {node.children.map((child) => (
            <ThreadNode key={child.id} node={child} focusId={focusId} isRoot={false} pieceAuthor={pieceAuthor} />
          ))}
        </div>
      )}
    </>
  );
}

export default function PublicThreadPage({ nodeIdOverride }) {
  // Permalink route (/u/:username/:slug) resolves the id itself and
  // passes it in; the plain /node/:id route reads params.
  const params = useParams();
  const id = nodeIdOverride || params.id;
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useUser();
  // 'loading' | 'ok' | 'notfound'
  const [status, setStatus] = useState('loading');
  const [data, setData] = useState(null);

  useEffect(() => {
    let cancelled = false;
    setStatus('loading');
    api.get(`/commons/node/${id}`)
      .then((res) => {
        if (cancelled) return;
        setData(res.data);
        setStatus('ok');
        // Server-rendered pages arrive with a per-article <title>; keep
        // it in sync on client-side navigation too.
        const firstLine = (res.data?.thread?.content || '')
          .trim().split('\n')[0].replace(/^[#>\s]+/, '').slice(0, 120);
        if (firstLine) document.title = `${firstLine} — Loore`;
      })
      .catch(() => {
        // 404 covers missing, private, deleted, and feature-off —
        // deliberately indistinguishable.
        if (!cancelled) setStatus('notfound');
      });
    return () => {
      cancelled = true;
      document.title = 'Loore';
    };
  }, [id]);

  const shell = (children) => (
    <div style={{
      minHeight: '100vh', background: 'var(--bg-deep)',
      color: 'var(--text-primary)', fontFamily: 'var(--sans)',
    }}>
      <div style={{ maxWidth: '720px', margin: '0 auto', padding: '72px 24px 120px' }}>
        {children}
      </div>
    </div>
  );

  if (status === 'loading') {
    return shell(null);
  }

  if (status === 'notfound') {
    // 404 covers missing, private, deleted, and feature-off — deliberately
    // indistinguishable. For a logged-out visitor the only path forward is
    // login (a private node's owner lands back here afterwards), so send
    // them there instead of a dead end. Logged-in users can still reach
    // this page via a failed permalink resolution — for them login would
    // redirect-loop, so they keep the plain not-found message.
    if (!user) {
      return <Navigate to={signInPath(here(location))} replace />;
    }
    // Signed in (a permalink that did not resolve): the same words as a
    // thread the account may not open (#704).
    return shell(<NotSharedNotice />);
  }

  return shell(
    <>
      <ThreadNode node={data.thread} focusId={data.focus_id} isRoot pieceAuthor={data.thread.username} />

      {data.truncated && (
        <p style={{
          textAlign: 'center', color: 'var(--text-muted)',
          fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 300,
          opacity: 0.8, marginTop: '8px',
        }}>
          thread truncated
        </p>
      )}

      {/* The funnel: warm, not pushy. */}
      <div style={{ textAlign: 'center', marginTop: '72px' }}>
        <p style={{
          fontFamily: 'var(--serif)', fontSize: '1.25rem', fontWeight: 300,
          color: 'var(--text-primary)', lineHeight: 1.6,
          margin: '0 0 24px 0',
        }}>
          Respond, or ask the AI about this thread — from your own Loore.
        </p>
        <button
          type="button"
          onClick={() => navigate(signInPath(here(location)))}
          style={{
            background: 'var(--accent)',
            color: 'var(--bg-deep)',
            border: 'none',
            borderRadius: '8px',
            padding: '12px 28px',
            fontFamily: 'var(--sans)',
            fontSize: '0.9rem',
            fontWeight: 400,
            letterSpacing: '0.02em',
            cursor: 'pointer',
            transition: 'opacity 0.15s ease',
          }}
          onMouseEnter={(e) => { e.currentTarget.style.opacity = '0.85'; }}
          onMouseLeave={(e) => { e.currentTarget.style.opacity = '1'; }}
        >
          Sign in to respond
        </button>
      </div>
    </>
  );
}
