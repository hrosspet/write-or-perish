import React, { useState, useCallback, useRef, useEffect } from "react";
import { Link, useNavigate, useLocation } from "react-router-dom";
import { useUser } from "../contexts/UserContext";
import ModelSelector from "../components/ModelSelector";
import CraftIcon from "../components/CraftIcon";
import api from "../api";
import useSubmitShortcut from "../hooks/useSubmitShortcut";
import { emailState } from "../utils/emailState";
import DeleteWritingDialog from "../components/DeleteWritingDialog";
import DeleteAccountDialog, { deleteAccountSectionText } from "../components/DeleteAccountDialog";
import DisconnectXDialog from "../components/DisconnectXDialog";
import SignOutEverywhereDialog from "../components/SignOutEverywhereDialog";
import SubscriptionSection from "../components/SubscriptionSection";
import InviteSection from "../components/InviteSection";
import BothProvidersDialog, { ownProviderName, openaiPathsNote } from "../components/BothProvidersDialog";
import { noteBothProvidersLater } from "../hooks/useBothProvidersQuestion";
import {
  TWEET_SEED_LABEL, prefillRefusedText, showsTweetSeed, tweetSeedHelp,
} from "../utils/tweetSeed";
import StartingPointProgress from "../components/StartingPointProgress";
import {
  formatDeletionDate, leaveDeletedAccount, reloadUser, restoreWriting,
  writingRestorable, X_REMOVE_ACCESS_STEPS,
} from "../utils/dataDeletion";
// Where Connect X (#311) comes back to: /account?x_login=<outcome>#x.
import { X_LOGIN_MESSAGES } from "../utils/xLogin";
import Switch from "../components/Switch";
import { whenShown } from "../utils/whenOpened";
import { isReviewAccount, REVIEW_ACCOUNT_TEXT } from "../utils/reviewAccount";
import VoiceRow from "../components/VoiceRow";

const MatchingSwitch = whenShown(() => import("../components/intentions/MatchingSwitch"));

const backendUrl = process.env.REACT_APP_BACKEND_URL || "";

// What Disconnect X (#494) did, from the server's answer: whether X
// confirmed that Loore's access is gone, and what became of the bookmark
// sync. Otherwise the user gets the steps to remove Loore on X.
export function disconnectXMessage(data) {
  const parts = ["X disconnected. You sign in with email."];
  if (data?.bookmark_sync === "kept") {
    parts.push("Your X bookmarks keep syncing, so X still lists Loore as an app with access to your account.");
    return parts.join(" ");
  }
  if (data?.bookmark_sync === "ended") {
    parts.push("Bookmark sync has stopped; bookmarks already in Loore stay.");
  }
  parts.push(data?.x_access_removed
    ? "Loore has removed its access on X."
    : `X may still list Loore as an app with access to your account. To remove it: ${X_REMOVE_ACCESS_STEPS}`);
  return parts.join(" ");
}

// Width of every on/off row on this page (the settings and the "What
// Glean reads" sources): the name on the left, the track on the right, so
// all tracks stand in one column. Wide enough for the longest name
// ("External references", about 7.5rem) plus a gap and the track, and no
// wider, so a short name ("News") does not stand far from its switch.
const SWITCH_ROW_WIDTH = "12rem";
// Glean and its sources stand in one bordered panel, set in by this much
// (plus the 1px border); their rows are that much narrower, so their
// tracks stand in the same column as every other switch on the page.
const GROUP_INSET = "0.875rem";
const GROUPED_SWITCH_WIDTH = `calc(${SWITCH_ROW_WIDTH} - ${GROUP_INSET} - 1px)`;

