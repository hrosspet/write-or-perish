import React from "react";
import { FaSpinner } from "react-icons/fa";

/**
 * "Your tweets from the Community Archive" on the Import page (A.184;
 * Peter, 2026-12-11): shown to an account whose X account Loore knows
 * (user.own_tweets_handle: an X sign-in, Connect X or the X bookmarks
 * connection). It says what the choice means, entries against references
 * ("we need to explain the choice"), and what the archive has against the
 * X archive file. The fetch and the confirm dialog are ImportData's, the
 * X archive import's own.
 */

export const OWN_TWEETS_TITLE = "Your tweets from the Community Archive";
export const OWN_TWEETS_EXPLAINED =
  "Bring in your own tweets as entries. Loore treats them as your writing: "
  + "they shape your profile and intentions, and the AI reads them like "
  + "anything else you wrote. If you only want to search and quote them, "
  + "save them as references on the ";
export const ownTweetsSource = (handle) =>
  `Loore reads the tweets of @${handle}, your X account, from the open `
  + "Community Archive. The archive has only what was uploaded to it, so it "
  + "may miss your newest tweets. Import Tweets below, with the archive file "
  + "X lets you download, brings in everything up to the day you downloaded it.";
export const OWN_TWEETS_BUTTON = "Fetch my tweets";

const cardStyle = {
  background: "var(--bg-card)",
  border: "1px solid var(--border)",
  borderRadius: "10px",
  padding: "20px 24px",
  marginBottom: "1.2rem",
  scrollMarginTop: "72px",
};

const titleStyle = {
  fontFamily: "var(--serif)", fontWeight: 300, fontSize: "1.2rem",
  color: "var(--text-primary)", margin: "0 0 6px 0",
};

const helpStyle = {
  fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.85rem",
  color: "var(--text-muted)", margin: "0 0 12px 0", lineHeight: 1.6,
};

const buttonStyle = {
  padding: "8px 18px", background: "var(--accent)", border: "none",
  borderRadius: "6px", color: "var(--bg-deep)",
  fontFamily: "var(--sans)", fontSize: "0.85rem", fontWeight: 400,
};

export default function OwnTweetsCard({ handle, fetching, read, message, disabled, onFetch }) {
  return (
    <div id="own-tweets" data-testid="own-tweets-card" style={cardStyle}>
      <h3 style={titleStyle}>{OWN_TWEETS_TITLE}</h3>
      <p style={helpStyle}>
        {OWN_TWEETS_EXPLAINED}
        <a href="/references#sources" style={{ color: "var(--accent)" }}>References page</a>
        {" "}instead.
      </p>
      <p style={helpStyle}>{ownTweetsSource(handle)}</p>
      <button
        onClick={onFetch}
        disabled={disabled || fetching}
        style={{
          ...buttonStyle,
          cursor: disabled || fetching ? "not-allowed" : "pointer",
          opacity: disabled && !fetching ? 0.6 : 1,
        }}
      >
        {fetching ? (
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.4em" }}>
            <FaSpinner className="spin" aria-hidden="true" />
            Reading your tweets…
            {read > 0 && <span style={{ opacity: 0.75 }}>{read.toLocaleString()}</span>}
          </span>
        ) : OWN_TWEETS_BUTTON}
      </button>
      {message && (
        <p role="alert" style={{ ...helpStyle, color: "var(--accent)", margin: "10px 0 0 0" }}>
          {message}
        </p>
      )}
    </div>
  );
}
