import React, { useState } from 'react';
import api from '../api';
import { useToast } from '../contexts/ToastContext';
import { formatDateTime, parseTimestamp } from '../utils/date';

/**
 * A Community Archive read reply on the thread page.
 *
 * ReadWindowLine sits above the verdict and answers the reader's first
 * question when the picks look stale: which day was this, exactly. The
 * bounds come from the render the reply was made from, in the reader's
 * local time, with the count of tweets they had already read and so
 * never reached the model.
 *
 * ReadReplyTail sits under the picks and carries the list's read
 * state, so the reader can clear it in one go.
 *
 * ReadCancelledLine sits under a cancelled read's text ("This read was
 * cancelled.") and says why, for the reply's owner: the server sends
 * the reason (llm_task_error) to them only. The actions that follow
 * a read — Read further, or a reply about the picks — live in the
 * action row under the node (NodeDetail), not in the card: that row is
 * under every node of the thread, so the actions stay at hand however
 * long the conversation under the picks gets.
 */

const count = (n) => Number(n || 0).toLocaleString('en-US');

// "3 November", the reader's local date of the newest tweet.
const dayMonth = (iso) => parseTimestamp(iso)
  .toLocaleDateString('en-GB', { day: 'numeric', month: 'long' });

/**
 * The sentence a stale read adds (#688): the archive had nothing newer
 * than the window's end when the read was made (read_window.export_stale,
 * set by the server when the newest tweet was more than 36 hours old).
 * The newest tweet is `newest_at`: a read of part of the day (#717) has
 * its own, older, `window_end`.
 */
export const staleExportNote = (w) => {
  const newest = w && (w.newest_at || w.window_end);
  return (w && w.export_stale && newest
    ? `The newest tweets available are from ${dayMonth(newest)}; the archive's daily export has not updated since.`
    : null);
};

export const ReadWindowLine = ({ window: w }) => {
  if (!w || !w.window_end) return null;
  const from = formatDateTime(w.window_start);
  const to = formatDateTime(w.window_end);
  const stale = staleExportNote(w);
  return (
    <p className="read-window">
      {`Tweets from ${from} to ${to} (your time): ${count(w.tweets)} by ${count(w.accounts)} accounts.`}
      {w.excluded > 0 && ` ${count(w.excluded)} you had already read were left out.`}
      {stale && ` ${stale}`}
    </p>
  );
};

// A news glean's reply (NEWS_GLEAN_V1, experimental): what it read. The
// server sends `news_window` to the reply's owner only.
export const NewsWindowLine = ({ window: w }) => {
  if (!w || !w.articles) return null;
  const parts = [`${count(w.articles)} articles of the last day.`];
  if (w.steps === 2) {
    const how = w.step1 === 'score' ? 'scored' : 'shortlisted';
    parts.push(`${count(w.shortlisted)} kept after they were ${how};`);
    parts.push(`${count(w.with_text)} read in full, ${count(w.description_only)} from their description only.`);
    if (w.cut > 0) parts.push(`${count(w.cut)} left out for length (still to read next time).`);
    if (w.failed_batches > 0) parts.push(`${count(w.failed_batches)} scoring batches failed.`);
  }
  return <p className="read-window">{parts.join(' ')}</p>;
};

// The link in a window line: the site the items came from, in the line's
// own colour.
const sourceLinkStyle = { color: 'inherit', textDecoration: 'underline' };

// A World risks glean's reply (NEWS_GLEAN_V1, experimental): what it read
// of the Sentinel monitor's digest, with the attribution and a link to
// Sentinel's site. The server sends `world_risks_window` to the reply's
// owner only.
export const WorldRisksWindowLine = ({ window: w }) => {
  if (!w || !w.articles) return null;
  const digest = w.digest_date ? ` of the digest of ${w.digest_date}` : '';
  const parts = [`${count(w.articles)} items${digest}.`];
  if (w.shortlisted != null) {
    parts.push(`${count(w.shortlisted)} kept after they were scored;`);
    parts.push(`${count(w.sent)} read with Sentinel's summary.`);
  }
  if (w.failed_batches > 0) parts.push(`${count(w.failed_batches)} scoring batches failed.`);
  return (
    <p className="read-window">
      {`${parts.join(' ')} `}
      {w.site ? (
        <a href={w.site} target="_blank" rel="noopener noreferrer" style={sourceLinkStyle}>
          {`via ${w.via || 'Sentinel'}`}
        </a>
      ) : `via ${w.via || 'Sentinel'}`}
    </p>
  );
};

export const ReadCancelledLine = ({ reason }) => {
  if (!reason || !reason.trim()) return null;
  return <p className="read-note">{reason}</p>;
};

export const ReadReplyTail = ({ nodeId, unread, total, loaded = true, onMarkedAll }) => {
  const { addToast } = useToast();
  const [marking, setMarking] = useState(false);

  const markAll = () => {
    setMarking(true);
    api.post(`/nodes/${nodeId}/feed-picks/read`)
      .then((res) => { if (onMarkedAll) onMarkedAll(res.data.read_at || {}); })
      .catch(() => addToast('Could not mark the list as read.', 4000))
      .finally(() => setMarking(false));
  };

  let state = null;
  if (loaded && total > 0) {
    state = unread > 0 ? (
      <>
        <span>{unread === total ? `${total} unread` : `${unread} of ${total} unread`}</span>
        <button
          type="button"
          className="ext-quote-read-toggle"
          data-read="false"
          onClick={markAll}
          disabled={marking}
        >
          Mark all as read
        </button>
      </>
    ) : <span>All read.</span>;
  }
  return (
    <div className="read-tail">
      <div className="read-tail-row">
        <span className="read-tail-state">{state}</span>
      </div>
    </div>
  );
};
