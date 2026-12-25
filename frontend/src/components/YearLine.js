import React, { useState } from "react";
import { Link } from "react-router-dom";
import api from "../api";
import { useUser } from "../contexts/UserContext";
import { useToast } from "../contexts/ToastContext";
import "../yearLine.css";

/**
 * Home's one quiet line about the person's year (YEAR_V1, A.232). The
 * server says whether to show it (user.year_line): from 26 December to 15
 * January, to somebody who has a year to look back on, until they close
 * it. Closing holds for good; the menu's "Your year" stays. The line it
 * leaves behind for this visit says where the page is, with Undo.
 */
export default function YearLine() {
  const { user, setUser } = useUser();
  const [closed, setClosed] = useState(null);
  const line = closed || (user && user.year_line);
  return line ? <Line line={line} closed={closed} setClosed={setClosed} setUser={setUser} /> : null;
}

function Line({ line, closed, setClosed, setUser }) {
  const { addToast } = useToast();
  const [busy, setBusy] = useState(false);

  const change = (close) => {
    setBusy(true);
    Promise.resolve(api.put("/year/line", { closed: close })).then((res) => {
      setClosed(close ? line : null);
      if (setUser) setUser((u) => ({ ...u, ...res.data }));
    }).catch(() => addToast("That did not work. Try again."))
      .finally(() => setBusy(false));
  };

  return (
    <p className="year-line" data-testid="year-line">
      {closed ? (
        <>
          <span>This line will not come back. Your year stays in the menu.</span>
          <button type="button" disabled={busy} onClick={() => change(false)}>Undo</button>
        </>
      ) : (
        <>
          <Link to={`/year/${line.year}`}>
            {line.made ? `Your look back on ${line.year}` : `Look back on ${line.year}`}
          </Link>
          <button type="button" className="year-line-close" disabled={busy} aria-label="Close this line for good"
                  title="Close this line for good" onClick={() => change(true)}>
            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor"
                 strokeWidth="1.3" strokeLinecap="round" aria-hidden="true">
              <path d="M2 2l8 8M10 2l-8 8" />
            </svg>
          </button>
        </>
      )}
    </p>
  );
}
