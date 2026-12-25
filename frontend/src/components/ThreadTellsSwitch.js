import React, { useState } from 'react';
import api from '../api';
import { tellsRequest, tellsText } from '../utils/circles';

// In the banner of a thread of two: whether Home has a line for the
// viewer when the other person writes there. Theirs alone; the other
// person is not told.
export default function ThreadTellsSwitch({ audience }) {
  const [on, setOn] = useState(!!audience.tells);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const change = async () => {
    setBusy(true);
    setFailed(false);
    try {
      const res = await tellsRequest(api, audience.entry_id, !on);
      setOn(!!res.data.tells);
    } catch (err) {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ color: 'var(--text-secondary)', fontSize: '0.8rem' }}>
      {tellsText(audience.other, on)}{' '}
      <button type="button" onClick={change} disabled={busy} style={{
        minHeight: '44px', padding: '0 6px', margin: '-8px 0 -12px', border: 0,
        background: 'transparent', color: 'var(--accent)', cursor: 'pointer',
        fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
      }}>
        {on ? 'Turn it off' : 'Turn it on'}
      </button>
      {failed && (
        <span role="alert" style={{ color: 'var(--error)' }}>
          {' '}That did not work. Try again.
        </span>
      )}
    </div>
  );
}