export default function AccountPage() {
  const { user, setUser } = useUser();
  const navigate = useNavigate();
  const location = useLocation();

  // Connect X outcome: read once, then drop it from the URL so a reload
  // doesn't repeat the message.
  const [xMsg, setXMsg] = useState(
    () => X_LOGIN_MESSAGES[new URLSearchParams(location.search).get("x_login")] || null
  );
  const [xSaving, setXSaving] = useState(false);
  useEffect(() => {
    if (new URLSearchParams(location.search).has("x_login")) {
      navigate({ pathname: location.pathname, hash: location.hash }, { replace: true });
    }
  }, [location.search, location.pathname, location.hash, navigate]);

  // Disconnect X (#494): the server revokes Loore's access at X. An
  // account that also syncs its X bookmarks is asked first whether that
  // sync ends too.
  const [disconnectXOpen, setDisconnectXOpen] = useState(false);
  const disconnectX = async (endBookmarkSync) => {
    setXSaving(true);
    setXMsg(null);
    try {
      const res = endBookmarkSync
        ? await api.delete("/dashboard/x", { data: { end_bookmark_sync: true } })
        : await api.delete("/dashboard/x");
      setUser((prev) => ({ ...prev, twitter_login: false, twitter_handle: null }));
      setXMsg({ type: "success", text: disconnectXMessage(res?.data) });
      setDisconnectXOpen(false);
      // The deletion dialogs' X notes read the rest of the user.
      reloadUser(setUser);
    } catch (e) {
      setDisconnectXOpen(false);
      setXMsg({ type: "error", text: e.response?.data?.error || "Could not disconnect X." });
    } finally {
      setXSaving(false);
    }
  };
  const startDisconnectX = () => {
    if (user?.data_deletion?.x_connected) {
      setXMsg(null);
      setDisconnectXOpen(true);
    } else {
      disconnectX(false);
    }
  };
  const closeDisconnectX = useCallback(() => setDisconnectXOpen(false), []);

  // Sign out everywhere (A.153): every sign-in of the account ends, this
  // browser's too, so it is asked first. Logout in the menu ends only this
  // browser's.
  const [signOutAllOpen, setSignOutAllOpen] = useState(false);
  const [signOutAllBusy, setSignOutAllBusy] = useState(false);
  const [signOutAllError, setSignOutAllError] = useState(null);
  const closeSignOutAll = useCallback(() => {
    setSignOutAllOpen(false);
    setSignOutAllError(null);
  }, []);
  const signOutEverywhere = async () => {
    setSignOutAllBusy(true);
    setSignOutAllError(null);
    try {
      const res = await fetch(`${backendUrl}/auth/sign-out-everywhere`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: "{}",
      });
      let data = {};
      try {
        data = await res.json();
      } catch (e) {
        data = {};
      }
      if (res.ok) {
        window.location.href = data.redirect || "/";
        return;
      }
      setSignOutAllError(data.error || "Could not sign out everywhere. Please try again.");
    } catch (e) {
      setSignOutAllError("Could not sign out everywhere. Please try again.");
    }
    setSignOutAllBusy(false);
  };

  // Deep-link anchors (e.g. /account#model from the changelog): scroll
  // the target row into view on arrival. BrowserRouter doesn't handle
  // hash scrolling on SPA navigations, and the previous page's scroll
  // offset carries over — without this the linked setting can sit just
  // off-screen.
  useEffect(() => {
    if (!location.hash) return;
    const el = document.getElementById(location.hash.slice(1));
    if (el) el.scrollIntoView({ block: "start" });
  }, [location.hash]);

  // Username editing
  const [username, setUsername] = useState(user?.username || "");
  const [usernameSaving, setUsernameSaving] = useState(false);
  const [usernameMsg, setUsernameMsg] = useState(null); // { type, text }
  const usernameInputRef = useRef(null);

  const [selectedModel, setSelectedModel] = useState(user?.preferred_model || null);

  // Email change / add (#260). The address only binds when the link sent
  // to it is confirmed from inside this account (ConfirmEmailPage); until
  // then the backend keeps it as pending_email and we show "check your
  // inbox".
  const [emailInput, setEmailInput] = useState("");
  const [emailSaving, setEmailSaving] = useState(false);
  const [emailMsg, setEmailMsg] = useState(null); // { type, text }
  const emailInputRef = useRef(null);
  // One request at a time. emailSaving alone does not do it: state lands a
  // render later, so a second handler in the same tick (or a double click)
  // still saw false, and each POST mails a link that voids the one before.
  const emailInFlight = useRef(false);

  const sendEmailLink = async (address, { resend = false } = {}) => {
    const value = (address || "").trim();
    if (!value || emailInFlight.current) return;
    emailInFlight.current = true;
    setEmailSaving(true);
    setEmailMsg(null);
    try {
      const res = await api.post("/dashboard/email", { email: value });
      setUser((prev) => ({ ...prev, ...emailState(res.data) }));
      setEmailInput("");
      // The pending notice below is the confirmation of a first send.
      if (resend) {
        setEmailMsg({ type: "success", text: "New link sent. The earlier one no longer works." });
      }
    } catch (e) {
      setEmailMsg({
        type: "error",
        text: e.response?.data?.error || "Could not send the confirmation email.",
      });
    } finally {
      emailInFlight.current = false;
      setEmailSaving(false);
    }
  };

  // Both answer with the account's email state as the server has it, so a
  // change confirmed elsewhere since this page loaded shows up here.
  const cancelPendingEmail = async () => {
    if (emailInFlight.current) return;
    emailInFlight.current = true;
    setEmailSaving(true);
    setEmailMsg(null);
    try {
      const res = await api.delete("/dashboard/email/pending");
      setUser((prev) => ({ ...prev, ...emailState(res.data) }));
    } catch (e) {
      setEmailMsg({ type: "error", text: "Could not cancel the pending change." });
    } finally {
      emailInFlight.current = false;
      setEmailSaving(false);
    }
  };

  const removeEmail = async () => {
    if (emailInFlight.current) return;
    emailInFlight.current = true;
    setEmailSaving(true);
    setEmailMsg(null);
    try {
      const res = await api.delete("/dashboard/email");
      setUser((prev) => ({ ...prev, ...emailState(res.data) }));
      setEmailMsg({ type: "success", text: "Email removed. You sign in with X." });
    } catch (e) {
      setEmailMsg({ type: "error", text: e.response?.data?.error || "Could not remove the email." });
    } finally {
      emailInFlight.current = false;
      setEmailSaving(false);
    }
  };

  // Cmd+Return / Ctrl+Enter; plain Enter is the input's onKeyDown, which
  // leaves the modified key to this hook so one keypress sends one link.
  useSubmitShortcut(
    emailInputRef,
    () => sendEmailLink(emailInput),
    !emailSaving && !!emailInput.trim(),
  );

  // "Delete all my content" (#268): the content is hidden at once and
  // deleted forever after the grace period; until then "Restore my
  // writing" brings it back. The state comes with the user (/dashboard)
  // and is read again when the page opens.
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deletionBusy, setDeletionBusy] = useState(false);
  const [deletionMsg, setDeletionMsg] = useState(null);
  const closeDeleteDialog = useCallback(() => setDeleteOpen(false), []);

  // The user is read once per app load, so `new_writing` is stale after
  // writing in the same session and then opening this page in-app: read
  // the deletion state again when the page opens (one request, no poll).
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await api.get("/account/data");
        const status = res?.data;
        if (!active || !status || typeof status !== "object" || !("status" in status)) return;
        setUser((prev) => (prev ? { ...prev, data_deletion: status } : prev));
      } catch (e) {
        // The state from the app load stays.
      }
    })();
    return () => { active = false; };
  }, [setUser]);

  const scheduleDeletion = async (typed) => {
    // Asked again while a deletion waits: it takes in what was written
    // since, and the page otherwise looks the same apart from the date.
    const again = writingRestorable(user?.data_deletion);
    let res;
    try {
      res = await api.delete("/account/data", { data: { confirm: typed } });
    } catch (e) {
      // Asked again just as the earlier deletion started: the dialog shows
      // the server's message, and the section the running deletion.
      if (e?.response?.data?.code === "already_running") reloadUser(setUser);
      throw e;
    }
    setUser((prev) => ({ ...prev, data_deletion: res.data }));
    setDeleteOpen(false);
    setDeletionMsg(again && res.data?.purge_at ? {
      type: "success",
      text: `What you wrote since is deleted too. You can restore all of it until ${formatDeletionDate(res.data.purge_at)}.`,
    } : null);
    // has_own_entries changes with the writing.
    reloadUser(setUser);
  };

  // "Delete my account" (#269): an email account gets a confirmation
  // link; one without email is scheduled at once and signed out.
  const [accountOpen, setAccountOpen] = useState(false);
  const [accountLinkSent, setAccountLinkSent] = useState(false);
  const closeAccountDialog = useCallback(() => setAccountOpen(false), []);

  const requestAccountDeletion = async (typed) => {
    const res = await api.post("/account/delete", { confirm: typed });
    setAccountOpen(false);
    if (res.data.status === "scheduled") {
      await leaveDeletedAccount(user, res.data);
      return;
    }
    setAccountLinkSent(true);
  };

  const restoreDeletedWriting = async () => {
    setDeletionBusy(true);
    setDeletionMsg(null);
    try {
      await restoreWriting(setUser);
      setDeletionMsg({ type: "success", text: "Your content is restored." });
    } catch (e) {
      setDeletionMsg({
        type: "error",
        text: e.response?.data?.error || "Could not restore your content. Please try again.",
      });
    } finally {
      setDeletionBusy(false);
    }
  };

  // Privacy / AI usage defaults
  const [privacySaving, setPrivacySaving] = useState(false);
  const [publicSideSaving, setPublicSideSaving] = useState(false);
  const [externalContentSaving, setExternalContentSaving] = useState(false);
  const [gleanSaving, setGleanSaving] = useState(false);
  const [gleanSourcesSaving, setGleanSourcesSaving] = useState(false);
  const [aiUsageSaving, setAiUsageSaving] = useState(false);
  const [craftSaving, setCraftSaving] = useState(false);
  const [providersSaving, setProvidersSaving] = useState(false);
  const [providersError, setProvidersError] = useState("");
  const [tweetSeedSaving, setTweetSeedSaving] = useState(false);
  const [tweetSeedError, setTweetSeedError] = useState("");
  // The both-providers question (#599) after a preferred-model change,
  // while the user has never answered it (user.ask_both_providers.model).
  const [askProviders, setAskProviders] = useState(false);

  const usernameValid = (val) => {
    const v = val.trim();
    if (!v) return "Username cannot be empty.";
    if (v.length > 64) return "Username must be 64 characters or fewer.";
    if (!/^[a-zA-Z0-9_]+$/.test(v))
      return "Only letters, numbers, and underscores allowed.";
    return null;
  };

  const saveUsername = async () => {
    const err = usernameValid(username);
    if (err) {
      setUsernameMsg({ type: "error", text: err });
      return;
    }
    setUsernameSaving(true);
    setUsernameMsg(null);
    try {
      const res = await api.put("/dashboard/user", { username: username.trim() });
      if (res.data.user) setUser(res.data.user);
      setUsernameMsg({ type: "success", text: "Username updated." });
    } catch (e) {
      setUsernameMsg({
        type: "error",
        text: e.response?.data?.error || "Failed to update username.",
      });
    } finally {
      setUsernameSaving(false);
    }
  };

  // Cmd+Return / Ctrl+Enter saves the username (#129). Plain Enter already
  // saves via the input's onKeyDown; this keeps the shortcut uniform.
  useSubmitShortcut(
    usernameInputRef,
    () => { if (!usernameSaving && username.trim() !== user?.username) saveUsername(); },
    !usernameSaving && username.trim() !== user?.username,
  );

  const handleModelChange = useCallback(
    async (model, how) => {
      setSelectedModel(model);
      // The picker also calls this with the default it fills in when the
      // page opens. Only the person's own pick is saved (#785), so an
      // account that picked nothing keeps no model.
      if (!how?.picked) return;
      try {
        const res = await api.put("/dashboard/user", { preferred_model: model });
        if (res.data.user) {
          setUser(res.data.user);
          if (res.data.user.ask_both_providers?.model) {
            setAskProviders(true);
          }
        }
      } catch (e) {
        // Silently fall back to localStorage
      }
    },
    [setUser]
  );

  // The both-providers answer (#599) says when it did not save: a user
  // who changes yes to no must know if the no did not reach the server.
  const saveBothProviders = async (value) => {
    setProvidersSaving(true);
    setProvidersError("");
    try {
      const res = await api.put("/dashboard/user", { profile_both_providers: value });
      if (res.data.user) setUser(res.data.user);
    } catch (e) {
      setProvidersError("Couldn't save your answer. Please try again.");
    } finally {
      setProvidersSaving(false);
    }
  };

  // The answer to "Start from your tweets?" (#662). Like the
  // both-providers answer, a failed save says so: a no that did not
  // reach the server must not look given.
  const saveTweetSeed = async (value) => {
    setTweetSeedSaving(true);
    setTweetSeedError("");
    try {
      const res = await api.put("/dashboard/user", { prefill_consent: value });
      if (res.data.user) setUser(res.data.user);
    } catch (e) {
      setTweetSeedError("Couldn't save your answer. Please try again.");
    } finally {
      setTweetSeedSaving(false);
    }
  };

  const saveField = async (field, value, setSaving) => {
    setSaving(true);
    try {
      const res = await api.put("/dashboard/user", { [field]: value });
      if (res.data.user) setUser(res.data.user);
    } catch (e) {
      // silent
    } finally {
      setSaving(false);
    }
  };

  const labelStyle = {
    fontFamily: "var(--sans)",
    fontWeight: 400,
    fontSize: "0.85rem",
    color: "var(--text-secondary)",
    marginBottom: "4px",
  };

  // The name of an on/off setting, left of its switch on the same line.
  const switchNameStyle = { ...labelStyle, marginBottom: 0 };

  const helperStyle = {
    fontFamily: "var(--sans)",
    fontWeight: 300,
    fontSize: "0.78rem",
    color: "var(--text-muted)",
    marginTop: "4px",
  };

  const inputStyle = {
    width: "100%",
    padding: "10px 12px",
    borderRadius: "6px",
    border: "1px solid var(--border)",
    backgroundColor: "var(--bg-input)",
    color: "var(--text-primary)",
    fontFamily: "var(--sans)",
    fontWeight: 300,
    fontSize: "0.95rem",
    boxSizing: "border-box",
  };

  const selectStyle = {
    ...inputStyle,
    cursor: "pointer",
    WebkitAppearance: "none",
    appearance: "none",
  };

  const rowStyle = { marginBottom: "1.25rem" };

  const inlineActionStyle = {
    background: "none", border: "none", padding: 0,
    color: "var(--accent)", cursor: "pointer",
    fontFamily: "var(--sans)", fontSize: "inherit",
  };

  if (!user) return null;
  // A review account (the level "test"): the server refuses what it may
  // not change; its controls are disabled or hidden here.
  const review = isReviewAccount(user);
  // The Glean sources list is shown (NEWS_GLEAN_V1, Glean on).
  const gleanGrouped = !!user.glean_enabled
    && Array.isArray(user.glean_source_choices);

  return (
    <div
      style={{
        maxWidth: 600,
        margin: "0 auto",
        padding: "3rem 1.5rem",
      }}
    >
      <h2
        style={{
          fontFamily: "var(--serif)",
          fontWeight: 300,
          fontSize: "1.4rem",
          color: "var(--text-primary)",
          marginBottom: "1.5rem",
        }}
      >
        Account
      </h2>

      {review && (
        <div role="note" style={{ ...helperStyle, fontSize: "0.85rem", marginTop: 0, marginBottom: "1.25rem" }}>
          {REVIEW_ACCOUNT_TEXT.notice}
        </div>
      )}

      {/* ─── Account info ─── */}

      <div style={rowStyle}>
        <div style={labelStyle}>Username</div>
        <div style={{ display: "flex", gap: "8px" }}>
          <input
            ref={usernameInputRef}
            value={username}
            onChange={(e) => {
              setUsername(e.target.value);
              setUsernameMsg(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !review) saveUsername();
            }}
            disabled={review}
            aria-label="Username"
            style={{ ...inputStyle, flex: 1 }}
          />
          <button
            onClick={saveUsername}
            disabled={review || usernameSaving || username.trim() === user.username}
            style={{
              padding: "8px 16px",
              borderRadius: "6px",
              border: "1px solid var(--accent)",
              background: "none",
              color: "var(--accent)",
              fontFamily: "var(--sans)",
              fontWeight: 300,
              fontSize: "0.85rem",
              cursor:
                usernameSaving || username.trim() === user.username
                  ? "default"
                  : "pointer",
              opacity:
                usernameSaving || username.trim() === user.username ? 0.4 : 1,
            }}
          >
            {usernameSaving ? "Saving..." : "Save"}
          </button>
        </div>
        {usernameMsg && (
          <div
            style={{
              ...helperStyle,
              color:
                usernameMsg.type === "error"
                  ? "var(--accent)"
                  : "var(--text-muted)",
            }}
          >
            {usernameMsg.text}
          </div>
        )}
        <div style={helperStyle}>Letters, numbers, and underscores only.</div>
      </div>

      <div style={rowStyle} id="email">
        <div style={labelStyle}>Email</div>
        <div style={{ display: "flex", gap: "8px" }}>
          <input
            ref={emailInputRef}
            type="email"
            aria-label={user.email ? `New email address (current: ${user.email})` : "Email address"}
            value={emailInput}
            placeholder={user.email || "Add an email to sign in with"}
            onChange={(e) => {
              setEmailInput(e.target.value);
              setEmailMsg(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.metaKey && !e.ctrlKey && !review) sendEmailLink(emailInput);
            }}
            disabled={review}
            style={{ ...inputStyle, flex: 1 }}
          />
          <button
            onClick={() => sendEmailLink(emailInput)}
            disabled={review || emailSaving || !emailInput.trim()}
            style={{
              padding: "8px 16px",
              borderRadius: "6px",
              border: "1px solid var(--accent)",
              background: "none",
              color: "var(--accent)",
              fontFamily: "var(--sans)",
              fontWeight: 300,
              fontSize: "0.85rem",
              whiteSpace: "nowrap",
              cursor: emailSaving || !emailInput.trim() ? "default" : "pointer",
              opacity: emailSaving || !emailInput.trim() ? 0.4 : 1,
            }}
          >
            {emailSaving ? "Sending..." : "Send confirmation link"}
          </button>
        </div>
        {user.pending_email && (
          <div style={helperStyle}>
            {user.pending_email_expired
              ? `The confirmation link sent to ${user.pending_email} has expired.`
              : `Confirmation link sent to ${user.pending_email}. Open it to make it your sign-in address. Nothing after a few minutes? Check the spelling; an address that already signs in to Loore can't be added here.`}
            {" "}
            <span style={{ whiteSpace: "nowrap" }}>
              <button
                type="button"
                onClick={() => sendEmailLink(user.pending_email, { resend: true })}
                disabled={emailSaving}
                style={inlineActionStyle}
              >
                {user.pending_email_expired ? "Send a new link" : "Resend"}
              </button>
              {" · "}
              <button
                type="button"
                onClick={cancelPendingEmail}
                disabled={emailSaving}
                style={inlineActionStyle}
              >
                Cancel
              </button>
            </span>
          </div>
        )}
        {emailMsg && (
          <div
            style={{
              ...helperStyle,
              color: emailMsg.type === "error" ? "var(--accent)" : "var(--text-muted)",
            }}
          >
            {emailMsg.text}
          </div>
        )}
        <div style={helperStyle}>
          {user.email
            ? "The new address becomes yours once you confirm it from the link we send to it."
            : "You currently sign in with X only."}
          {user.email && user.twitter_login && !review && (
            <>
              {" "}
              <button
                type="button"
                onClick={removeEmail}
                disabled={emailSaving}
                style={{
                  background: "none", border: "none", padding: 0,
                  color: "var(--text-muted)", textDecoration: "underline",
                  cursor: "pointer", fontFamily: "var(--sans)", fontSize: "inherit",
                }}
              >
                Remove email
              </button>
            </>
          )}
        </div>
      </div>

      {/* Connect X (#311). The button leaves for X and comes back here
          with ?x_login=<outcome>#x; scrollMarginTop clears the navbar. */}
      <div id="x" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
        <div style={labelStyle}>X</div>
        {user.twitter_login ? (
          <div
            style={{
              ...inputStyle,
              backgroundColor: "transparent",
              border: "1px solid var(--border)",
              opacity: 0.6,
            }}
          >
            {user.twitter_handle ? `Connected as @${user.twitter_handle}` : "Connected"}
          </div>
        ) : review ? (
          <div style={{ ...helperStyle, marginTop: 0 }}>{REVIEW_ACCOUNT_TEXT.x}</div>
        ) : (
          <a
            href={`${backendUrl}/auth/x/connect`}
            style={{
              display: "inline-block",
              padding: "8px 16px",
              borderRadius: "6px",
              border: "1px solid var(--accent)",
              color: "var(--accent)",
              fontFamily: "var(--sans)",
              fontWeight: 300,
              fontSize: "0.85rem",
              textDecoration: "none",
            }}
          >
            Connect X
          </a>
        )}
        {xMsg && (
          <div
            style={{
              ...helperStyle,
              color: xMsg.type === "error" ? "var(--accent)" : "var(--text-muted)",
            }}
          >
            {xMsg.text}
          </div>
        )}
        <div style={helperStyle}>
          {user.twitter_login
            ? "Sign in with X opens this account."
            : "Lets you sign in with X as well. X will ask you to allow Loore."}
          {user.twitter_login && user.email && (
            <>
              {" "}
              <button
                type="button"
                onClick={startDisconnectX}
                disabled={xSaving}
                style={{
                  background: "none", border: "none", padding: 0,
                  color: "var(--text-muted)", textDecoration: "underline",
                  cursor: "pointer", fontFamily: "var(--sans)", fontSize: "inherit",
                }}
              >
                Disconnect X
              </button>
            </>
          )}
        </div>
        <DisconnectXDialog
          open={disconnectXOpen}
          busy={xSaving}
          onChoose={disconnectX}
          onClose={closeDisconnectX}
        />
      </div>

      {/* Sign out everywhere (A.153), beside the ways to sign in. Anchor:
          /account#sign-out-everywhere */}
      <div id="sign-out-everywhere" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
        <div style={labelStyle}>Signed-in devices</div>
        <button
          type="button"
          onClick={() => setSignOutAllOpen(true)}
          style={{ ...quietButtonStyle, color: "var(--text-primary)" }}
        >
          Sign out everywhere…
        </button>
        <div style={helperStyle}>
          Signs you out on every browser and phone, this one too. Logout in
          the menu signs out only this browser.
        </div>
        <SignOutEverywhereDialog
          open={signOutAllOpen}
          busy={signOutAllBusy}
          error={signOutAllError}
          onConfirm={signOutEverywhere}
          onClose={closeSignOutAll}
        />
      </div>

      {/* Payments (#438): the Subscription section takes the Plan row's
          place only while the server has payments on. */}
      {user.payments_enabled ? (
        <SubscriptionSection user={user} setUser={setUser} />
      ) : (
      <div style={rowStyle}>
        <div style={labelStyle}>Plan</div>
        <div
          style={{
            ...inputStyle,
            backgroundColor: "transparent",
            border: "1px solid var(--border)",
            opacity: 0.6,
            textTransform: "capitalize",
          }}
        >
          {user.plan || "free"}
        </div>
      </div>
      )}

      {/* Referrals (#439): one personal invite a month, only while the
          server has them on. No counts, no reminders. */}
      {user.referrals_enabled && !review && <InviteSection />}

      {/* ─── Settings ─── */}

      <h3
        style={{
          fontFamily: "var(--serif)",
          fontWeight: 300,
          fontSize: "1.15rem",
          color: "var(--text-primary)",
          marginTop: "2rem",
          marginBottom: "1.25rem",
        }}
      >
        Settings
      </h3>

      {/* scrollMarginTop keeps the anchored row clear of the fixed navbar */}
      <div id="model" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
        <div style={labelStyle}>Default model</div>
        <ModelSelector
          nodeId={null}
          selectedModel={selectedModel}
          onModelChange={handleModelChange}
          style={{
            padding: "10px 12px",
            fontSize: "0.95rem",
            color: "var(--text-primary)",
          }}
        />
        <div style={helperStyle}>
          Used for profile generation and LLM responses.
        </div>
      </div>

      {/* The voice Loore reads in: not there while the server has no
          choice of voices. Anchor: /account#voice */}
      <VoiceRow rowStyle={rowStyle} labelStyle={labelStyle} inputStyle={inputStyle} helperStyle={helperStyle} />

      {/* Both providers for background tasks (#599). Anchor for the
          question's link: /account#background-tasks. Until the user
          answers, no option is selected: no answer is not a no. */}
      <div id="background-tasks" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
        <div style={labelStyle}>Background tasks</div>
        <select
          aria-label="Background tasks"
          value={user.profile_both_providers === true ? "both"
            : user.profile_both_providers === false ? "one" : ""}
          disabled={providersSaving}
          onChange={(e) => saveBothProviders(e.target.value === "both")}
          style={selectStyle}
        >
          {user.profile_both_providers == null && (
            <option value="" disabled>Not answered yet</option>
          )}
          <option value="both">Anthropic and OpenAI</option>
          <option value="one">{ownProviderName(user)} only</option>
        </select>
        {providersError && (
          <div role="alert" style={{ ...helperStyle, color: "var(--accent)" }}>
            {providersError}
          </div>
        )}
        <div style={helperStyle}>
          Loore does some work in the background, such as building your
          profile from your writing. In our tests, using both gave the best
          results. With both, your writing can be read by OpenAI's and
          Anthropic's models.
          With {ownProviderName(user)} only, all of
          it stays with {ownProviderName(user)}
          {user.profile_both_providers == null
            ? ", as it does until you answer." : "."}
        </div>
        {openaiPathsNote(ownProviderName(user)) && (
          <div style={helperStyle}>{openaiPathsNote(ownProviderName(user))}</div>
        )}
      </div>

      <div style={rowStyle}>
        <div style={labelStyle}>Default privacy</div>
        <select
          aria-label="Default privacy"
          value={user.default_privacy_level || "private"}
          disabled={privacySaving || review}
          onChange={(e) =>
            saveField("default_privacy_level", e.target.value, setPrivacySaving)
          }
          style={selectStyle}
        >
          <option value="private">Private</option>
          {/* Circles has no default audience: it is chosen per entry. */}
          <option value="circles" disabled>
            {user.circles_enabled
              ? "Circles (chosen for each entry)" : "Circles (coming soon)"}
          </option>
          <option value="public">Public</option>
        </select>
        <div style={helperStyle}>
          Default visibility for new entries.
        </div>
      </div>

      {/* Right under Default privacy: the two defaults of a new entry
          stand together, Glean after them (Peter, 2026-12-15). Anchor for
          deep links: /account#ai-usage (the Voice screen links here when
          AI usage keeps Voice mode from recording). */}
      <div id="ai-usage" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
        <div style={labelStyle}>Default AI usage</div>
        <select
          aria-label="Default AI usage"
          value={user.default_ai_usage || "chat"}
          disabled={aiUsageSaving || review}
          onChange={(e) =>
            saveField("default_ai_usage", e.target.value, setAiUsageSaving)
          }
          style={selectStyle}
        >
          <option value="none">None</option>
          <option value="chat">Chat</option>
          <option value="train">Train</option>
        </select>
        <div style={helperStyle}>
          {review ? REVIEW_ACCOUNT_TEXT.aiUsage
            : "Controls how AI can use your new entries by default."}
        </div>
      </div>

      {/* Circles: the user's lists of people, and what others share
          with them. Shown only where Circles is on for the account. */}
      {user.circles_enabled && (
        <div id="circles" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
          <div style={labelStyle}>Circles</div>
          <div style={{ display: "flex", gap: "18px", flexWrap: "wrap" }}>
            <Link to="/circles" style={{ color: "var(--accent)", fontFamily: "var(--sans)", fontSize: "0.9rem" }}>
              Your circles
            </Link>
            <Link to="/shared" style={{ color: "var(--accent)", fontFamily: "var(--sans)", fontSize: "0.9rem" }}>
              Shared with you
            </Link>
          </div>
          <div style={helperStyle}>
            Share an entry with people you choose, under "Who can read
            this" when you write or edit it.
          </div>
        </div>
      )}

      {/* Glean (#435): the user's own switch, shown inside the rollout
          gate. Without a choice it is on for accounts with Community
          Archive or X data; the server says which (glean_enabled). */}
      {user.glean_available && (
        <div id="glean" style={{
          ...rowStyle, scrollMarginTop: "72px",
          // With its sources shown, Glean and "What Glean reads" are one
          // setting in two parts: both stand in one panel (the look of
          // the page's input boxes), the sources below a hairline.
          ...(gleanGrouped ? {
            background: "var(--bg-input)", border: "1px solid var(--border)",
            borderRadius: "6px", padding: `0.75rem ${GROUP_INSET}`,
          } : null),
        }}>
          <Switch
            checked={!!user.glean_enabled}
            disabled={gleanSaving}
            labelFirst
            width={gleanGrouped ? GROUPED_SWITCH_WIDTH : SWITCH_ROW_WIDTH}
            onChange={(on) => saveField("glean_enabled", on, setGleanSaving)}
          >
            <span style={switchNameStyle}>Glean</span>
          </Switch>
          {/* With its sources shown, Glean may read news too (and for an
              account without X data, only news): the helper names the
              sources below instead of the tweets. */}
          <div style={helperStyle}>
            {gleanGrouped ? (
              "When you ask, Loore reads the sources below against what you "
              + "said and shows you the few items worth your time. With Glean "
              + "off, Loore shows no Glean card or button."
            ) : (
              "When you ask, Loore reads the day's tweets in the Community "
              + "Archive against what you said and shows you the few worth "
              + "your time. With Glean off, Loore shows no Glean card or button."
            )}
          </div>
          {/* What Glean reads (NEWS_GLEAN_V1, experimental): one switch
              per source, sent only inside the experiment. A source that
              is off is absent from the Glean menus; one Loore cannot
              offer yet is shown greyed with the reason. */}
          {user.glean_enabled && Array.isArray(user.glean_source_choices) && (
            <fieldset style={{
              border: "none", borderTop: "1px solid var(--border)",
              margin: "0.75rem 0 0", padding: "0.6rem 0 0", minWidth: 0,
            }}>
              <legend style={{
                ...labelStyle, padding: "0 0.5rem 0 0", marginBottom: 0,
                fontSize: "0.78rem", color: "var(--text-muted)",
              }}>What Glean reads</legend>
              {user.glean_source_choices.map((c) => {
                // The last source that is on and that Loore can offer stays on while
                // Glean is on: Glean with nothing to glean is Glean off.
                const lastOne = c.ticked && c.available
                  && user.glean_source_choices.filter(
                    (o) => o.ticked && o.available).length === 1;
                return (
                <div key={c.key} style={{ marginTop: "6px" }}>
                  <div style={{
                    fontFamily: "var(--sans)", fontSize: "0.85rem", fontWeight: 300,
                    color: c.available ? "var(--text-secondary)" : "var(--text-muted)",
                  }}>
                    <Switch
                      checked={!!c.ticked}
                      disabled={!c.available || gleanSourcesSaving || lastOne}
                      dimmed={!c.available}
                      labelFirst
                      width={GROUPED_SWITCH_WIDTH}
                      title={lastOne ? "At least one source stays on while Glean is on. To stop gleaning, turn Glean off." : undefined}
                      onChange={(on) => {
                        const ticked = user.glean_source_choices
                          .filter((o) => (o.key === c.key ? on : o.ticked))
                          .map((o) => o.key);
                        saveField("glean_sources", ticked, setGleanSourcesSaving);
                      }}
                    >
                      {c.name}
                    </Switch>
                  </div>
                  {c.note && (
                    <div style={{ ...helperStyle, marginTop: "2px" }}>
                      {c.note}
                    </div>
                  )}
                </div>
                );
              })}
            </fieldset>
          )}
        </div>
      )}

      {user.external_content_available && (
        <div id="references" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
          <Switch
            checked={!!user.external_content_enabled}
            disabled={externalContentSaving}
            labelFirst
            width={SWITCH_ROW_WIDTH}
            onChange={(on) =>
              saveField("external_content_enabled", on, setExternalContentSaving)
            }
          >
            <span style={switchNameStyle}>External references</span>
          </Switch>
          <div style={helperStyle}>
            Let Loore also search your saved external references (imported
            tweets, bookmarks and clipped web pages) during conversations,
            and quote what it finds. Your own archive is always searchable;
            this switch only adds references. When it is off, the Chrome
            clipper does not save pages, and Loore does not index your
            saved references or read them for its nightly digest; they stay
            on your References page. Add bookmarks or set up
            the Chrome clipper on the{" "}
            <Link to="/references#sources" style={{ color: "var(--accent)" }}>
              References page
            </Link>.
          </div>
        </div>
      )}

      {user.share_v1_available && (
        <div style={rowStyle}>
          <Switch
            checked={!!user.public_sharing_enabled}
            disabled={publicSideSaving || review}
            labelFirst
            width={SWITCH_ROW_WIDTH}
            onChange={(on) =>
              saveField("public_sharing_enabled", on, setPublicSideSaving)
            }
          >
            <span style={switchNameStyle}>Public sharing</span>
          </Switch>
          <div style={helperStyle}>
            The public side of Loore: publish shares to your public page
            and the Commons, and respond in public threads. Experimental.
            Off takes your public pieces and replies off the open web and
            the Commons. A note set to Public stays readable by signed-in
            members until you set it to Private.
          </div>
        </div>
      )}

      {/* Also at the top of the Intentions page. Anchor for deep links:
          /account#introductions */}
      {user.introductions_available && (
        <div id="introductions" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
          <MatchingSwitch
            settings
            width={SWITCH_ROW_WIDTH}
            nameStyle={switchNameStyle}
            noteStyle={helperStyle}
          />
        </div>
      )}

      {/* Fill your account from your tweets (#662, A.202): the card's
          question (PrefillConsentCard), changed here both ways. Until the
          user answers, no option is selected: no answer is not a no. A
          Yes that brought nothing in says why (prefill_refused). Anchor
          for deep links: /account#tweets */}
      {showsTweetSeed(user) && (
        <div id="tweets" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
          <div style={labelStyle}>{TWEET_SEED_LABEL}</div>
          <select
            aria-label={TWEET_SEED_LABEL}
            value={user.prefill_consent || ""}
            disabled={tweetSeedSaving}
            onChange={(e) => saveTweetSeed(e.target.value)}
            style={selectStyle}
          >
            {!user.prefill_consent && (
              <option value="" disabled>Not answered yet</option>
            )}
            <option value="yes">Yes</option>
            <option value="no">No</option>
          </select>
          {tweetSeedError && (
            <div role="alert" style={{ ...helperStyle, color: "var(--accent)" }}>
              {tweetSeedError}
            </div>
          )}
          <div style={helperStyle}>{tweetSeedHelp(user)}</div>
          {user.prefill_consent === "yes" && prefillRefusedText(user.prefill_refused) && (
            <div role="status" style={{ ...helperStyle, color: "var(--text-primary)" }}>
              {prefillRefusedText(user.prefill_refused)}
            </div>
          )}
          {user.starting_point && ["checking", "preparing"].includes(user.starting_point.status) && (
            // After a Yes the server looks for material Loore prepared for
            // this X account (#698): nothing shows while it looks; if it
            // finds some, it says so and opens the profile when ready.
            <StartingPointProgress
              key={user.starting_point.status}
              initial={user.starting_point.status}
              kind={user.starting_point.kind}
              style={{ marginTop: "0.8rem", maxWidth: "none" }}
            />
          )}
        </div>
      )}

      {/* The craft-mode switch also lives in the ⋮ menu; this row is the
          place a user who turned it on and forgot can find out what it
          does and switch it off. Anchor for deep links: /account#craft */}
      <div id="craft" style={{ ...rowStyle, scrollMarginTop: "72px" }}>
        <Switch
          checked={!!user.craft_mode}
          disabled={craftSaving}
          labelFirst
          width={SWITCH_ROW_WIDTH}
          onChange={(on) => saveField("craft_mode", on, setCraftSaving)}
        >
          <span style={{ ...switchNameStyle, display: "flex", alignItems: "center", gap: "8px" }}>
            <CraftIcon />Craft mode
          </span>
        </Switch>
        <div style={helperStyle}>
          Shows extra controls for people who want to steer the details:
          privacy and AI usage on each entry, the auto-generate switch and
          model picker on threads, audio upload, prompt editing and data
          export. Off is the simpler Loore. Menu items and controls added
          by craft mode carry the sliders icon.
        </div>
      </div>

      <div style={rowStyle}>
        <div style={labelStyle}>AI Preferences</div>
        <button
          onClick={() => navigate("/artifacts/ai_preferences")}
          style={{
            ...inputStyle,
            cursor: "pointer",
            textAlign: "left",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
          }}
        >
          <span style={{ color: "var(--text-muted)", fontWeight: 300 }}>
            How AI interacts with you
          </span>
          <span style={{ color: "var(--accent)", fontSize: "0.85rem" }}>
            View
          </span>
        </button>
        <div style={helperStyle}>
          Tone, style, boundaries. Updated automatically during Voice sessions.
        </div>
      </div>

      {/* ─── Delete all my content (#268). Anchor: /account#delete-data,
          where the reminder banner links. ─── */}
      {askProviders && (
        <BothProvidersDialog onClose={(answered) => {
          if (!answered) noteBothProvidersLater();
          setAskProviders(false);
        }} />
      )}

      {review ? (
        <div style={{ ...rowStyle, marginTop: "2rem" }}>
          <div style={helperStyle}>{REVIEW_ACCOUNT_TEXT.deletion}</div>
        </div>
      ) : (<>
      <DeleteWritingSection
        id="delete-data"
        deletion={user.data_deletion}
        busy={deletionBusy}
        msg={deletionMsg}
        onOpen={() => { setDeletionMsg(null); setDeleteOpen(true); }}
        onRestore={restoreDeletedWriting}
        labelStyle={labelStyle}
        helperStyle={helperStyle}
      />
      <DeleteWritingDialog
        open={deleteOpen}
        username={user.username}
        graceDays={user.data_deletion?.grace_days}
        xConnected={!!user.data_deletion?.x_connected}
        waitingUntil={writingRestorable(user.data_deletion) ? user.data_deletion.purge_at : null}
        onConfirm={scheduleDeletion}
        onClose={closeDeleteDialog}
      />

      {/* ─── Delete my account (#269). Anchor: /account#delete-account ─── */}
      <DeleteAccountSection
        id="delete-account"
        info={user.account_deletion}
        email={user.email}
        linkSent={accountLinkSent}
        onOpen={() => setAccountOpen(true)}
        labelStyle={labelStyle}
        helperStyle={helperStyle}
      />
      <DeleteAccountDialog
        open={accountOpen}
        username={user.username}
        email={user.email}
        info={user.account_deletion}
        xConnected={!!user.data_deletion?.x_connected}
        writingDeletionAt={user.data_deletion?.status === "scheduled" ? user.data_deletion.purge_at : null}
        onConfirm={requestAccountDeletion}
        onClose={closeAccountDialog}
      />

      {/* ─── Terms and privacy (#440). Anchor: /account#legal ─── */}
      <div id="legal" style={{ scrollMarginTop: "72px" }}>
        <h3 style={sectionTitleStyle}>Terms and privacy</h3>
        <p style={{ ...helperStyle, fontSize: "0.85rem", lineHeight: 1.6, marginTop: 0 }}>
          The <Link to="/terms" style={{ color: "var(--accent)" }}>Terms of Service</Link> and
          the <Link to="/privacy" style={{ color: "var(--accent)" }}>Privacy Policy</Link> say
          what Loore keeps, who it shares it with, and how to use your rights.
        </p>
      </div>
      </>)}
    </div>
  );
}

