import React, { useId, useState } from 'react';
import { Link } from 'react-router-dom';
import { formatLongDate } from '../utils/date';
import AlchemyDialog from './AlchemyDialog';
import AlchemyLocks from './AlchemyLocks';
import AlchemyPair, { Folded, SetAside } from './AlchemyPair';
import { BookTitle } from './AlchemyStart';
import EarlierMeetings from './EarlierMeetings';
import KeptText from './KeptText';
import { deletePath, refusalText, setPathState } from './alchemy';

/** Asked before a walk is deleted, open or stopped. */
export function DeleteWalkDialog({ pathId, onDeleted, onClose }) {
  return (
    <AlchemyDialog
      title="Delete this walk?"
      action="Delete this walk"
      keep="Keep it"
      failed="The walk was not deleted. Try again."
      onConfirm={() => deletePath(pathId).then(() => { onClose(); onDeleted(); })}
      onClose={onClose}
    >
      <p>
        This deletes everything on its page: the passages you met and the words beside them,
        what you tried, the note for next time and what you told Loore about yourself. My
        instructions and the threads of your sessions stay; each has its own Delete.
      </p>
    </AlchemyDialog>
  );
}

// "Take it up again", for a walk named by *id*.
function useTakeUp(id, onTakenUp) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const takeUp = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await setPathState(id, 'active');
      await onTakenUp(id);
    } catch (err) {
      setError(refusalText(err, 'The walk did not start again. Try again.'));
    }
    setBusy(false);
  };
  return { busy, error, takeUp };
}

function StoppedWalk({ walk, onOpen, onDeleted }) {
  const { busy, error, takeUp } = useTakeUp(walk.id, onOpen);
  const [deleting, setDeleting] = useState(false);
  const nameId = useId();
  return (
    <li className="alchemy-own-source">
      <div id={nameId}>
        <p className="alchemy-own-source-title">{walk.source.title}</p>
        {walk.started_at && (
          <p className="alchemy-text">You began it on {formatLongDate(walk.started_at)}.</p>
        )}
      </div>
      <div className="alchemy-buttons">
        <button type="button" className="alchemy-quiet" aria-describedby={nameId} onClick={() => onOpen(walk.id)}>
          Look at it
        </button>
        {walk.canTakeUp && (
          <button type="button" className="alchemy-quiet" aria-describedby={nameId} onClick={takeUp} disabled={busy}>
            {busy ? 'One moment…' : 'Take it up again'}
          </button>
        )}
        <button type="button" className="alchemy-quiet" aria-describedby={nameId} onClick={() => setDeleting(true)}>
          Delete this walk
        </button>
      </div>
      {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
      {deleting && (
        <DeleteWalkDialog pathId={walk.id} onDeleted={onDeleted} onClose={() => setDeleting(false)} />
      )}
    </li>
  );
}

/** "Walks you stopped", folded at the end of the page. */
export default function StoppedWalks({ walks, onOpen, onDeleted }) {
  if (walks.length === 0) return null;
  return (
    <Folded title="Walks you stopped">
      <ul className="alchemy-list">
        {walks.map((walk) => (
          <StoppedWalk key={walk.id} walk={walk} onOpen={onOpen} onDeleted={onDeleted} />
        ))}
      </ul>
    </Folded>
  );
}

/**
 * A stopped walk as it was left, to be read: nothing on it is changed
 * before it is taken up again.
 */
export function StoppedWalkPage({
  path, source, canTakeUp, headingRef, onTakenUp, onDeleted, onBack,
}) {
  const { busy, error, takeUp } = useTakeUp(path.id, onTakenUp);
  const [deleting, setDeleting] = useState(false);
  const pairs = path.pairs || [];
  const shown = pairs.filter((p) => p.state !== 'set_aside');
  const instructions = path.instructions_kind ? `/artifacts/${path.instructions_kind}` : null;

  return (
    <div className="alchemy">
      <div ref={headingRef} tabIndex={-1} className="alchemy-title-focus">
        {source && <BookTitle source={source} small />}
      </div>
      <div className="alchemy-note">
        <p className="alchemy-text">
          You stopped this walk.
          {path.started_at && ` You began it on ${formatLongDate(path.started_at)}.`}
        </p>
        <div className="alchemy-buttons">
          {canTakeUp && (
            <button type="button" className="alchemy-button" onClick={takeUp} disabled={busy}>
              {busy ? 'One moment…' : 'Take it up again'}
            </button>
          )}
          <button type="button" className="alchemy-button alchemy-button-plain" onClick={onBack} disabled={busy}>
            Back
          </button>
        </div>
        {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
      </div>

      {(shown.length > 0 || instructions) && (
        <section className="alchemy-pairs-part" aria-labelledby="alchemy-pairs-heading">
          <div className="alchemy-pairs-head">
            <h2 id="alchemy-pairs-heading">The book's words and yours</h2>
            {instructions && <Link to={instructions} className="alchemy-link">My instructions</Link>}
          </div>
          {shown.length > 0 ? (
            <ul className="alchemy-pairs">
              {shown.map((pair) => <AlchemyPair key={pair.step_id} pair={pair} readOnly />)}
            </ul>
          ) : (
            <p className="alchemy-text alchemy-empty">
              {pairs.length > 0 ? 'Everything you met is set aside.' : 'You met no passage on this walk.'}
            </p>
          )}
        </section>
      )}
      {path.note && <KeptText title="What Loore will remember for next time" value={path.note} />}
      {path.about_me && <KeptText title="What Loore should know" value={path.about_me} />}
      <AlchemyLocks locks={path.locks || []} stopped />
      <SetAside pairs={pairs.filter((p) => p.state === 'set_aside')} />
      <EarlierMeetings meetings={path.meetings || []} />

      <footer className="alchemy-leave">
        <button type="button" className="alchemy-quiet" onClick={() => setDeleting(true)}>
          Delete this walk
        </button>
      </footer>
      {deleting && (
        <DeleteWalkDialog pathId={path.id} onDeleted={onDeleted} onClose={() => setDeleting(false)} />
      )}
    </div>
  );
}
