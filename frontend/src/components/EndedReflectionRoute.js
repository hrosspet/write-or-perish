import React, { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';
import SubscribePage from '../pages/SubscribePage';
import { AudioProvider } from '../contexts/AudioContext';
import {
  peekPrefetchedNode, prefetchNode, takePrefetchedNode,
} from '../hooks/useNodePrefetch';

// /node/<id> for a person whose free period ended without a subscription
// (first letters, #849). The start dialog said "You can read your letter
// and your first reflection either way": the server lets such an account read
// its first reflection's thread and nothing else (backend utils/
// free_period.reads_reflection_after_end), so the thread page opens when
// the node comes back, and the subscribe page shows for any other node
// (refused with `no_subscription`). The node fetched here is the one the
// thread page then shows (useNodePrefetch): it is not asked for twice.
// Inside the thread the reply form gives way to the way to subscribe
// (NodeDetail, FirstReflectionEnded).
export default function EndedReflectionRoute() {
  const { id } = useParams();
  // 'loading', 'open' (the thread page) or 'closed' (the subscribe page).
  const [shown, setShown] = useState(() => (peekPrefetchedNode(id) ? 'open' : 'loading'));
  const shownRef = useRef(shown);
  shownRef.current = shown;

  useEffect(() => {
    if (peekPrefetchedNode(id)) {
      setShown('open');
      return undefined;
    }
    // A move inside the open thread page: the page fetches the node itself
    // (NodeDetailWrapper) and shows the server's answer; asking here too
    // would send the request twice.
    if (shownRef.current === 'open') return undefined;
    let live = true;
    setShown('loading');
    const cancel = prefetchNode(id, () => {
      if (!live) return;
      if (peekPrefetchedNode(id)) {
        setShown('open');
        return;
      }
      // Failed, or slower than the prefetch waits: the request decides.
      const request = takePrefetchedNode(id);
      if (!request) {
        setShown('closed');
        return;
      }
      request.then(
        () => { if (live) setShown('open'); },
        () => { if (live) setShown('closed'); },
      );
    });
    return () => {
      live = false;
      cancel();
    };
  }, [id]);

  if (shown === 'closed') return <SubscribePage />;
  if (shown === 'loading') return null;
  return (
    <AudioProvider>
      <div style={{ padding: '16px 20px 0' }}>
        <Link to="/" style={{
          fontFamily: 'var(--serif)', fontSize: '1.3rem', fontWeight: 300,
          color: 'var(--accent)', textDecoration: 'none',
        }}>Loore</Link>
      </div>
      <NodeDetailWrapper />
    </AudioProvider>
  );
}