function DeleteAccountSection({ id, info, email, linkSent, onOpen, labelStyle, helperStyle }) {
  const bodyStyle = { ...helperStyle, fontSize: "0.85rem", lineHeight: 1.6, marginTop: 0 };
  const days = info?.grace_days || 30;
  const refusal = info?.refusal;
  const minutes = Math.round((info?.link_expires_in || 3600) / 60);
  return (
    <div id={id} style={{ scrollMarginTop: "72px" }}>
      <h3 style={sectionTitleStyle}>Delete my account</h3>
      {linkSent ? (
        <p style={{ ...labelStyle, lineHeight: 1.6 }}>
          Check your email: Loore sent a confirmation link to {email}.
          Nothing changes until you open it and confirm there. The link works
          for {minutes} minutes.
        </p>
      ) : (
        <>
          <p style={bodyStyle}>
            {deleteAccountSectionText(!!info?.confirm_by_email, days)}
          </p>
          {refusal ? (
            <p style={bodyStyle}>{refusal.message}</p>
          ) : (
            <button
              type="button"
              onClick={onOpen}
              style={{ ...quietButtonStyle, color: "var(--error)" }}
            >
              Delete my account…
            </button>
          )}
        </>
      )}
    </div>
  );
}

const sectionTitleStyle = {
  fontFamily: "var(--serif)",
  fontWeight: 300,
  fontSize: "1.15rem",
  color: "var(--text-primary)",
  marginTop: "2.5rem",
  marginBottom: "1rem",
};

