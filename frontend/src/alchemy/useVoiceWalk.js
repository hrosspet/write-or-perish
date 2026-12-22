import { useEffect, useState } from 'react';
import { fetchAlchemy, sourceOfPath } from './alchemy';

/** The walk a Voice address names (`/voice?alchemy=<path id>`), or null. */
export function walkIdOf(searchParams) {
  const id = Number(searchParams.get('alchemy'));
  return Number.isInteger(id) && id > 0 ? id : null;
}

/**
 * The walk a Voice meeting belongs to: `{ path, source }` once it is
 * known, for the book's name and the first question. `closed`: there is no
 * such walk any more, or they stopped it, so no meeting starts. Where the
 * server cannot be asked, the meeting goes on without the name, and the
 * server still decides.
 */
export default function useVoiceWalk(walkId) {
  const [walk, setWalk] = useState(null);
  useEffect(() => {
    setWalk(null);
    if (!walkId) return undefined;
    let cancelled = false;
    fetchAlchemy(walkId)
      .then((data) => {
        if (cancelled) return;
        const path = data.path && data.path.id === walkId ? data.path : null;
        setWalk({
          path,
          source: path ? sourceOfPath(data) : null,
          closed: !path || path.state === 'ended',
        });
      })
      .catch(() => {
        if (!cancelled) setWalk({ path: null, source: null, closed: false });
      });
    return () => { cancelled = true; };
  }, [walkId]);
  return walk;
}
