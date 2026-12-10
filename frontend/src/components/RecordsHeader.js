import React from "react";
import { Link } from "react-router-dom";
import { searchShortcut } from "../utils/searchShortcut";

// The person's two records, always in this order so the names keep their
// places when moving between the pages: the Log (what they wrote) and
// References (what they saved from elsewhere). Peter, 2026-12-09: the
// References page was too hidden for the Beta, and the bar has no room.
export const RECORDS = [
  { key: "log", name: "Log", path: "/log", search: "Search your entries" },
  { key: "references", name: "References", path: "/references", search: "Search your references" },
];

// The titles' size as before (2rem). Measured in Chrome with the served
// Cormorant: "Log", the 1.75rem gap and "References" take 208px, the
// search button 36px more, so the row fits the 256px a 320px phone
// leaves inside the page's 2rem sides; no smaller size is needed.
const nameStyle = {
  fontFamily: "var(--serif)",
  fontWeight: 300,
  fontSize: "2rem",
  margin: 0,
  whiteSpace: "nowrap",
};

/**
 * The header of the Log and References pages: both names side by side,
 * the current one as the page's h2 with the accent rule under it, the
 * other a link; the search button on the right. One component so the
 * two headers cannot drift apart. Hover and focus of the link live in
 * index.css (.records-header-link).
 */
export default function RecordsHeader({ current, onSearchClick }) {
  const here = RECORDS.find((r) => r.key === current) || RECORDS[0];
  const shortcut = searchShortcut();
  return (
    // The rule hangs below the title (absolutely placed), so the row's
    // height is the title's own and the search button centres on it;
    // this padding makes room for it.
    <div style={{ marginBottom: "2.5rem", paddingBottom: "calc(0.8rem + 1px)" }}>
      <div style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "1rem",
      }}>
        <nav
          aria-label="Your records"
          style={{ display: "flex", alignItems: "baseline", gap: "1.75rem", minWidth: 0 }}
        >
          {RECORDS.map((r) => (r.key === here.key ? (
            <div key={r.key} style={{ position: "relative" }}>
              <h2 aria-current="page" style={{ ...nameStyle, color: "var(--text-primary)" }}>
                {r.name}
              </h2>
              {/* The rule runs the width of the current title. */}
              <div aria-hidden="true" style={{
                position: "absolute",
                left: 0,
                right: 0,
                top: "calc(100% + 0.8rem)",
                height: "1px",
                backgroundColor: "var(--accent)",
                opacity: 0.5,
              }} />
            </div>
          ) : (
            <Link key={r.key} to={r.path} className="records-header-link" style={nameStyle}>
              {r.name}
            </Link>
          )))}
        </nav>
        {onSearchClick && (
          <button
            type="button"
            onClick={onSearchClick}
            aria-label={here.search}
            title={shortcut ? `${here.search} (${shortcut})` : here.search}
            style={{
              background: "none",
              border: "none",
              cursor: "pointer",
              color: "var(--text-muted)",
              // Larger tap target for mobile without shifting the layout.
              padding: "8px",
              margin: "-8px",
              display: "flex",
              alignItems: "center",
              flexShrink: 0,
              transition: "color 0.15s ease",
            }}
            onMouseEnter={(e) => { e.currentTarget.style.color = "var(--accent)"; }}
            onMouseLeave={(e) => { e.currentTarget.style.color = "var(--text-muted)"; }}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"
              strokeLinejoin="round" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <line x1="20" y1="20" x2="16.05" y2="16.05" />
            </svg>
          </button>
        )}
      </div>
    </div>
  );
}
