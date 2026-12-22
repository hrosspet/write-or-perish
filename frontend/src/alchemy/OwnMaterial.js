import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useAsyncTaskPolling } from '../hooks/useAsyncTaskPolling';
import { useUser } from '../contexts/UserContext';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff } from '../utils/aiUsage';
import AlchemyDialog from './AlchemyDialog';
import { Folded } from './AlchemyPair';
import {
  bookName, deleteSource, estimateInWords, fetchSource, ownSources, prepareSource,
  refusalText, uploadSource,
} from './alchemy';

export const ACCEPTED_FILES = '.pdf,.md,.markdown,.txt';
const ACCEPTED = /\.(pdf|md|markdown|txt)$/i;
export const WRONG_FILE_TEXT = 'Choose a PDF, a Markdown file or a text file.';

// How often a source being prepared is asked about.
const POLL_MS = 5000;

const titleFromFile = (name) => (name || '')
  .replace(/\.[^.]+$/, '').replace(/[-_]+/g, ' ').trim();

/** The file, its title and its author; then Upload. */
function UploadForm({ onUploaded }) {
  const inputRef = useRef(null);
  const chooseRef = useRef(null);
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState('');
  const [author, setAuthor] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const titleId = useId();
  const authorId = useId();

  const pick = (e) => {
    const picked = e.target.files && e.target.files[0];
    // So the same file can be picked again after an error.
    e.target.value = '';
    if (!picked) return;
    if (!ACCEPTED.test(picked.name || '')) {
      setError(WRONG_FILE_TEXT);
      return;
    }
    setError('');
    setFile(picked);
    setTitle((was) => was || titleFromFile(picked.name));
  };

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    if (!file) {
      setError(WRONG_FILE_TEXT);
      if (chooseRef.current) chooseRef.current.focus();
      return;
    }
    setBusy(true);
    setError('');
    try {
      const { data } = await uploadSource({ file, title: title.trim(), author: author.trim() });
      setFile(null);
      setTitle('');
      setAuthor('');
      onUploaded(data.source || data);
    } catch (err) {
      setError(refusalText(err, 'The file did not arrive. Check your connection and upload it again.'));
    }
    setBusy(false);
  };

  return (
    <form className="alchemy-upload" onSubmit={submit}>
      <p className="alchemy-text">
        A book, a talk or notes you keep coming back to. Loore prepares it for you alone, and
        nobody else ever gets it. Choose a PDF, a Markdown file or a text file.
      </p>
      <div className="alchemy-buttons">
        <button
          ref={chooseRef} type="button" className="alchemy-button alchemy-button-plain"
          onClick={() => inputRef.current && inputRef.current.click()} disabled={busy}
        >
          {file ? 'Choose another file' : 'Choose a file'}
        </button>
        {file && <span className="alchemy-text alchemy-file">{file.name}</span>}
        <input
          ref={inputRef} type="file" accept={ACCEPTED_FILES} aria-label="Choose a file"
          onChange={pick} disabled={busy} style={{ display: 'none' }}
        />
      </div>
      {file && (
        <>
          <label className="alchemy-label" htmlFor={titleId}>Title</label>
          <input
            id={titleId} type="text" className="alchemy-field" value={title} maxLength={200}
            onChange={(e) => setTitle(e.target.value)} disabled={busy} required
          />
          <label className="alchemy-label" htmlFor={authorId}>Who wrote it</label>
          <input
            id={authorId} type="text" className="alchemy-field" value={author} maxLength={200}
            onChange={(e) => setAuthor(e.target.value)} disabled={busy}
          />
          <div className="alchemy-buttons">
            <button type="submit" className="alchemy-button" disabled={busy || !title.trim()}>
              {busy ? 'Uploading…' : 'Upload'}
            </button>
          </div>
        </>
      )}
      {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
    </form>
  );
}

