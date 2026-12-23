import React from "react";
import { Link } from "react-router-dom";
import { searchShortcut } from "../utils/searchShortcut";
import HelpPopover from "./HelpPopover";

// The person's two records, always in this order so the names keep their
// places when moving between the pages: the Log (what they wrote) and
// References (what they saved from elsewhere). Peter, 2026-12-09: the
// References page was too hidden for the Beta, and the bar has no room.
// `add` names the page's plus (Peter, 2026-12-11): on the Log it opens
// Write new entry, on References the dialog that saves a reference.
export const RECORDS = [
  { key: "log", name: "Log", path: "/log", search: "Search your entries", add: "Write new entry" },
  { key: "references", name: "References", path: "/references", search: "Search your references", add: "Save a reference" },
];

// The name of the "?" beside the References title (its `help`).
export const WHAT_IS_A_REFERENCE = "What is a reference?";

// The "?" beside References (its `help`) and its gap take 20px more
// (24px until 2026-12-17, when the "?" lost its circle; the breakpoints
// were measured with 24px and now leave 4px to spare), so on References
// alone the names get smaller sooner: 1.75rem with a 1.25rem gap below
// 372px, 1.5rem with a 1rem gap below 342px (index.css,
// .records-header-names-help), keeping at least 16px before the search
// button down to a 320px phone. The Log's header is as before.
// The titles' size (2rem; 1.75rem up to 359px wide, index.css). Measured
// in Chrome with the served Cormorant: "Log", the 1.75rem gap and
// "References" take 208px, the search button and the plus 76px more
// (16px gap, 20px icon, 20px gap, 20px icon). That fits the 296px a
// 360px phone leaves inside the page's 2rem sides; on a 320px phone the
// smaller names make it fit in 256px.
const nameStyle = {
  fontFamily: "var(--serif)",
  fontWeight: 300,
  fontSize: "2rem",
  margin: 0,
  whiteSpace: "nowrap",
};

// The header's icon buttons: a 20px icon with an 8px tap margin around
// it that does not move the layout. Keyboard focus: .records-header-icon
// in index.css (the global button rule removes the outline).
const iconButtonStyle = {
  background: "none",
  border: "none",
  cursor: "pointer",
  padding: "8px",
  margin: "-8px",
  display: "flex",
  alignItems: "center",
  flexShrink: 0,
  transition: "color 0.15s ease",
};

/**
 * The plus at the right end of the Log's and References' header: the
 * same icon, size and place on both pages, named by `label`. In the
 * accent, as the page's one action; the search icon beside it stays
 * muted.
 */
export function AddButton({ label, onClick }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="records-header-icon"
      data-testid="records-add"
      style={{ ...iconButtonStyle, color: "var(--accent)" }}
      onMouseEnter={(e) => { e.currentTarget.style.color = "var(--accent-hover)"; }}
      onMouseLeave={(e) => { e.currentTarget.style.color = "var(--accent)"; }}
    >
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
        stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"
        aria-hidden="true">
        <path d="M12 4.5v15M4.5 12h15" />
      </svg>
    </button>
  );
}

/**
 * The current page's name as its h2, with the accent rule under it; with
 * `help`, the "?" right of it (outside the rule, which runs the width of
 * the title).
 */
function CurrentName({ name, help }) {
  const title = (
    <div style={{ position: "relative" }}>
      <h2 aria-current="page" className="records-header-name"
        style={{ ...nameStyle, color: "var(--text-primary)" }}>
        {name}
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
  );
  if (!help) return title;
  // The "?" follows the title as an upper index: smaller, lifted off the
  // baseline, close after the last letter (Peter, 2026-12-18; and as on
  // the iPhone and Android).
  return (
    <div className="records-header-current" style={{ display: "flex", alignItems: "baseline", gap: "2px" }}>
      {title}
      <HelpPopover label={help.label} raised>{help.content}</HelpPopover>
    </div>
  );
}

/**
 * The header of the Log and References pages: both names side by side,
 * the current one as the page's h2 with the accent rule under it, the
 * other a link; on the right the search button and, with `onAdd`, the
 * plus (AddButton). One component so the two headers cannot drift
 * apart. Hover and focus of the link live in index.css
 * (.records-header-link).
 *
 * `help` ({ label, content }) puts a "?" beside the current title that
 * opens `content` (HelpPopover). Only References passes it (Peter,
 * 2026-12-16: "the explanation should show only when References are
 * open"); the Log's header, and "References" as a link there, stay as
 * they were.
 */
export default function RecordsHeader({ current, onSearchClick, onAdd, help }) {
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
          className={help ? "records-header-names records-header-names-help" : "records-header-names"}
          style={{ display: "flex", alignItems: "baseline", gap: "1.75rem", minWidth: 0 }}
        >
          {RECORDS.map((r) => (r.key === here.key ? (
            <CurrentName key={r.key} name={r.name} help={help} />
          ) : (
            <Link key={r.key} to={r.path} className="records-header-link records-header-name" style={nameStyle}>
              {r.name}
            </Link>
          )))}
        </nav>
        {(onSearchClick || onAdd) && (
          <div style={{ display: "flex", alignItems: "center", gap: "20px", flexShrink: 0 }}>
            {onSearchClick && (
              <button
                type="button"
                onClick={onSearchClick}
                aria-label={here.search}
                title={shortcut ? `${here.search} (${shortcut})` : here.search}
                className="records-header-icon"
                style={{ ...iconButtonStyle, color: "var(--text-muted)" }}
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
            {onAdd && <AddButton label={here.add} onClick={onAdd} />}
          </div>
        )}
      </div>
    </div>
  );
}
