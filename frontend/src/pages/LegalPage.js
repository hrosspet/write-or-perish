import React, { useEffect } from "react";
import { Link, useLocation } from "react-router-dom";
import { useUser } from "../contexts/UserContext";
import LegalDocument from "../legal/LegalDocument";
import terms from "../legal/terms.json";
import privacy from "../legal/privacy.json";

// /terms and /privacy (#440): public pages for everyone, signed in or not,
// under the navigation bar (Peter, 2026-12-22) and with no acceptance dialog
// over them (App renders them before anything of the app). The text comes from the same JSON the
// acceptance dialog and the phone apps use.
const DOCS = {
  terms: { doc: terms, other: { to: "/privacy", label: "Privacy Policy" } },
  privacy: { doc: privacy, other: { to: "/terms", label: "Terms of Service" } },
};

export const LEGAL_PATHS = ["/terms", "/privacy"];

// The document's own title ("Terms of Service", "Privacy Policy").
const titleOf = (doc) => (doc.blocks.find((b) => b.type === "title") || {}).text;

// underNavBar: the app's navigation bar is over the page (App).
export default function LegalPage({ kind, underNavBar = false }) {
  const { doc, other } = DOCS[kind];
  const { hash } = useLocation();
  const { user } = useUser() || {};

  useEffect(() => {
    const before = document.title;
    document.title = `${titleOf(doc)} — Loore`;
    return () => { document.title = before; };
  }, [doc]);

  // A link to a section (/privacy#prefill) scrolls to it once rendered.
  useEffect(() => {
    if (!hash) {
      window.scrollTo(0, 0);
      return;
    }
    const el = document.getElementById(decodeURIComponent(hash.slice(1)));
    if (el && el.scrollIntoView) el.scrollIntoView();
  }, [kind, hash]);

  return (
    <div className="loore-legal-page" style={{
      minHeight: "100vh", background: "var(--bg-deep)", color: "var(--text-primary)",
      padding: underNavBar ? "6rem 1.5rem 5rem" : "3rem 1.5rem 5rem",
    }}>
      <div style={{ maxWidth: 680, margin: "0 auto" }}>
        {/* Without the navigation bar the name leads back into Loore. */}
        {!underNavBar && (
        <Link to={user ? "/" : "/landing"} style={{
          display: "inline-block", fontFamily: "var(--sans)", fontSize: "0.72rem",
          letterSpacing: "0.2em", textTransform: "uppercase", color: "var(--text-muted)",
          textDecoration: "none", marginBottom: "1.6rem",
        }}>
          Loore
        </Link>
        )}
        <LegalDocument doc={doc} variant="page" />
        <div style={{
          marginTop: "3rem", paddingTop: "1.5rem", borderTop: "1px solid var(--border)",
          fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.9rem",
          color: "var(--text-muted)",
        }}>
          See also the{" "}
          <Link to={other.to} style={{ color: "var(--accent)", textDecoration: "none" }}>
            {other.label}
          </Link>.
        </div>
      </div>
    </div>
  );
}
