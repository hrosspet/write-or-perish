import React, { useState, useEffect, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import api from "../api";
import Bubble, { splitPreview } from "./Bubble";
import DeleteConfirmDialog from "./DeleteConfirmDialog";
import { DELETE_FAILED } from "../utils/deleteWords";
import RenameThreadDialog from "./RenameThreadDialog";
import { useToast } from "../contexts/ToastContext";
import NodeOpeningSpinner from "./NodeOpeningSpinner";
import useNodePrefetch from "../hooks/useNodePrefetch";
import useSameMatter from "../hooks/useSameMatter";
import RecordsHeader from "./RecordsHeader";

// `onNewEntryClick` opens Write new entry (App's modal) from the header's
// plus, for everyone (Peter, 2026-12-11; until then a craft-mode item in
// the ⋮ menu). Without craft mode the form leaves out privacy, AI usage,
// Agentic Reply and Auto-generate and sends what they would show (App.js).
function Log({ onSearchClick, onNewEntryClick }) {
  const [logNodes, setLogNodes] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  // A failed later page must not replace the cards already on screen
  // (the component-wide `error` does); it gets its own line + retry.
  const [loadMoreError, setLoadMoreError] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [renameTarget, setRenameTarget] = useState(null);
  const [renaming, setRenaming] = useState(false);
  const { addToast } = useToast();
  const offerSameMatter = useSameMatter();
  const navigate = useNavigate();
  // A thread's page opens once its node is in, with a spinner here
  // meanwhile, instead of a "Loading node..." page.
  const { pending: openingNode, openNode } = useNodePrefetch();

  // The next page continues from the server's cursor (the last row of
  // the previous page), not from a page number or the count of cards on
  // screen: a thread deleted or written since, here or in another tab,
  // then neither skips nor repeats a card. Ids already held are dropped
  // anyway, so a card can't render twice.
  const [nextCursor, setNextCursor] = useState(null);
  const fetchMore = useCallback((isFirst) => {
    if (isFirst) setLoading(true);
    else setLoadingMore(true);
    setLoadMoreError(false);

    const cursor = !isFirst && nextCursor ? `&cursor=${encodeURIComponent(nextCursor)}` : "";
    api.get(`/log?per_page=20${cursor}`)
      .then(response => {
        const { nodes, has_more, next_cursor } = response.data;
        setLogNodes(prev => {
          const held = new Set(isFirst ? [] : prev.map(card => card.id));
          const fresh = nodes.filter(card => {
            if (held.has(card.id)) return false;
            held.add(card.id);
            return true;
          });
          return isFirst ? fresh : [...prev, ...fresh];
        });
        setHasMore(has_more);
        setNextCursor(next_cursor || null);
      })
      .catch(err => {
        console.error(err);
        if (isFirst) setError("Error loading log.");
        else setLoadMoreError(true);
      })
      .finally(() => {
        setLoading(false);
        setLoadingMore(false);
      });
  }, [nextCursor]);

  useEffect(() => {
    fetchMore(true);
    // Only on mount: later pages go through the scroll handler / links.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auto-load on scroll near bottom. Paused after a failed page so a
  // dead backend doesn't get a request per scroll tick; the retry link
  // below the cards resumes it.
  useEffect(() => {
    if (!hasMore || loading || loadingMore || loadMoreError) return;

    const handleScroll = () => {
      const scrollBottom = window.innerHeight + window.scrollY;
      const docHeight = document.documentElement.scrollHeight;
      if (docHeight - scrollBottom < 300) {
        fetchMore(false);
      }
    };

    window.addEventListener("scroll", handleScroll, { passive: true });
    // Check immediately in case content doesn't fill the viewport
    handleScroll();

    return () => window.removeEventListener("scroll", handleScroll);
  }, [hasMore, loading, loadingMore, loadMoreError, fetchMore]);

  const handleBubbleClick = (nodeId, e) => {
    const card = logNodes.find(n => n.id === nodeId);
    const targetId = (card && card.newest_node_id) || nodeId;
    if (e && (e.metaKey || e.ctrlKey)) {
      window.open(`/node/${targetId}`, '_blank');
    } else {
      openNode(targetId, () => navigate(`/node/${targetId}`));
    }
  };

  const handleDeleteThread = (cardNode) => {
    setDeleteTarget(cardNode);
  };

  const handleCloseRename = useCallback(() => setRenameTarget(null), []);

  // A thread can hold several cards: its root and any pinned replies.
  // Rename and delete act on the thread, so every card of it follows.
  const threadOf = (card) => card.thread_root_id || card.id;
  // A reply pinned in somebody else's thread: the card stands for the reply,
  // and only it and what is below it can be deleted here.
  const pinnedElsewhere = (card) => card.can_rename === false;

  // Empty name = clear it; the card then falls back to the entry's own
  // title. The name lives on the thread root (see thread_root_id note
  // in handleConfirmDeleteThread).
  const handleSaveThreadName = (name) => {
    if (!renameTarget) return;
    const targetId = threadOf(renameTarget);
    setRenaming(true);
    api.put(`/nodes/${targetId}/thread-name`, { thread_name: name })
      .then(response => {
        const saved = (response.data && response.data.thread_name) || null;
        setLogNodes(prev => prev.map(card => (
          threadOf(card) === targetId ? { ...card, thread_name: saved } : card
        )));
        setRenameTarget(null);
      })
      .catch(err => {
        console.error(err);
        const msg = (err.response && err.response.data && err.response.data.error)
          || "Error renaming thread.";
        addToast(msg, 4000);
      })
      .finally(() => setRenaming(false));
  };

  const handleConfirmDeleteThread = ({ withDescendants }) => {
    if (!deleteTarget) return;
    // The backend's `thread_root_id` is the actual thread root (matters
    // when the displayed card is the first child of a system-prompt
    // root, or a pinned reply). For a reply pinned in someone else's
    // thread it is the reply itself.
    const targetId = threadOf(deleteTarget);
    api.delete(`/nodes/${targetId}`, {
      params: { delete_descendants: withDescendants },
    })
      .then(response => {
        const data = response.data || {};
        const note = pinnedElsewhere(deleteTarget) ? "Deleted." : "Thread deleted.";
        offerSameMatter(data, targetId, note, addToast(note, 3000));
        // Every card of the thread goes, and so does every card of a
        // pinned node the cascade took (a reply of ours pinned deeper in
        // someone else's thread is its own card, keyed by itself).
        const gone = new Set(data.deleted_pinned_ids || []);
        setLogNodes(prev => prev.filter(card => (
          threadOf(card) !== targetId && !gone.has(card.id) && !gone.has(threadOf(card))
        )));
      })
      .catch(err => {
        console.error(err);
        const msg = (err.response && err.response.data && err.response.data.error)
          || DELETE_FAILED;
        addToast(msg, 4000);
      })
      .finally(() => {
        setDeleteTarget(null);
      });
  };

  // The header stays while the cards load or fail, so moving between
  // the Log and References keeps the names in their places.
  const header = (
    <RecordsHeader current="log" onSearchClick={onSearchClick} onAdd={onNewEntryClick} />
  );
  const pageStyle = { padding: "3rem 2rem 4rem", maxWidth: "720px", margin: "0 auto" };

  if (loading) {
    return (
      <div style={pageStyle}>
        {header}
        <div style={{ color: "var(--text-muted)" }}>Loading log...</div>
      </div>
    );
  }
  if (error) {
    return (
      <div style={pageStyle}>
        {header}
        <div style={{ color: "var(--accent)" }}>{error}</div>
      </div>
    );
  }

  return (
    <div style={pageStyle}>
      {openingNode && <NodeOpeningSpinner />}
      {header}
      {logNodes.length === 0 && !loading ? (
        <p style={{
          color: "var(--text-muted)",
          fontFamily: "var(--sans)",
          fontSize: "0.95rem",
          lineHeight: 1.6,
        }}>
          Your private entries will appear here as you share thoughts with Loore.
        </p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem"}}>
          {logNodes.map(node => (
            <Bubble
              key={node.id}
              node={node}
              onClick={handleBubbleClick}
              actions={[
                // Only a thread root the user owns can be named; a reply
                // pinned in someone else's thread has no rename.
                ...(pinnedElsewhere(node) ? [] : [{
                  label: 'Rename thread',
                  action: () => setRenameTarget(node),
                  color: 'var(--text-primary)',
                }]),
                {
                  label: pinnedElsewhere(node) ? 'Delete reply' : 'Delete thread',
                  action: () => handleDeleteThread(node),
                  color: 'var(--accent)',
                },
              ]}
            />
          ))}
        </div>
      )}
      {loadingMore && <div style={{ padding: "20px", textAlign: "center", color: "var(--text-muted)" }}>Loading more...</div>}
      {loadMoreError && !loadingMore && (
        <div style={{ padding: "20px", textAlign: "center", color: "var(--text-muted)" }}>
          Couldn't load more entries.{" "}
          <span
            role="button"
            tabIndex={0}
            onClick={() => fetchMore(false)}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") fetchMore(false); }}
            style={{ color: "var(--accent)", cursor: "pointer" }}
          >
            Retry
          </span>
        </div>
      )}
      {hasMore && !loadingMore && !loadMoreError && (
        <div
          style={{ padding: "20px", textAlign: "center", cursor: "pointer", color: "var(--text-muted)" }}
          onClick={() => fetchMore(false)}
        >
          Load more...
        </div>
      )}
      <RenameThreadDialog
        open={renameTarget !== null}
        currentName={renameTarget ? renameTarget.thread_name : ""}
        fallbackTitle={renameTarget ? splitPreview(renameTarget.preview).title : ""}
        saving={renaming}
        onClose={handleCloseRename}
        onSave={handleSaveThreadName}
      />
      <DeleteConfirmDialog
        open={deleteTarget !== null}
        mode={deleteTarget && pinnedElsewhere(deleteTarget) ? "pinned" : "thread"}
        // Others can read a card of this thread. Without a level the card
        // shows somebody else's reply. A public reply further down that has
        // no card of its own is not known here, and then nothing is said.
        othersReply={!!deleteTarget && logNodes.some((card) => (
          threadOf(card) === threadOf(deleteTarget) && card.privacy_level !== 'private'))}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleConfirmDeleteThread}
      />
    </div>
  );
}

export default Log;
