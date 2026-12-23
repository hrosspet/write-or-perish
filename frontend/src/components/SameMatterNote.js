import React, { useEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { SAME_MATTER_PATH, sameMatterLine } from '../utils/sameMatter';

/**
 * The line where the confirmation of a deletion stands: other entries seem to
 * be about the same, with a way to look at them (A.243). It stays while the
 * page does, because it holds a link; it goes with the next page, a press, or
 * "Close", and does not come back.
 *
 * done: what the confirmation says ("Deleted."). takenBack: the entry's id.
 */
export default function SameMatterNote({ done, takenBack, found, onGone }) {
  const { key } = useLocation();
  const openedOn = useRef(key);
  useEffect(() => {
    if (key !== openedOn.current) onGone();
  }, [key, onGone]);
  return (
    <div role="status" className="same-matter-note">
      <span>
        {done} {sameMatterLine(found)}{' '}
        <Link
          to={SAME_MATTER_PATH}
          state={{ takenBack, ids: found.ids }}
          className="same-matter-link"
        >
          Look at {found.ids.length === 1 ? 'it' : 'them'}
        </Link>
      </span>
      <button type="button" aria-label="Close" onClick={onGone}>&times;</button>
    </div>
  );
}
