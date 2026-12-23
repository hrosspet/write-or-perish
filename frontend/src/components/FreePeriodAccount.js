import React, { useCallback, useState } from "react";
import { useUser } from "../contexts/UserContext";
import api from "../api";
import DeleteAccountDialog from "./DeleteAccountDialog";
import { downloadAccountData, EXPORT_FAILED_MESSAGE } from "../utils/dataExport";
import { forgetCohortOnSignOut } from "../utils/cohort";
import {
  accountStartNote, freePeriodOf, notStartedAccountText, startLabel,
} from "../utils/freePeriod";

const backendUrl = process.env.REACT_APP_BACKEND_URL || "";

// The Account page before the free period starts (first letters, #849):
// only what is open to the account then (D2): a line about the free days
// with a button that starts them, without the dialog in between (Peter,
// 2026-12-22: "Only one click should be needed"), signing out, the data
// download and deleting the account (the subscribe page's own three).
// The rest of the page asks the server for what such an account does not
// reach yet.
// *onStart*, *busy* and *error*: the gate's (useFreePeriodGate), as the
// dialog has them.
export default function FreePeriodAccount({ onStart, busy = false, error = null }) {
  const { user } = useUser();
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [linkSent, setLinkSent] = useState(false);
  const [exportFailed, setExportFailed] = useState(false);
  const closeDelete = useCallback(() => setDeleteOpen(false), []);
  const fp = freePeriodOf(user);

  const downloadData = async () => {
    setExportFailed(!(await downloadAccountData()));
  };

  const requestDeletion = async (typed) => {
    const res = await api.post("/account/delete", { confirm: typed });
    setDeleteOpen(false);
    if (res.data.status === "scheduled") {
      window.location.assign(
        `/account-deleted?on=${encodeURIComponent(res.data.delete_on || "")}`);
      return;
    }
    setLinkSent(true);
  };

  if (!user || !fp) return null;

  const quiet = {
    background: "none", border: "none", padding: 0, cursor: "pointer",
    color: "var(--text-muted)", fontFamily: "var(--sans)", fontWeight: 300,
    fontSize: "0.85rem", textDecoration: "none",
  };

  return (
    <div style={{ maxWidth: 600, margin: "0 auto", padding: "3rem 1.5rem" }}>
      <h2 style={{
        fontFamily: "var(--serif)", fontWeight: 300, fontSize: "1.6rem",
        color: "var(--text-primary)", margin: "0 0 1.5rem",
      }}>
        Account
      </h2>
      <div id="subscription" style={{ scrollMarginTop: "72px" }}>
        <div style={{
          fontFamily: "var(--sans)", fontSize: "0.7rem", letterSpacing: "0.12em",
          textTransform: "uppercase", color: "var(--text-muted)", marginBottom: "8px",
        }}>
          Free period
        </div>
        <p style={{
          fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.95rem",
          color: "var(--text-secondary)", lineHeight: 1.7, margin: "0 0 1rem",
        }}>
          {notStartedAccountText(fp)}
        </p>
        <button
          type="button"
          onClick={onStart}
          disabled={busy}
          style={{
            background: "var(--accent)", color: "var(--bg-deep)",
            border: "1px solid var(--accent)", borderRadius: 6,
            padding: "10px 18px", minHeight: 44,
            cursor: busy ? "default" : "pointer", opacity: busy ? 0.7 : 1,
            fontFamily: "var(--sans)", fontWeight: 500, fontSize: "0.92rem",
          }}
        >
          {busy ? "Starting…" : startLabel(fp.days)}
        </button>
        <p style={{
          fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.82rem",
          color: "var(--text-muted)", lineHeight: 1.6, margin: "0.9rem 0 0",
        }}>
          {accountStartNote(fp)}
        </p>
        {error && (
          <p role="alert" style={{
            fontFamily: "var(--sans)", fontSize: "0.88rem",
            color: "var(--error)", margin: "0.9rem 0 0",
          }}>
            {error}
          </p>
        )}
      </div>

      {linkSent && (
        <p role="status" style={{ ...quiet, cursor: "default", lineHeight: 1.6, marginTop: "2rem" }}>
          We sent a link to confirm the deletion to {user.email}.
        </p>
      )}
      {exportFailed && (
        <p role="alert" style={{ ...quiet, cursor: "default", lineHeight: 1.6, marginTop: "2rem" }}>
          {EXPORT_FAILED_MESSAGE}
        </p>
      )}
      <div style={{ display: "flex", flexWrap: "wrap", gap: "1.5rem", marginTop: "3rem" }}>
        <a href={`${backendUrl}/auth/logout`} style={quiet} onClick={forgetCohortOnSignOut}>Sign out</a>
        <button type="button" style={quiet} onClick={downloadData}>
          Download your data
        </button>
        <button type="button" style={quiet} onClick={() => setDeleteOpen(true)}>
          Delete my account
        </button>
      </div>
      <DeleteAccountDialog
        open={deleteOpen}
        username={user.username}
        email={user.email}
        info={user.account_deletion}
        xConnected={!!user.data_deletion?.x_connected}
        writingDeletionAt={null}
        onConfirm={requestDeletion}
        onClose={closeDelete}
      />
    </div>
  );
}
