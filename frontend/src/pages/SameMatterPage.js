import React, { useCallback, useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import api from '../api';
import ApplyToRepliesDialog from '../components/ApplyToRepliesDialog';
import DeleteConfirmDialog from '../components/DeleteConfirmDialog';
import { useToast } from '../contexts/ToastContext';
import { formatDateTime } from '../utils/date';
import { DELETE_FAILED } from '../utils/deleteWords';

// Loore's own pages, by what the server calls them.
const PAGES = {
  memory: ['Memory', '/artifacts/memory'],
  intentions: ['Intentions', '/artifacts/intentions'],
  profile: ['Profile', '/profile'],
  todo: ['Todo', '/todo'],
};

const DELETED = 'Deleted.';
const KEPT = 'Loore no longer reads it.';

const othersReply = (item) => !!item
  && (item.others_reply || item.privacy_level !== 'private');

function Row({ item, done, busy, onDelete, onKeep }) {
  return (
    <li>
      <p className="same-matter-when">
        <span>{formatDateTime(item.created_at)}</span>
        {item.by_loore && <span>Loore's reply</span>}
        {item.privacy_level === 'public' && <span>Public</span>}
      </p>
      {done === DELETED ? <p className="same-matter-done" role="status">{done}</p> : (
        <>
          <p className="same-matter-words">
            {item.cut_before && '… '}{item.passage}{item.cut_after && ' …'}
          </p>
          <div className="same-matter-acts">
            <button type="button" disabled={busy} onClick={onDelete}>Delete</button>
            {done ? <span className="same-matter-done" role="status">{done}</span> : (
              <button type="button" disabled={busy} onClick={onKeep}>Keep from Loore</button>
            )}
            <Link to={`/node/${item.id}`}>Open</Link>
          </div>
        </>
      )}
    </li>
  );
}

function PagesLine({ pages }) {
  const named = pages.filter((page) => PAGES[page]);
  if (!named.length) return null;
  return (
    <p>
      Loore does not compare its own pages. Your{' '}
      {named.map((page, i) => (
        <React.Fragment key={page}>
          {i > 0 && (i === named.length - 1 ? ' and ' : ', ')}
          <Link to={PAGES[page][1]} className="same-matter-link">{PAGES[page][0]}</Link>
        </React.Fragment>
      ))}{' '}
      can hold it too.
    </p>
  );
}

/**
 * The entries that seem to be about the same as one that was just deleted or
 * set to AI usage None (A.243), from the line SameMatterNote. The person's own
 * words, when they wrote them, and what can be done with each.
 *
 * Which entries: the ids in this visit's history state, nowhere else. The
 * server looks at each again when the page opens, so coming back from an entry
 * shows what is left.
 */
export default function SameMatterPage() {
  const { takenBack, ids } = useLocation().state || {};
  const { addToast } = useToast();
  const [items, setItems] = useState(null);
  const [pages, setPages] = useState([]);
  const [failed, setFailed] = useState(false);
  const [done, setDone] = useState({});       // id -> what was done with it
  const [busy, setBusy] = useState(null);
  const [asking, setAsking] = useState(null); // { what, item, withDescendants }

  const look = useCallback((which) => api.post(
    `/same-matter/${takenBack}/look`, { ids: which }), [takenBack]);

  const load = useCallback(() => {
    setFailed(false);
    look(ids).then(({ data }) => {
      setItems(data.items);
      setPages(data.pages);
    }).catch(() => setFailed(true));
  }, [look, ids]);

  useEffect(() => { if (ids) load(); }, [ids, load]);

  const close = useCallback(() => setAsking(null), []);

  // What was done to one entry can take others of the list along (the replies
  // below it): the server says which are left.
  const finish = async (item, words) => {
    setDone((now) => ({ ...now, [item.id]: words }));
    const open = items.filter((i) => i.id !== item.id && done[i.id] !== DELETED)
      .map((i) => i.id);
    if (!open.length || !item.has_replies) return;
    try {
      const { data } = await look(open);
      const left = new Set(data.items.map((i) => i.id));
      setDone((now) => open.reduce((all, id) => (
        left.has(id) || all[id] ? all : { ...all, [id]: words }), { ...now }));
    } catch (err) {
      console.error(err);   // each is looked at again when it is used
    }
  };

  const act = async (item, request, words, sorry, onRefused) => {
    close();
    setBusy(item.id);
    try {
      await request();
      await finish(item, words);
    } catch (err) {
      console.error(err);
      if (!onRefused || !onRefused(err)) addToast(sorry, 8000);
    } finally {
      setBusy(null);
    }
  };

  // A session's instructions that nobody changed go with its last entry, as
  // from the entry's own page; changed ones are asked about.
  const remove = (item, withDescendants, instructions = 'unchanged') => act(
    item,
    () => api.delete(`/nodes/${item.id}`, {
      params: {
        delete_descendants: withDescendants, delete_orphaned_prompt: instructions,
      },
    }),
    DELETED, DELETE_FAILED,
    (err) => {
      if (err.response?.data?.code !== 'instructions_changed') return false;
      setAsking({ what: 'instructions', item, withDescendants });
      return true;
    });

  const keep = (item, withReplies) => act(
    item,
    async () => {
      // The text goes back as it is: only the setting is saved.
      const { data: { content } } = await api.get(`/nodes/${item.id}`);
      await api.put(`/nodes/${item.id}`, {
        content,
        base_content: content,
        ai_usage: 'none',
        ...(withReplies && { apply_to_descendants: true }),
      });
    },
    KEPT, 'This could not be saved. Please try again.');

  if (!ids || (items && !items.length)) {
    return (
      <div className="same-matter">
        <h1>Nothing to look at</h1>
        <p>
          {ids ? 'These entries are deleted, or Loore no longer reads them.'
            : 'This page shows entries right after you deleted a similar one.'}
        </p>
        {ids && <PagesLine pages={pages} />}
        <p><Link to="/log" className="same-matter-link">Go to your Log</Link></p>
      </div>
    );
  }

  const asked = asking?.item;
  return (
    <div className="same-matter">
      <h1>{ids.length === 1 ? 'This seems' : 'These seem'} to be about the same</h1>
      <p>
        Loore compared your entries without sending anything to an AI. It can
        be wrong, and it can miss some.
      </p>
      {failed && (
        <p role="alert">
          They could not be loaded.{' '}
          <button type="button" className="same-matter-link" onClick={load}>Try again</button>
        </p>
      )}
      {!items && !failed && <p>Loading...</p>}
      {items && (
        <>
          <ul>
            {items.map((item) => (
              <Row
                key={item.id}
                item={item}
                done={done[item.id]}
                busy={busy === item.id}
                onDelete={() => setAsking({ what: 'delete', item })}
                onKeep={() => (item.has_replies
                  ? setAsking({ what: 'keep', item }) : keep(item, false))}
              />
            ))}
          </ul>
          <p>With "Keep from Loore" the text stays, and Loore no longer reads it.</p>
          <PagesLine pages={pages} />
        </>
      )}
      <DeleteConfirmDialog
        open={asking?.what === 'delete'}
        hasChildren={!!asked?.has_replies}
        isReply={!!asked?.by_loore}
        othersReply={othersReply(asked)}
        onClose={close}
        onConfirm={({ withDescendants }) => remove(asked, withDescendants)}
      />
      <DeleteConfirmDialog
        open={asking?.what === 'instructions'}
        mode="prompt"
        promptName="your instructions"
        listedIn={asked?.privacy_level === 'public' ? 'your public page' : 'your Log'}
        onClose={close}
        onConfirm={({ includePrompt }) => remove(
          asked, asking.withDescendants, includePrompt)}
      />
      <ApplyToRepliesDialog
        open={asking?.what === 'keep'}
        aiUsageChanged
        isReply={!!asked?.by_loore}
        othersReply={othersReply(asked)}
        onClose={close}
        onChoice={(withReplies) => keep(asked, withReplies)}
      />
    </div>
  );
}
