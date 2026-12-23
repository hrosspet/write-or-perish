import React from 'react';
import { Link } from 'react-router-dom';
import { FaRegCommentDots } from 'react-icons/fa';
import { useUser } from '../contexts/UserContext';
import { formatDateTime } from '../utils/date';
import CircleReaders from './CircleReaders';

const NodeFooter = ({ username, createdAt, childrenCount, humanOwnerUsername, llmModel, llmLabel = null, byLoore = false, origin, onReplyClick, publicPage = false, audience = null, children }) => {
  const { user } = useUser();

  // LLM nodes: private threads show just the model — whose thread it is
  // needs no announcing in your own diary. PUBLIC nodes attribute the
  // human who generated it ("model · via human"), matching the Commons
  // and the funnel. A message Loore prepared (a first reflection's first
  // message, `by_loore`) was written by no model: it is Loore's. An AI
  // reply in a shared thread (Circles) comes with a label built by the
  // server, the model's name and who asked for it ("Claude Fable 5.2 via
  // @hrosspet"): it is shown in place of the model id, and links to that
  // person like any AI reply.
  const shownModel = byLoore ? 'Loore' : llmModel;
  const displayUsername = (!byLoore && llmLabel) || (shownModel
    ? (publicPage && humanOwnerUsername
        ? `${shownModel} · via ${humanOwnerUsername}` : shownModel)
    : username);

  // Link goes to human owner's dashboard for LLM nodes. On PUBLIC posts
  // (#228) the handle links to the author's public page instead — the
  // profile isn't public, and a visitor-facing surface shouldn't point at
  // a login wall.
  const linkUsername = humanOwnerUsername || username;
  const linkUrl = publicPage
    ? `/@${linkUsername}`
    : (user && user.username === linkUsername ? '/dashboard' : `/dashboard/${linkUsername}`);
  const formattedDateTime = formatDateTime(createdAt);

  const replyIcon = (
    <>
      <FaRegCommentDots />
      {childrenCount > 0 && <span>{childrenCount}</span>}
    </>
  );

  return (
    <div style={footerStyle}>
      {/* A placeholder whose author deleted the account (#269) carries no
          name: nothing to show or link to. */}
      {byLoore && (!humanOwnerUsername || humanOwnerUsername === username) ? (
        // The entry Loore opened a thread of two with belongs to no
        // person: a name, and nobody's page to go to.
        <span style={{ color: "var(--text-muted)" }}>{displayUsername}</span>
      ) : displayUsername ? (
        <Link to={linkUrl} style={{ color: "var(--text-muted)", textDecoration: "none", transition: "color 0.3s ease" }}>
          {displayUsername}
        </Link>
      ) : null}
      {origin && (
        // Imported nodes carry their platform; Loore-native ones (the
        // default) stay unmarked.
        <>
          <span style={{ color: "var(--border)" }}>&middot;</span>
          <span title={`Imported from ${origin}`}>via {origin}</span>
        </>
      )}
      {(displayUsername || origin) && <span style={{ color: "var(--border)" }}>&middot;</span>}
      <span>{formattedDateTime}</span>
      {/* A shared entry (Circles): who can read it and its replies. */}
      {audience && (
        <CircleReaders audience={audience} myUsername={user?.username} />
      )}
      <span style={{ color: "var(--border)" }}>&middot;</span>
      {onReplyClick ? (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onReplyClick(); }}
          title="Reply"
          style={{
            background: 'none', border: 'none', padding: 0, cursor: 'pointer',
            color: 'inherit', font: 'inherit',
            display: 'flex', alignItems: 'center', gap: '4px',
          }}
        >
          {replyIcon}
        </button>
      ) : (
        replyIcon
      )}
      {children && (
        <>
          <span style={{ color: "var(--border)" }}>&middot;</span>
          <span style={{ display: "flex", alignItems: "center", gap: "4px" }}>
            {children}
          </span>
        </>
      )}
    </div>
  );
};

export const footerStyle = {
  fontSize: "0.75rem",
  fontFamily: "var(--sans)",
  fontWeight: 300,
  color: "var(--text-muted)",
  marginTop: "12px",
  display: "flex",
  alignItems: "center",
  gap: "6px"
};

export default NodeFooter;