/** One thing of their own: what it is waiting for, and what can be done. */
function OwnSource({ source, walk, walking, onChanged, onDeleted, onBegin, onOpenWalk }) {
  const { user } = useUser() || {};
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const { id, status, estimate } = source;
  const changed = useCallback((data) => {
    const next = data && (data.source || data);
    if (next && next.id === id) onChanged(next);
  }, [id, onChanged]);

  // The estimate comes with the upload; after a reload, it is asked for.
  // After a failure it is of what is left to prepare.
  useEffect(() => {
    if (!['uploaded', 'failed'].includes(status) || estimate) return undefined;
    let cancelled = false;
    fetchSource(id).then(({ data }) => { if (!cancelled) changed(data); }).catch(() => {});
    return () => { cancelled = true; };
  }, [id, status, estimate, changed]);

  const { data: polled } = useAsyncTaskPolling(`/alchemy/sources/${id}`, {
    enabled: status === 'preparing', interval: POLL_MS, maxDuration: 0,
  });
  useEffect(() => { if (polled) changed(polled); }, [polled, changed]);

  const prepare = async () => {
    setBusy(true);
    setError('');
    try {
      const { data } = await prepareSource(id);
      changed({ ...source, ...(data.source || data), id, status: 'preparing' });
    } catch (err) {
      setError(refusalText(err, 'Loore could not start preparing it. Try again.'));
      // It may have been prepared, or begun, in another tab meanwhile.
      if (err?.response?.status === 409) fetchSource(id).then(({ data }) => changed(data)).catch(() => {});
    }
    setBusy(false);
  };

  const aiOff = accountAiOff(user);
  return (
    <li className="alchemy-own-source">
      <p className="alchemy-own-source-title">{bookName(source)}</p>
      <div role="status">
        {status === 'uploaded' && (
          <p className="alchemy-text">
            {estimate ? estimateInWords(estimate) : 'Loore has the file. It is not prepared yet.'}
          </p>
        )}
        {status === 'preparing' && (
          <p className="alchemy-text">
            {source.status_text || 'Loore is reading it.'}{' '}
            You can leave this page. It goes on without you.
          </p>
        )}
        {status === 'ready' && (
          <p className="alchemy-text">
            {walk ? 'You are walking through it.' : 'It is ready.'}
          </p>
        )}
        {status === 'failed' && (
          <>
            <p className="alchemy-text alchemy-problem">
              {source.status_text || 'Loore could not prepare it.'}
            </p>
            {estimate && <p className="alchemy-text">{estimateInWords(estimate)}</p>}
          </>
        )}
      </div>
      {aiOff && status !== 'preparing' && !walk && (
        <p className="alchemy-text">{ACCOUNT_AI_OFF_TEXT}</p>
      )}
      <div className="alchemy-buttons">
        {status === 'uploaded' && (
          <button type="button" className="alchemy-button" onClick={prepare} disabled={busy || aiOff}>
            {busy ? 'One moment…' : 'Prepare it'}
          </button>
        )}
        {status === 'failed' && (
          <button type="button" className="alchemy-button" onClick={prepare} disabled={busy || aiOff}>
            {busy ? 'One moment…' : 'Prepare it again'}
          </button>
        )}
        {walk && !walking && (
          <button type="button" className="alchemy-button" onClick={() => onOpenWalk(walk.id)}>
            Open this walk
          </button>
        )}
        {status === 'ready' && !walk && (
          <button type="button" className="alchemy-button" onClick={() => onBegin(source)}>
            Walk through it
          </button>
        )}
        <button type="button" className="alchemy-quiet" onClick={() => setDeleting(true)}>
          Delete
        </button>
      </div>
      {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
      {deleting && (
        <AlchemyDialog
          title={`Delete “${source.title}”?`}
          action="Delete it"
          keep="Keep it"
          failed="It was not deleted. Try again."
          onConfirm={() => deleteSource(id).then(() => { setDeleting(false); onDeleted(id); })}
          onClose={() => setDeleting(false)}
        >
          <p>
            This deletes the file, what Loore prepared from it, and your walk with it. My
            instructions and the threads of your sessions stay.
          </p>
        </AlchemyDialog>
      )}
    </li>
  );
}

/**
 * "Walk through something of your own", quiet at the bottom of the page.
 * Beside a walk that goes on (`walking`) it is "something else": the other
 * ready books come first (`books`), then what is their own.
 */
export default function OwnMaterial({
  sources, books, walking, walks, currentId, onChanged, onDeleted, onBegin, onOpenWalk, startsOpen,
}) {
  const own = ownSources(sources);
  return (
    <Folded
      title={walking ? 'Walk through something else' : 'Walk through something of your own'}
      startsOpen={startsOpen || own.length > 0}
    >
      {walking && books.length > 0 && (
        <ul className="alchemy-list">
          {books.map((source) => (
            <li key={source.id} className="alchemy-own-source">
              <p className="alchemy-own-source-title">{bookName(source)}</p>
              <div className="alchemy-buttons">
                <button type="button" className="alchemy-button" onClick={() => onBegin(source)}>
                  Walk through it
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {walking && books.length > 0 && <h3 className="alchemy-own-heading">Something of your own</h3>}
      {own.length > 0 && (
        <ul className="alchemy-list">
          {own.map((source) => (
            <OwnSource
              key={source.id}
              source={source}
              walk={walks.find((w) => w.source_id === source.id) || null}
              walking={walks.some((w) => w.source_id === source.id && w.id === currentId)}
              onOpenWalk={onOpenWalk}
              onChanged={onChanged}
              onDeleted={onDeleted}
              onBegin={onBegin}
            />
          ))}
        </ul>
      )}
      <UploadForm onUploaded={onChanged} />
    </Folded>
  );
}
