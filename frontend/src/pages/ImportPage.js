import React, { useEffect } from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import ImportData from "../components/ImportData";
import { useUser } from "../contexts/UserContext";

/**
 * The Import page: the person's own writing only (Peter, 2026-12-10).
 * Everything imported here becomes their entries. What someone else wrote
 * (Community Archive tweets, X bookmarks, a PDF by someone else, the
 * Chrome clipper) is saved on the References page.
 */
export default function ImportPage() {
  const location = useLocation();
  const ownTweetsHandle = useUser()?.user?.own_tweets_handle || null;
  // "Import as entries" on References' Community Archive card comes here
  // (/import#own-tweets, A.184). React Router doesn't scroll to a hash on
  // a navigation inside the app, and the card shows once the user is in.
  const toOwnTweets = location.hash === "#own-tweets";
  useEffect(() => {
    if (!toOwnTweets || !ownTweetsHandle) return;
    const el = document.getElementById("own-tweets");
    if (el && el.scrollIntoView) el.scrollIntoView({ block: "start" });
  }, [toOwnTweets, ownTweetsHandle, location.key]);

  // The X Bookmarks card was here until 2026-12-10: old "X disconnected"
  // notices link to /import#x-bookmarks, and an X connect started before
  // the deploy comes back to /import?x_connect=…
  if (location.hash === "#x-bookmarks"
      || new URLSearchParams(location.search).has("x_connect")) {
    return (
      <Navigate
        replace
        to={{ pathname: "/references", search: location.search, hash: "#x-bookmarks" }}
      />
    );
  }

  return (
    <div style={{
      maxWidth: 600,
      margin: "0 auto",
      padding: "3rem 1.5rem",
    }}>
      <h2 style={{
        fontFamily: "var(--serif)",
        fontWeight: 300,
        fontSize: "1.4rem",
        color: "var(--text-primary)",
        marginBottom: "0.8rem",
      }}>
        Import Data
      </h2>
      <p data-testid="import-intro" style={{
        fontFamily: "var(--sans)",
        fontWeight: 300,
        fontSize: "0.9rem",
        lineHeight: 1.6,
        color: "var(--text-muted)",
        margin: "0 0 1.5rem 0",
      }}>
        Bring in what you wrote elsewhere: notes, journals, documents you
        wrote, your tweets and your conversations with ChatGPT or Claude.
        Everything imported here becomes your entries, and Loore treats it as
        written by you (in imported conversations, the AI's replies stay AI
        replies). For things written by someone else, use{" "}
        <Link to="/references" style={{ color: "var(--accent)" }}>References</Link>.
      </p>
      <ImportData inline />
    </div>
  );
}
