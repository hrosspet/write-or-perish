import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../api';
import { whereItStands } from '../utils/fixRequests';
import { formatDate } from '../utils/date';
import '../components/fixRequests/requests.css';

/**
 * What the person asked for (FIX_REQUESTS_V1; docs/FIX-COPIES.md, "What
 * people see"): each issue they filed from Loore, with one line on where
 * it stands. What can be tried comes first; nothing here is counted.
 */
export default function RequestsPage() {
  const [requests, setRequests] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    document.title = 'What you asked for — Loore';
    api.get('/fix-requests')
      .then((res) => setRequests(res.data.requests))
      .catch(() => setError("What you asked for couldn't be loaded. Load the page again."));
    return () => { document.title = 'Loore'; };
  }, []);

  const ready = (r) => r.state === 'ready';
  const ordered = requests && [...requests.filter(ready), ...requests.filter((r) => !ready(r))];
  return (
    <main className="asked">
      <h1>What you asked for</h1>
      {error && <p className="asked-error" role="alert">{error}</p>}
      {!requests && !error && <p className="asked-now">Loading…</p>}
      {ordered && !ordered.length && (
        <p className="asked-now">
          Nothing yet. When something in Loore is broken or missing, say so in a
          session. Loore writes it down, and you decide whether to send it. From
          then on you see here what becomes of it.
        </p>
      )}
      {ordered && ordered.length > 0 && (
        <ul className="asked-list">
          {ordered.map((r) => (
            <li key={r.id} className={ready(r) ? 'asked-ready' : undefined}>
              <Link to={`/requests/${r.id}`}>
                <span className="asked-title">{r.title}</span>
                <span className="asked-state">{whereItStands(r)}</span>
                <span className="asked-quiet">
                  You asked {asked(r.asked_at)}.
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}

function asked(iso) {
  const day = formatDate(iso);
  return day === 'today' || day === 'yesterday' ? day : `on ${day}`;
}