const quietButtonStyle = {
  padding: "8px 16px",
  borderRadius: "6px",
  border: "1px solid var(--border)",
  background: "none",
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.85rem",
  cursor: "pointer",
};

function DeleteWritingSection({ id, deletion, busy, msg, onOpen, onRestore, labelStyle, helperStyle }) {
  const status = deletion?.status || null;
  const bodyStyle = { ...helperStyle, fontSize: "0.85rem", lineHeight: 1.6, marginTop: 0 };
  return (
    <div id={id} style={{ scrollMarginTop: "72px" }}>
      <h3 style={sectionTitleStyle}>Delete all my content</h3>

      {status === "scheduled" && writingRestorable(deletion) && (
        <>
          <p style={{ ...labelStyle, lineHeight: 1.6 }}>
            Your content is deleted.
          </p>
          <p style={bodyStyle}>
            You can restore it safely until {formatDeletionDate(deletion.purge_at)}.
            After that it is deleted forever. What you write from now on stays.
          </p>
          <button
            type="button"
            onClick={onRestore}
            disabled={busy}
            style={{ ...quietButtonStyle, borderColor: "var(--accent)", color: "var(--accent)" }}
          >
            {busy ? "Restoring…" : "Restore my content"}
          </button>
          {/* Written or saved since: "Delete all my content" again adds it
              to this deletion, with one new date (Peter, 2026-10-15). */}
          {deletion.new_writing && (
            <>
              <p style={{ ...bodyStyle, marginTop: "1.25rem" }}>
                Since your content was deleted, you have written or saved
                more. It stays, unless you delete all your content again.
                Then everything is deleted forever on one date,{" "}
                {deletion.grace_days || 30} days after you ask again, and
                you can restore all of it until then.
              </p>
              <button
                type="button"
                onClick={onOpen}
                disabled={busy}
                style={{ ...quietButtonStyle, color: "var(--error)" }}
              >
                Delete all my content…
              </button>
            </>
          )}
        </>
      )}

      {status === "scheduled" && !writingRestorable(deletion) && (
        <p style={bodyStyle}>
          Your content will be deleted forever on {formatDeletionDate(deletion.purge_at)}.
        </p>
      )}

      {status === "running" && (
        <p style={bodyStyle}>
          Your content is being deleted forever now. This can take a few minutes.
        </p>
      )}

      {status === "failed" && (
        <p style={bodyStyle}>
          Deleting your content did not finish. We have been told and will
          complete it.
        </p>
      )}

      {(status === null || status === "done") && (
        <>
          {status === "done" && (
            <p style={bodyStyle}>
              Your content was deleted forever on {formatDeletionDate(deletion.finished_at)}.
              {deletion.x_connection_removed && (
                <> Loore no longer keeps your X connection and asked X to
                  remove its access. If X still lists Loore, remove it
                  yourself: {X_REMOVE_ACCESS_STEPS}</>
              )}
            </p>
          )}
          <p style={bodyStyle}>
            Deletes everything you have written or recorded in Loore, and
            what Loore made from it: the AI's replies, your profile, intentions
            and other documents, saved references and imports. Your account,
            username and settings stay. You can restore your content safely
            within {deletion?.grace_days || 30} days. After that it is deleted forever.
          </p>
          <button
            type="button"
            onClick={onOpen}
            style={{ ...quietButtonStyle, color: "var(--error)" }}
          >
            Delete all my content…
          </button>
        </>
      )}

      {msg && (
        <div
          style={{
            ...helperStyle,
            color: msg.type === "error" ? "var(--error)" : "var(--text-muted)",
          }}
        >
          {msg.text}
        </div>
      )}
    </div>
  );
}
