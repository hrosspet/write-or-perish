import React, { useState, useEffect, useCallback, Suspense, lazy } from "react";
import { useNavigate, useParams } from "react-router-dom";
import XLookupConfirmDialog from "./XLookupConfirmDialog";
import PurgeDataDialog from "./PurgeDataDialog";
import AdminDeleteAccountDialog from "./AdminDeleteAccountDialog";
import AdminUnclaimedAccounts from "./AdminUnclaimedAccounts";
import ProfileBuildConfirmDialog from "./ProfileBuildConfirmDialog";
import IntentionsReplaceDialog from "./IntentionsReplaceDialog";
import AdminRefusalDialog, { REFUSAL_TITLES } from "./AdminRefusalDialog";
import AdminPrefillBundles from "./AdminPrefillBundles";
import { offeredModels } from "./ModelSelector";
import { FaTimesCircle, FaFilter, FaCaretDown, FaCaretUp, FaEye, FaEyeSlash } from "react-icons/fa";
import Switch from "./Switch";
import api from "../api";
import { formatDate, formatDateTime } from "../utils/date";
import { useUser } from "../contexts/UserContext";
import AdminSubscriptions from "./AdminSubscriptions";
import ActivityStrip from "./ActivityStrip";

// The first cohort's tab, loaded when it is opened (COHORT_V1 only).
const AdminCohorts = lazy(() => import("./AdminCohorts"));

// Small header toggle that hides rows with $0 in its column.
function ZeroFilterToggle({ active, onToggle, label }) {
  return (
    <button
      type="button"
      onClick={onToggle}
      title={
        active
          ? `Showing only rows with ${label} > $0 — click to show all`
          : `Hide rows with ${label} = $0`
      }
      style={{
        marginLeft: "4px",
        padding: 0,
        background: "none",
        border: "none",
        cursor: "pointer",
        verticalAlign: "middle",
        fontSize: "0.8em",
        color: active ? "var(--accent)" : "var(--text-muted)",
      }}
    >
      <FaFilter />
    </button>
  );
}

// Small header toggle that sorts by its column. `dir` is 'desc' | 'asc' when
// this is the active sort column, else null (shown as a muted down triangle).
function SortToggle({ dir, onToggle, label }) {
  const Icon = dir === "asc" ? FaCaretUp : FaCaretDown;
  return (
    <button
      type="button"
      onClick={onToggle}
      title={
        dir === "asc"
          ? `Sorted by ${label}, smallest first — click for largest first`
          : dir === "desc"
          ? `Sorted by ${label}, largest first — click for smallest first`
          : `Sort by ${label}, largest first`
      }
      style={{
        marginLeft: "4px",
        padding: 0,
        background: "none",
        border: "none",
        cursor: "pointer",
        verticalAlign: "middle",
        fontSize: "0.9em",
        color: dir ? "var(--accent)" : "var(--text-muted)",
      }}
    >
      <Icon />
    </button>
  );
}

// Polls — the admin side of the dev-update channel (#207). Ask the
// community a question; read only the answers users explicitly sent.
const POLL_DATA_SOURCES = [
  { value: "derived", label: "Profile + recent + intentions" },
  { value: "recent_window", label: "Recent writing (context window)" },
];

// Bubble tabs, same treatment as ArtifactsNav (the documents workspace) —
// the admin dashboard is organized as Users / Feedback / Polls sections.
const adminBubbleStyle = (active) => ({
  display: "inline-flex",
  alignItems: "center",
  padding: "6px 14px",
  background: active ? "var(--bg-card)" : "none",
  border: "1px solid",
  borderColor: active ? "var(--accent)" : "var(--border)",
  borderRadius: "16px",
  color: active ? "var(--text-primary)" : "var(--text-muted)",
  fontFamily: "var(--sans)",
  fontSize: "0.8rem",
  fontWeight: 300,
  cursor: "pointer",
});

const ADMIN_TABS = [
  { key: "users", label: "Users" },
  { key: "activity", label: "Activity" },
  { key: "feedback", label: "Feedback" },
  { key: "polls", label: "Polls" },
];
// Payments (#438): shown only while the server has payments on.
const SUBSCRIPTIONS_TAB = { key: "subscriptions", label: "Subscriptions" };
// The first cohort: shown only while COHORT_V1 is on (the current user
// then carries a `cohort` field, null for most accounts).
const COHORTS_TAB = { key: "cohorts", label: "Cohorts" };

// Each tab has its own address, /admin/<key> (the route is
// /admin/:tab? in App.js), so that a reload stays on it (Peter,
// 2026-12-08). The bare /admin, a name that is not a tab, and the address
// of a tab not shown (Cohorts with COHORT_V1 off, Subscriptions with
// payments off) show the default tab.
export const DEFAULT_ADMIN_TAB = "users";
export const adminTabPath = (key) => `/admin/${key}`;
export function adminTabFromAddress(param, tabs) {
  return tabs.some((t) => t.key === param) ? param : DEFAULT_ADMIN_TAB;
}

// Same select treatment as AccountPage's Settings (inputStyle+selectStyle
// there) so admin controls don't render as bare browser widgets.
const adminSelectStyle = {
  padding: "10px 12px",
  borderRadius: "6px",
  border: "1px solid var(--border)",
  backgroundColor: "var(--bg-input)",
  color: "var(--text-primary)",
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.95rem",
  boxSizing: "border-box",
  cursor: "pointer",
  WebkitAppearance: "none",
  appearance: "none",
};

export function AdminPolls() {
  const [polls, setPolls] = useState([]);
  const [question, setQuestion] = useState("");
  const [models, setModels] = useState([]);
  const [modelId, setModelId] = useState("");
  const [dataSource, setDataSource] = useState("derived");
  const [audience, setAudience] = useState(""); // usernames; empty = everyone
  const [responses, setResponses] = useState({}); // poll_id -> array
  const [pollsError, setPollsError] = useState("");

  const fetchPolls = async () => {
    try {
      const res = await api.get("/admin/polls");
      setPolls(res.data.polls);
      return res.data.default_model_id;
    } catch (err) {
      setPollsError("Failed to fetch polls.");
      return null;
    }
  };

  useEffect(() => {
    // Preselect the app default as a concrete model — no ambiguous
    // "default" option that resolves invisibly at creation time.
    Promise.all([
      fetchPolls(),
      // A poll drafts answers like a reply does: chat models only.
      api.get("/nodes/models")
        .then((res) => offeredModels(res.data.models || [], "chat"))
        .catch(() => []),
    ]).then(([defaultModelId, fetchedModels]) => {
      setModels(fetchedModels);
      setModelId((current) => {
        if (current) return current;
        if (fetchedModels.some((m) => m.id === defaultModelId)) {
          return defaultModelId;
        }
        return fetchedModels[0]?.id || "";
      });
    });
  }, []);

  const createPoll = async () => {
    if (!question.trim() || !modelId) return;
    const names = audience
      .split(/[\s,]+/)
      .map((n) => n.replace(/^@/, ""))
      .filter(Boolean);
    if (audience.trim() && names.length === 0) {
      setPollsError("No usernames in the audience field.");
      return;
    }
    try {
      await api.post("/admin/polls", {
        question,
        model_id: modelId,
        data_source: dataSource,
        audience_usernames: names,
      });
      setQuestion("");
      setAudience("");
      fetchPolls();
    } catch (err) {
      setPollsError(err.response?.data?.error || "Failed to create poll.");
    }
  };

  const toggleResponses = async (pollId) => {
    if (responses[pollId]) {
      setResponses((r) => {
        const next = { ...r };
        delete next[pollId];
        return next;
      });
      return;
    }
    try {
      const res = await api.get(`/admin/polls/${pollId}/responses`);
      setResponses((r) => ({ ...r, [pollId]: res.data.responses }));
    } catch (err) {
      setPollsError("Failed to fetch responses.");
    }
  };

  const closePoll = async (pollId) => {
    try {
      await api.post(`/admin/polls/${pollId}/close`);
      fetchPolls();
    } catch (err) {
      setPollsError("Failed to close poll.");
    }
  };

  return (
    <div>
      <div style={{ display: "flex", gap: "10px", marginBottom: "12px" }}>
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask the community a question…"
          style={{ padding: "8px", flex: 1 }}
        />
        <select
          value={modelId}
          onChange={(e) => setModelId(e.target.value)}
          title="Model that drafts answers"
          style={adminSelectStyle}
        >
          {models.map((m) => (
            <option key={m.id} value={m.id}>{m.name}</option>
          ))}
        </select>
        <select
          value={dataSource}
          onChange={(e) => setDataSource(e.target.value)}
          title="What the draft may read (shown to users before opt-in)"
          style={adminSelectStyle}
        >
          {POLL_DATA_SOURCES.map((s) => (
            <option key={s.value} value={s.value}>{s.label}</option>
          ))}
        </select>
        <input
          type="text"
          value={audience}
          onChange={(e) => setAudience(e.target.value)}
          placeholder="Only these users (usernames)"
          title="Leave empty to send to everyone"
          aria-label="Only these users"
          style={{ padding: "8px", width: "190px" }}
        />
        <button onClick={createPoll}>Create poll</button>
      </div>
      {pollsError && <div style={{ color: "var(--error)" }}>{pollsError}</div>}
      {polls.map((p) => (
        <div key={p.id} style={{ borderTop: "1px solid var(--border)", padding: "8px 0" }}>
          <div style={{ display: "flex", gap: "10px", alignItems: "baseline" }}>
            <span style={{ flex: 1 }}>
              {p.question}
              <span style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}>
                {" "}— {p.model_id || "default model"},{" "}
                {(POLL_DATA_SOURCES.find(
                  (s) => s.value === p.data_source) || POLL_DATA_SOURCES[0]
                ).label.toLowerCase()}
              </span>
              {p.audience && (
                <span style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}>
                  {" "}— only {p.audience.join(", ")}
                </span>
              )}
              {p.closed_at && (
                <em style={{ color: "var(--text-muted)" }}> (closed)</em>
              )}
            </span>
            <span style={{ color: "var(--text-muted)", fontSize: "0.85rem", whiteSpace: "nowrap" }}>
              {p.sent_count} sent / {p.declined_count} declined
            </span>
            <button onClick={() => toggleResponses(p.id)}>
              {responses[p.id] ? "Hide" : "Responses"}
            </button>
            {!p.closed_at && (
              <button onClick={() => closePoll(p.id)}>Close</button>
            )}
          </div>
          {responses[p.id] && (
            responses[p.id].length === 0 ? (
              <div style={{ color: "var(--text-muted)", padding: "6px 0 0 12px" }}>
                No responses sent yet.
              </div>
            ) : (
              responses[p.id].map((r) => (
                <div key={r.id} style={{ padding: "6px 0 0 12px" }}>
                  <strong>{r.username}</strong>
                  {r.llm_drafted && (
                    <span style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}> (AI-drafted)</span>
                  )}
                  <div style={{ whiteSpace: "pre-wrap", color: "var(--text-secondary)" }}>
                    {r.content}
                  </div>
                </div>
              ))
            )
          )}
        </div>
      ))}
    </div>
  );
}

// User feedback (#158): proposed by the AI in conversation, sent only on
// the user's explicit confirm. The admin API existed without a UI —
// this lists items and manages their triage status.
const FEEDBACK_STATUSES = ["new", "reviewed", "done"];

// Activity since activation, measured directly (writes / asks / voice),
// not through spend. Active accounts only. The strip is one cell per day:
// filled when the person wrote or asked that day; a dot marks voice.
const relTime = (iso) => {
  if (!iso) return null;
  const ms = Date.now() - new Date(iso + (iso.endsWith("Z") ? "" : "Z")).getTime();
  const m = Math.round(ms / 60000);
  if (m < 60) return `${Math.max(m, 0)}m ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
};

// One entry of the Activity tab's artifacts cell. The server sends the
// artifacts the user created as one entry with counts only: their names
// never reach the admin (Peter, 2026-11-20). Kinds Loore defines keep
// their names.
export function artifactViewLabel(v) {
  if (v.user_created) {
    const n = v.artifacts;
    return `user-created x${v.count} (${n} ${n === 1 ? "artifact" : "artifacts"})`;
  }
  return `${v.kind} x${v.count}`;
}

const pathArea = (p) => {
  if (!p) return null;
  const seg = p.replace(/^\/api\//, "").split("/")[0];
  // `/api/feed` became `/api/log` (#298). Stored paths from before the
  // rename, and the writes still coming from tabs opened before it,
  // are the same area.
  if (seg === "feed") return "log";
  return seg || null;
};

// `focus`: a username to show (Admin -> Cohorts' "In the Activity tab"
// link from an invitation's timeline): the list opens on "all" with that
// account's line marked and scrolled to.
export function AdminActivity({ focus = null } = {}) {
  const [data, setData] = useState(null);
  const [cohort, setCohort] = useState(focus ? "all" : "seeded");
  const [days, setDays] = useState(14);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!focus || !data) return;
    const row = Array.from(document.querySelectorAll("[data-activity-user]"))
      .find((el) => el.getAttribute("data-activity-user") === focus);
    if (row && row.scrollIntoView) row.scrollIntoView({ block: "center" });
  }, [focus, data]);

  useEffect(() => {
    setData(null);
    api.get("/admin/activity", { params: { days } })
      .then((res) => setData(res.data))
      .catch(() => setErr("Failed to fetch activity."));
  }, [days]);

  const COHORTS = [
    ["seeded", "seeded"], ["x", "from X"], ["ca", "from CA"],
    ["unseeded", "not seeded"], ["optout", "opted out"], ["all", "all"],
  ];
  const inCohort = (u) => {
    if (cohort === "all") return true;
    if (cohort === "seeded") return !!u.seeded;
    if (cohort === "unseeded") return !u.seeded;
    if (cohort === "optout") return u.prefill_consent === "no";
    return u.seeded === cohort;
  };
  const users = (data?.users || []).filter(inCohort);
  const cell = { border: "1px solid var(--border)", padding: "6px 8px", whiteSpace: "nowrap", fontSize: "0.9em" };
  const th = { ...cell, textAlign: "left", color: "var(--text-secondary)", fontWeight: 400 };

  return (
    <div>
      <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap", marginBottom: "12px" }}>
        {COHORTS.map(([k, label]) => (
          <button
            key={k}
            onClick={() => setCohort(k)}
            style={{
              padding: "4px 10px", borderRadius: "999px", cursor: "pointer", fontSize: "0.85em",
              border: `1px solid ${cohort === k ? "var(--accent)" : "var(--border)"}`,
              background: "transparent", color: cohort === k ? "var(--accent)" : "var(--text-secondary)",
            }}
          >
            {label}
          </button>
        ))}
        <span style={{ flex: 1 }} />
        <label style={{ fontSize: "0.85em", color: "var(--text-secondary)" }}>
          days{" "}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ ...adminSelectStyle, padding: "4px 8px", fontSize: "0.85em" }}>
            {[7, 14, 30, 60].map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>
      </div>
      {err && <div style={{ color: "var(--error)" }}>{err}</div>}
      {!data && !err && <div style={{ color: "var(--text-muted)" }}>Loading…</div>}
      {data && (
        <div style={{ overflowX: "auto" }}>
          <table style={{ borderCollapse: "collapse", color: "var(--text-primary)", width: "100%" }}>
            <thead>
              <tr>
                <th style={th}>user</th>
                <th style={th} title="Seeded from X API / Community Archive; ✓ = opted in to tweet seed, ✗ = declined">seed</th>
                <th style={th} title="Activation (approved) — everything on this tab counts from here">activated</th>
                <th style={th} title="Last authenticated request (5-min resolution) and the area they were in">last seen</th>
                <th style={th} title={`One cell per day (oldest → newest). Filled = wrote or asked that day; · = voice. Grey = before activation.`}>{data.days.length}d</th>
                <th style={th} title="Days with at least one write or ask / days since activation">active</th>
                <th style={th} title="Human-written nodes (text or voice) since activation">writes</th>
                <th style={th} title="LLM responses requested since activation">asks</th>
                <th style={th} title="Transcribed voice minutes since activation">voice</th>
                <th style={th} title="Nodes imported by the user (archives) since activation">imports</th>
                <th style={th} title="Profile versions created since activation / latest">profile</th>
                <th style={th} title="Artifacts opened since activation (views · most recent first); hover a row for last-view times. The artifacts the user created are one entry: views, and how many different artifacts (their names stay private)">artifacts</th>
                <th style={th} title="Came back the day after activation / any time in days 2–7">d1 / d7</th>
                <th style={th} title="User-initiated spend only (conversation, transcription, TTS, search) since activation">$ own</th>
              </tr>
            </thead>
            <tbody>
              {users.length === 0 && (
                <tr><td style={cell} colSpan={14}><span style={{ color: "var(--text-muted)" }}>No accounts in this cohort.</span></td></tr>
              )}
              {focus && !users.some((u) => u.username === focus) && (
                <tr><td style={cell} colSpan={14}><span style={{ color: "var(--text-muted)" }}>@{focus} is not on this list: it lists approved accounts with paid or free access whose AI setting is not None.</span></td></tr>
              )}
              {users.map((u) => (
                <tr key={u.id} data-activity-user={u.username}
                  style={u.username === focus ? { background: "var(--bg-card)", outline: "1px solid var(--accent)" } : undefined}>
                  <td style={cell}>{u.username}</td>
                  <td style={cell}>
                    {u.seeded === "x" ? "X" : u.seeded === "ca" ? "CA" : "—"}
                    {u.prefill_consent === "yes" && <span title="opted in to tweet seed" style={{ color: "var(--success)" }}> ✓</span>}
                    {u.prefill_consent === "no" && <span title="declined tweet seed" style={{ color: "var(--text-muted)" }}> ✗</span>}
                  </td>
                  <td style={cell} title={u.activated_at || ""}>{relTime(u.activated_at) || "—"}</td>
                  <td
                    style={cell}
                    title={u.last_seen_at
                      ? `${u.last_seen_at} UTC · ${u.last_seen_path || "no page yet"}`
                      : (u.accepted_terms_at ? "no last_seen yet — accepted terms " + u.accepted_terms_at : "never logged in")}
                  >
                    {u.last_seen_at
                      ? <>{relTime(u.last_seen_at)}{pathArea(u.last_seen_path) && <span style={{ color: "var(--text-muted)" }}> · {pathArea(u.last_seen_path)}</span>}</>
                      : u.accepted_terms_at
                        ? <span style={{ color: "var(--text-muted)" }}>terms {relTime(u.accepted_terms_at)}</span>
                        : <span style={{ color: "var(--error)" }}>never</span>}
                  </td>
                  <td style={{ ...cell, fontSize: "1em" }}>
                    <ActivityStrip strip={u.strip} />
                  </td>
                  <td style={cell}>{u.active_days}/{u.days_since_activation}</td>
                  <td style={cell}>{u.writes}</td>
                  <td style={cell}>{u.asks}</td>
                  <td style={cell}>{u.voice_minutes ? `${u.voice_minutes}m` : "—"}</td>
                  <td style={cell}>{u.imports || "—"}</td>
                  <td style={cell} title={u.latest_profile_at || ""}>{u.profile_versions_since_activation || "—"}{u.latest_profile_at ? <span style={{ color: "var(--text-muted)" }}> · {relTime(u.latest_profile_at)}</span> : null}</td>
                  <td style={cell} title={(u.artifact_views || []).map((v) => `${artifactViewLabel(v)} — last ${relTime(v.last)}`).join("\n")}>
                    {(u.artifact_views || []).length === 0 ? "—" : (
                      <>
                        {u.artifact_views.slice(0, 2).map(artifactViewLabel).join(", ")}
                        {u.artifact_views.length > 2 ? ` +${u.artifact_views.length - 2}` : ""}
                      </>
                    )}
                  </td>
                  <td style={cell}>{u.day1_return ? "✓" : "○"} / {u.day7_return ? "✓" : "○"}</td>
                  <td style={cell}>${(u.user_spend_usd || 0).toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function AdminFeedback() {
  const [items, setItems] = useState([]);
  const [filter, setFilter] = useState("new");
  const [feedbackError, setFeedbackError] = useState("");

  useEffect(() => {
    api.get("/admin/feedback")
      .then((res) => setItems(res.data.feedback || []))
      .catch(() => setFeedbackError("Failed to fetch feedback."));
  }, []);

  const updateStatus = async (id, status) => {
    try {
      await api.put(`/admin/feedback/${id}`, { status });
      setItems((prev) =>
        prev.map((f) => (f.id === id ? { ...f, status } : f)));
    } catch (err) {
      setFeedbackError("Failed to update feedback status.");
    }
  };

  const visible = filter === "all"
    ? items
    : items.filter((f) => f.status === filter);
  const countFor = (s) => items.filter((f) => f.status === s).length;

  return (
    <div>
      <div style={{ display: "flex", alignItems: "baseline", gap: "12px" }}>
        <select
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          style={{ ...adminSelectStyle, padding: "6px 10px", fontSize: "0.85rem" }}
        >
          <option value="all">All ({items.length})</option>
          {FEEDBACK_STATUSES.map((s) => (
            <option key={s} value={s}>{s} ({countFor(s)})</option>
          ))}
        </select>
      </div>
      {feedbackError && (
        <div style={{ color: "var(--error)" }}>{feedbackError}</div>
      )}
      {visible.length === 0 ? (
        <div style={{ color: "var(--text-muted)", padding: "8px 0" }}>
          Nothing here.
        </div>
      ) : (
        visible.map((f) => (
          <div key={f.id} style={{ borderTop: "1px solid var(--border)", padding: "10px 0" }}>
            <div style={{ display: "flex", gap: "10px", alignItems: "baseline" }}>
              <strong>{f.username || `user ${f.user_id}`}</strong>
              <span style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}>
                {f.category} · {f.source} ·{" "}
                {formatDate(f.created_at, { relative: false })}
              </span>
              <span style={{ flex: 1 }} />
              <select
                value={f.status}
                onChange={(e) => updateStatus(f.id, e.target.value)}
                style={{ ...adminSelectStyle, padding: "6px 10px", fontSize: "0.85rem" }}
              >
                {FEEDBACK_STATUSES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>
            <div style={{ whiteSpace: "pre-wrap", color: "var(--text-secondary)", marginTop: "4px" }}>
              {f.content}
            </div>
          </div>
        ))
      )}
    </div>
  );
}

// Compact secondary action inside a status cell (in-flight intentions line).
const smallActionStyle = {
  padding: "2px 8px",
  fontSize: "0.85em",
  borderRadius: "4px",
};

// The Users-row line for a user's latest data purge (#268) or account
// deletion (#269). An admin's request waits out the same grace period as
// the user's own (Peter, 2026-10-13), so the line says who asked.
export function purgeLabel(job) {
  if (!job) return "";
  const who = job.source === "admin" ? "an admin" : "the user";
  if (job.delete_account && job.source === "unclaimed") {
    // A pre-filled account nobody claimed within the period (#685): due
    // at once, so this shows only for the minute before the purge runs,
    // or after a failure.
    switch (job.status) {
      case "scheduled":
      case "running":
        return "Deleting: pre-filled, nobody signed in within the period";
      case "failed":
        return `Deletion of the unclaimed account failed: ${job.error || "unknown error"}`;
      default:
        return `Unclaimed account deletion: ${job.status}`;
    }
  }
  if (job.delete_account) {
    switch (job.status) {
      case "scheduled":
        return `Account deleted by ${who}, hidden until ${formatDate(job.scheduled_for)}`;
      case "running":
        return "Deleting account…";
      case "failed":
        return `Account deletion failed: ${job.error || "unknown error"}`;
      default:
        return `Account deletion: ${job.status}`;
    }
  }
  switch (job.status) {
    case "scheduled":
      // "Delete all my content" and the admin's "Purge data" hide the
      // content at once (#268, Peter 2026-10-09 and 2026-10-13) and
      // delete it on the date.
      return job.scope === "hidden"
        ? `Content hidden by ${who}, deleted on ${formatDate(job.scheduled_for)}`
        : `Data purge due ${formatDate(job.scheduled_for)}`;
    case "running":
      return "Purging data…";
    case "done":
      return `Data purged ${formatDate(job.finished_at)} (${job.source})`;
    case "failed":
      return `Data purge failed: ${job.error || "unknown error"}`;
    default:
      return `Data purge: ${job.status}`;
  }
}

// The Users tab's Status cell. Payments on (#697): "Blocked" for an
// account the admin blocked; "Held (spam)" for one the spam mark holds
// (#713: not let in, Activate lets it in); "Waiting" for a new account
// held for approval because the day's number of new accounts was reached
// (Activate lets it in); "Inactive" is then one that has not come back
// since payments went on (it is let in at its next visit).
export function statusLabel(u, letInWithoutApproval) {
  if (u.approved) return "Active";
  if (letInWithoutApproval && u.blocked) return "Blocked";
  if (letInWithoutApproval && u.held_as_spam) return "Held (spam)";
  if (letInWithoutApproval && u.waits_for_approval) return "Waiting";
  return "Inactive";
}

// INTRODUCED HEURISTIC (#697): an account made in the last NEW_ACCOUNT_DAYS
// is marked "new" in the Users tab while payments are on, where no email
// announces a sign-up any more. A week covers a weekly look at the list.
export const NEW_ACCOUNT_DAYS = 7;

export function isNewAccount(u, now = Date.now()) {
  if (!u.created_at) return false;
  const made = Date.parse(u.created_at);
  return !Number.isNaN(made) && now - made < NEW_ACCOUNT_DAYS * 86400 * 1000;
}

function AdminPanel() {
  // The account Admin -> Cohorts' timeline asked to see in Activity.
  const [activityFocus, setActivityFocus] = useState(null);
  const userCtx = useUser();
  const cohortsOn = !!userCtx?.user && "cohort" in userCtx.user;
  const tabs = [
    ...ADMIN_TABS,
    ...(userCtx?.user?.payments_enabled ? [SUBSCRIPTIONS_TAB] : []),
    ...(cohortsOn ? [COHORTS_TAB] : []),
  ];
  const { tab: tabParam } = useParams();
  const navigate = useNavigate();
  const activeTab = adminTabFromAddress(tabParam, tabs);
  // A press on a tab is a history entry of its own: Back returns to the
  // tab before.
  const openTab = (key) => {
    if (tabParam !== key) navigate(adminTabPath(key));
  };
  // Payments on (#697): nobody waits for approval, and the Users tab's
  // switch blocks and unblocks.
  const letInWithoutApproval = !!userCtx?.user?.payments_enabled;
  const [users, setUsers] = useState([]);
  const [allowedPlans, setAllowedPlans] = useState([]);
  // Start of the cache hit-rate window (ISO, from the backend) — the
  // column only counts turns since prompt caching launched.
  const [cacheSince, setCacheSince] = useState(null);
  const [error, setError] = useState("");
  const [newHandle, setNewHandle] = useState("");
  const [newHandleError, setNewHandleError] = useState("");
  const [newHandleNotice, setNewHandleNotice] = useState("");
  const [whitelisting, setWhitelisting] = useState(false);
  // Set when the archive did not have the handle: the dialog offering the
  // paid X lookup for that one whitelist.
  const [xLookupAsk, setXLookupAsk] = useState(null);
  // Build profile on a user held by the refusal backoff (#368): the
  // confirmation dialog's user, or null.
  const [buildAsk, setBuildAsk] = useState(null);
  // Infer intentions refused because the user's own version is current
  // (#412): { userId, username, mode, cancelPending, versionId, changedBy,
  // changedAt } for the confirmation dialog, or null.
  const [intentionsAsk, setIntentionsAsk] = useState(null);
  const closeIntentionsAsk = useCallback(() => setIntentionsAsk(null), []);
  // "Purge data" (#268): the user row whose dry run / confirmation is
  // open, or null.
  const [purgeAsk, setPurgeAsk] = useState(null);
  const closePurge = useCallback(() => setPurgeAsk(null), []);
  // "Delete account" (#269): the user row whose dry run / confirmation
  // is open, or null.
  const [deleteAsk, setDeleteAsk] = useState(null);
  const closeDelete = useCallback(() => setDeleteAsk(null), []);
  // A pre-fill / intentions / profile build the backend refused for this
  // account (#346): { code, message, username }. Shown as a dialog.
  const [refusal, setRefusal] = useState(null);
  // True when err is such a refusal (and the dialog now shows it).
  const showRefusal = (err, userId) => {
    const data = err.response?.data;
    if (!data || !REFUSAL_TITLES[data.code]) return false;
    const u = users.find((x) => x.id === userId);
    setRefusal({ code: data.code, message: data.error, username: u?.username });
    return true;
  };
  // Per-user spend-limit input values, keyed by user id (controlled inputs).
  const [limitEdits, setLimitEdits] = useState({});
  // Column filters: hide rows with $0 in Spent / This Month (independent).
  const [hideZeroSpent, setHideZeroSpent] = useState(false);
  // Admin-flagged spam signups are hidden by default (crossed-out eye).
  const [showSpam, setShowSpam] = useState(false);
  const [hideZeroMonth, setHideZeroMonth] = useState(false);
  // Column sort: one of Spent / This Month at a time, toggling desc <-> asc.
  const [sortColumn, setSortColumn] = useState(null); // 'spent' | 'month' | null
  const [sortDir, setSortDir] = useState("desc");

  const toggleSort = (column) => {
    if (sortColumn !== column) {
      setSortColumn(column);
      setSortDir("desc");
    } else {
      setSortDir((d) => (d === "desc" ? "asc" : "desc"));
    }
  };

  // "2026-06-25" from the ISO timestamp; the fallback only shows before
  // the first /admin/users response lands.
  const cacheSinceLabel = cacheSince ? cacheSince.slice(0, 10) : "caching launched";

  const fetchUsers = async () => {
    try {
      const response = await api.get("/admin/users");
      const fetched = response.data.users;
      setUsers(fetched);
      // Pre-fill each row's limit input with the user's effective cap.
      const edits = {};
      fetched.forEach((u) => {
        edits[u.id] = String(u.spend_limit_usd ?? "");
      });
      setLimitEdits(edits);
      if (response.data.allowed_plans) {
        setAllowedPlans(response.data.allowed_plans);
      }
      if (response.data.cache_since) {
        setCacheSince(response.data.cache_since);
      }
    } catch (err) {
      console.error(err);
      setError("Error fetching users.");
    }
  };

  useEffect(() => {
    fetchUsers();
  }, []);

  // "Email me about new signups" (#715): this admin's own setting, on by
  // default; null until the first response.
  const [signupEmail, setSignupEmail] = useState(null);
  useEffect(() => {
    api.get("/admin/signup_email")
      .then((r) => setSignupEmail(!!r.data.enabled))
      .catch((err) => console.error(err));
  }, []);
  const changeSignupEmail = async (enabled) => {
    try {
      const r = await api.put("/admin/signup_email", { enabled });
      setSignupEmail(!!r.data.enabled);
    } catch (err) {
      console.error(err);
      setError("Error saving the signup email setting.");
    }
  };

  const toggleApproved = async (userId) => {
    try {
      await api.post(`/admin/users/${userId}/toggle`);
      fetchUsers();
    } catch (err) {
      console.error(err);
      setError("Error toggling user status.");
    }
  };

  // Payments on (#697): Block / Unblock any account. Nothing of its
  // subscription is cancelled.
  const blockUser = async (userId, block) => {
    try {
      await api.post(`/admin/users/${userId}/block`, { block });
      fetchUsers();
    } catch (err) {
      console.error(err);
      setError(err.response?.data?.error || "Error blocking the account.");
    }
  };

  // Infer intentions (admin, post-pre-fill): fire the task, poll the generic
  // task-status endpoint. intent[userId] = {taskId, status, stage, result, error}
  const [intent, setIntent] = useState({});
  const patchIntent = (userId, patch) =>
    setIntent((prev) => ({ ...prev, [userId]: { ...(prev[userId] || {}), ...patch } }));

  // mode: "batch" (default, ~50% cheaper, hours) | "sync" (full price, minutes).
  // cancelPending: cancel the user's in-flight batch first, then start.
  // replace: { versionId, changedAt } of the user's version the admin
  // confirmed replacing in the dialog (#412); without it, or after the user
  // changed that version again, the backend refuses when one is current.
  const inferIntentions = async (userId, mode = "batch", cancelPending = false,
                                 replace = null) => {
    try {
      const res = await api.post(`/admin/users/${userId}/infer_intentions`, {
        mode, cancel_pending: cancelPending,
        ...(replace ? { replace_version_id: replace.versionId, replace_changed_at: replace.changedAt } : {}),
      });
      patchIntent(userId, {
        taskId: res.data.task_id, mode, status: "queued", error: null, result: null,
        cancelled: res.data.cancelled || 0,
        cancelErrors: res.data.errors || [],
      });
      if (res.data.cancelled) refreshStatuses();
    } catch (err) {
      const data = err.response?.data;
      if (data?.code === "intentions_edited") {
        const u = users.find((x) => x.id === userId);
        setIntentionsAsk({
          userId, username: u?.username, mode, cancelPending,
          versionId: data.version_id, changedBy: data.changed_by, changedAt: data.changed_at,
        });
        return;
      }
      if (showRefusal(err, userId)) return;
      patchIntent(userId, { error: err.response?.data?.error || "Error starting intentions run." });
    }
  };

  const cancelIntentions = async (userId) => {
    try {
      const res = await api.post(`/admin/users/${userId}/cancel_intentions`);
      patchIntent(userId, {
        taskId: null, status: null, result: null, mode: null,
        error: res.data.cancelled ? null : res.data.message,
        cancelled: res.data.cancelled || 0,
        cancelErrors: res.data.errors || [],
      });
      refreshStatuses();
    } catch (err) {
      patchIntent(userId, { error: err.response?.data?.error || "Error cancelling the batch." });
    }
  };

  // Re-read only the pipeline state of each row (profile chain, intentions,
  // batch flags) so the Profile column moves on its own while something is
  // in flight — without resetting the spend-limit inputs the way fetchUsers does.
  const refreshStatuses = async () => {
    try {
      const response = await api.get("/admin/users");
      const byId = {};
      response.data.users.forEach((u) => { byId[u.id] = u; });
      setUsers((prev) => prev.map((u) => {
        const fresh = byId[u.id];
        if (!fresh) return u;
        return {
          ...u,
          profile: fresh.profile,
          intentions: fresh.intentions,
          profile_batch_pending: fresh.profile_batch_pending,
          profile_force_batch: fresh.profile_force_batch,
        };
      }));
    } catch (err) {
      console.error(err);
    }
  };

  useEffect(() => {
    const active = Object.entries(intent).filter(
      ([, p]) => p.taskId && (p.status === "queued" || p.status === "running")
    );
    if (active.length === 0) return undefined;
    const timer = setInterval(async () => {
      for (const [userId, p] of active) {
        try {
          const res = await api.get(`/admin/prefill/status/${p.taskId}`);
          patchIntent(Number(userId), res.data);
          // The row's persistent state (⏳ / ✓ in the Profile column) comes
          // from the users list — pull it as soon as the task settles.
          if (res.data.status === "completed" || res.data.status === "failed") refreshStatuses();
        } catch (err) {
          patchIntent(Number(userId), { status: "failed", error: "Status check failed." });
        }
      }
    }, 2000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intent]);

  // Live Profile column: while any row has a batch in flight, re-read the
  // pipeline state every 30 s (the poller collects batches on a ~60 s beat)
  // and tick the clock the elapsed labels are computed from.
  const [now, setNow] = useState(() => Date.now());
  const anyInFlight = users.some(
    (u) => u.intentions?.state === "generating" || u.profile?.state === "generating"
  );
  useEffect(() => {
    if (!anyInFlight) return undefined;
    const timer = setInterval(() => {
      setNow(Date.now());
      refreshStatuses();
    }, 30000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anyInFlight]);

  const elapsedLabel = (iso) => {
    if (!iso) return null;
    const mins = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins} min`;
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m ? `${h} h ${m} min` : `${h} h`;
  };

  const intentLabel = (p) => {
    if (!p) return null;
    const cancelNote = p.cancelled
      ? `Batch cancelled${p.cancelErrors?.length ? ` (provider said: ${p.cancelErrors.join("; ")})` : ""}`
      : null;
    const kind = p.mode === "sync" ? "Intentions (now)" : "Intentions";
    let main = null;
    if (p.error && !p.status) main = p.error;
    else if (p.status === "queued") main = `${kind}: queued…`;
    else if (p.status === "running") main = `${kind}: ${p.stage || "running"}…`;
    else if (p.status === "failed") main = `${kind} failed: ${p.error}`;
    else if (p.status === "completed") {
      const r = p.result || {};
      if (r.stage === "batch submitted") main = "Intentions: batch submitted — the Profile column follows it from here";
      else if (r.kept_user_edit) main = `${kind} not saved: the user changed their intentions while it ran, and their version is kept ($${(r.cost_usd || 0).toFixed(2)} billed)`;
      else main = `Intentions v${r.version} saved${r.mode === "sync" ? " now" : ""} (${r.model_id}, ${(r.llm_tokens || 0).toLocaleString()} tokens, $${(r.cost_usd || 0).toFixed(2)})`;
    }
    if (!main && !cancelNote) return null;
    return [cancelNote, main].filter(Boolean).join(" · ");
  };

  const buildProfile = async (userId, force = false) => {
    try {
      const res = await api.post(`/admin/users/${userId}/build_profile`,
        force ? { force: true } : undefined);
      if (!res.data.queued) setError(res.data.message);
      fetchUsers();
    } catch (err) {
      if (showRefusal(err, userId)) return;
      console.error(err);
      setError("Error queueing profile build.");
    }
  };

  // Undo an admin's waiting "Purge data" or "Delete account" (Peter,
  // 2026-10-13): what it hid shows again. The job id guards against a
  // stale row undoing another request.
  const undoDeletion = async (u) => {
    const job = u.data_purge;
    if (!job || !job.undoable) return;
    const question = job.delete_account
      ? `Undo the deletion of the account @${u.username}? The account is shown again and can sign in.`
      : `Undo the purge of @${u.username}? Their content shows again at once.`;
    if (!window.confirm(question)) return;
    try {
      await api.post(`/admin/users/${u.id}/undo_deletion`, { job_id: job.id });
      fetchUsers();
    } catch (err) {
      setError(err.response?.data?.error || "Could not undo the deletion.");
      fetchUsers();
    }
  };

  const toggleSpam = async (userId) => {
    try {
      await api.post(`/admin/users/${userId}/toggle_spam`);
      fetchUsers();
    } catch (err) {
      console.error(err);
      setError("Error toggling spam flag.");
    }
  };

  const updateEmail = async (userId, currentEmail) => {
    const newEmail = prompt("Enter new email:", currentEmail || "");
    if (newEmail === null) return; // cancelled
    try {
      await api.put(`/admin/users/${userId}/update_email`, { email: newEmail });
      fetchUsers();
    } catch (err) {
      console.error(err);
      // The server says why: an account someone has signed in to, an
      // address another account holds, an address that is not valid.
      setError(err.response?.data?.error || "Error updating email.");
    }
  };

  const updatePlan = async (userId, newPlan) => {
    try {
      await api.put(`/admin/users/${userId}/update_plan`, { plan: newPlan });
      fetchUsers();
    } catch (err) {
      console.error(err);
      setError("Error updating plan.");
    }
  };

  // Auto-save the limit input on Enter / Cmd|Ctrl+Enter / blur — but only when
  // the value actually changed from the user's last-saved limit. Invalid input
  // reverts to the saved value. Block/unblock feedback shows via the row's
  // red-cross icon after the refresh (no modal — keeps auto-save seamless).
  const maybeSaveLimit = (userId) => {
    const user = users.find((u) => u.id === userId);
    if (!user) return;
    const raw = limitEdits[userId];
    const original = user.spend_limit_usd ?? null;
    const parsed = parseFloat(raw);
    if (raw === undefined || raw === "" || isNaN(parsed) || parsed < 0) {
      // Revert the input to the last saved value.
      setLimitEdits((prev) => ({ ...prev, [userId]: String(original ?? "") }));
      return;
    }
    if (parsed === original) return; // unchanged — nothing to save
    saveSpendLimit(userId, parsed);
  };

  const saveSpendLimit = async (userId, value) => {
    try {
      await api.put(`/admin/users/${userId}/update_spend_limit`, {
        limit_usd: value,
      });
      setError("");
      fetchUsers(); // refreshes the row (incl. the blocked icon)
    } catch (err) {
      console.error(err);
      setError(err.response?.data?.error || "Error updating spend limit.");
    }
  };

  // Forgive the overflow of earlier months counted this month (#594). The
  // carry is not kept anywhere else, so ask first.
  const clearCarry = async (u) => {
    const amount = (u.spend_carried_usd || 0).toFixed(2);
    if (!window.confirm(
      `Clear the $${amount} carried into this month for @${u.username}? `
      + "Only this month's own spending will count toward their limit.")) return;
    try {
      await api.post(`/admin/users/${u.id}/clear_spend_carry`);
      setError("");
      fetchUsers(); // refreshes the row (incl. the blocked icon)
    } catch (err) {
      console.error(err);
      setError(err.response?.data?.error || "Error clearing the carry.");
    }
  };

  const activateAndWelcome = async (userId) => {
    try {
      const response = await api.post(`/admin/users/${userId}/activate_and_welcome`);
      const msg = response.data.email_sent
        ? "User approved and welcome email sent!"
        : "User approved but email failed to send.";
      alert(msg);
      fetchUsers();
    } catch (err) {
      console.error(err);
      setError(err.response?.data?.error || "Error activating user.");
    }
  };

  // Community Archive pre-fill (admin cold-start bootstrap): per-row inline
  // form -> POST /admin/users/:id/prefill -> poll /admin/prefill/status.
  // prefill[userId] = { open, handle, includeReplies, taskId, status, done,
  //                     total, stage, result, error }
  const [prefill, setPrefill] = useState({});
  const patchPrefill = (userId, patch) =>
    setPrefill((prev) => ({ ...prev, [userId]: { ...(prev[userId] || {}), ...patch } }));

  // source: "ca" (Community Archive, free) | "x" (X API, paid, ≤3,200 posts)
  const openPrefill = (u, source = "ca") =>
    patchPrefill(u.id, {
      open: true, source, handle: u.username || "", includeReplies: true,
      maxTweets: "", check: null, status: null, result: null, error: null,
    });

  const checkPrefill = async (userId) => {
    const form = prefill[userId] || {};
    patchPrefill(userId, { checking: true, check: null, error: null });
    try {
      const res = form.source === "x"
        ? await api.get("/admin/prefill/x/check", {
          params: { handle: form.handle, user_id: userId, max_tweets: form.maxTweets || undefined },
        })
        : await api.get("/admin/prefill/check", {
          params: { handle: form.handle, user_id: userId },
        });
      const patch = { checking: false, check: res.data };
      // Default the X max input to what the timeline can actually serve.
      if (form.source === "x" && !form.maxTweets) patch.maxTweets = String(res.data.fetchable || "");
      patchPrefill(userId, patch);
    } catch (err) {
      patchPrefill(userId, {
        checking: false,
        check: null,
        error: err.response?.data?.error || "Check failed.",
      });
    }
  };

  const xCheckLabel = (c) => {
    const n = (v) => (v == null ? "?" : v.toLocaleString());
    const parts = [`${n(c.tweet_count)} tweets on X`];
    if (c.protected) parts.push("PROTECTED — timeline not readable");
    else parts.push(`fetch up to ${n(c.fetchable)} posts incl. retweets (cap ${n(c.timeline_cap)}) ≈ $${(c.est_cost_usd || 0).toFixed(2)}`);
    if (c.already_imported) parts.push(`${n(c.already_imported)} already imported`);
    return parts.join(" · ");
  };

  const checkLabel = (c) => {
    if (!c) return null;
    if (c.timeline_cap != null) return xCheckLabel(c);
    const n = (v) => (v == null ? "?" : v.toLocaleString());
    const parts = [`${n(c.archived)} archived`];
    if (c.retweets != null) parts.push(`${n(c.retweets)} RT`);
    if (c.replies != null) parts.push(`${n(c.replies)} replies`);
    if (c.originals != null) parts.push(`${n(c.originals)} originals`);
    if (c.est_tokens != null) {
      const below = c.est_tokens < (c.profile_threshold_tokens || 5000);
      parts.push(`~${n(c.est_tokens)} tokens${below ? " — below profile threshold" : ""}`);
    }
    parts.push(`account reports ${n(c.account_num_tweets)}`);
    parts.push(c.ingestion === "twitter_import" ? "extension-ingested (partial, grows)" : `via ${c.ingestion || "archive"}`);
    parts.push(`import via ${c.import_source}`);
    if (c.already_imported) parts.push(`${n(c.already_imported)} already imported`);
    return parts.join(" · ");
  };

  const startPrefill = async (userId) => {
    const form = prefill[userId] || {};
    try {
      const res = form.source === "x"
        ? await api.post(`/admin/users/${userId}/prefill-x`, {
          handle: form.handle,
          max_tweets: form.maxTweets ? Number(form.maxTweets) : undefined,
          include_replies: form.includeReplies !== false,
        })
        : await api.post(`/admin/users/${userId}/prefill`, {
          handle: form.handle,
          include_replies: form.includeReplies !== false,
        });
      patchPrefill(userId, { taskId: res.data.task_id, status: "queued", error: null, result: null });
    } catch (err) {
      if (showRefusal(err, userId)) return;
      patchPrefill(userId, { error: err.response?.data?.error || "Error starting pre-fill." });
    }
  };

  useEffect(() => {
    const active = Object.entries(prefill).filter(
      ([, p]) => p.taskId && (p.status === "queued" || p.status === "running")
    );
    if (active.length === 0) return undefined;
    const timer = setInterval(async () => {
      for (const [userId, p] of active) {
        try {
          const res = await api.get(`/admin/prefill/status/${p.taskId}`);
          patchPrefill(Number(userId), res.data);
          if (res.data.status === "completed") fetchUsers();
        } catch (err) {
          patchPrefill(Number(userId), { status: "failed", error: "Status check failed." });
        }
      }
    }, 2000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefill]);

  const prefillLabel = (p) => {
    if (!p || !p.status) return null;
    if (p.status === "queued") return "Queued…";
    if (p.status === "running") {
      const n = (p.done || 0).toLocaleString();
      const t = p.total ? ` / ${p.total.toLocaleString()}` : "";
      if ((p.stage || "").startsWith("downloading")) {
        // Nightly parquet snapshot (~1 GB, once per export); done/total in MB.
        const file = p.stage.replace("downloading", "").trim();
        return `Downloading snapshot${file ? ` ${file}` : ""} ${n}${t} MB`;
      }
      return `${p.stage === "importing" ? "Importing" : "Fetching"} ${n}${t}`;
    }
    if (p.status === "completed") {
      const r = p.result || {};
      // The seeder's own verdict on the account after the import (not a
      // token comparison done here): queued, or under the next ladder step.
      const queuedNote = r.profile_batch_queued
        ? " — batch profile queued"
        : ` — not queued: under the ${r.profile_threshold_tokens ? r.profile_threshold_tokens.toLocaleString() + "-token" : "next"} profile step`;
      // Whether the account got the handle's X id (the owner's X login finds
      // it by that id), or why not — shown for both pre-fill sources, so a
      // refused or changed stamp is seen before the account is approved.
      const idNote = r.x_id_stamped ? `; X id ${r.x_id} attached` : r.x_id_note ? `; ${r.x_id_note}` : "";
      if (r.source === "x-api") {
        return `${r.partial ? "PARTIAL" : "Done"}: ${(r.created || 0).toLocaleString()} nodes from ${(r.fetched || 0).toLocaleString()} posts via X` +
          `${r.partial ? ` (stopped: ${r.fetch_error})` : ""}` +
          ` (≈ $${(r.est_cost_usd || 0).toFixed(2)})` +
          `${r.retweets_skipped ? `, ${r.retweets_skipped.toLocaleString()} retweets skipped` : ""}` +
          `${r.skipped ? `, ${r.skipped} already imported` : ""}` +
          `${r.imported_tokens != null ? `, ~${r.imported_tokens.toLocaleString()} tokens` : ""}` +
          queuedNote + idNote;
      }
      const archived = r.archived != null ? ` of ${r.archived.toLocaleString()} archived` : "";
      const rts = r.retweets_skipped ? `, ${r.retweets_skipped.toLocaleString()} retweets skipped` : "";
      const reported = r.account_num_tweets != null && r.account_num_tweets !== r.archived
        ? `; account reports ${r.account_num_tweets.toLocaleString()} tweets`
        : "";
      // With an API key (#712): the latest export first, then the newer
      // tweets through the API, and how many requests that took.
      const n = (v) => (v || 0).toLocaleString();
      const sourceNote = r.source === "parquet" ? " (snapshot)"
        : r.source === "export" ? ` (${n(r.from_export)} from the export only)`
          : r.source === "export+api-v1"
            ? ` (${n(r.from_export)} from the export${r.export_id ? "" : ": none available"}, ` +
              `${n(r.from_api)} newer via the API in ${n(r.api_requests)} requests)`
            : "";
      return `Done: ${(r.created || 0).toLocaleString()} nodes${archived} from @${r.handle}` +
        `${sourceNote}${rts}${reported}` +
        `${r.skipped ? `, ${r.skipped} already imported` : ""}` +
        `${r.imported_tokens != null ? `, ~${r.imported_tokens.toLocaleString()} tokens` : ""}` +
        queuedNote + idNote;
    }
    if (p.status === "failed") return `Failed: ${p.error}`;
    return null;
  };

  const submitWhitelist = async (handle, xLookup) => {
    if (whitelisting) return; // one request at a time: a double click must not whitelist twice
    setWhitelisting(true);
    try {
      const res = await api.post("/admin/whitelist", { handle, x_lookup: xLookup });
      const u = res.data?.user || {};
      const m = res.data?.matched || {};
      const source = {
        "community-archive": "Community Archive",
        "x-api": "X API (paid lookup)",
      }[res.data?.source] || res.data?.source;
      const who = m.display_name ? `@${m.username} “${m.display_name}”` : `@${m.username}`;
      setNewHandle("");
      setNewHandleError("");
      setNewHandleNotice(
        `Whitelisted @${u.username} as ${who}, X id ${u.twitter_id} (${source}); `
        + (u.approved
          // Payments on (#697): whitelisting is the approval.
          ? "ready at their first sign-in, at the trial step."
          : "unapproved until you approve them.")
      );
      fetchUsers();
    } catch (err) {
      console.error(err);
      setNewHandleNotice("");
      const data = err.response?.data || {};
      // The archive does not have the handle (or could not be asked): the
      // only other source of its X id is a paid X read — ask, don't assume.
      if (!xLookup && (data.reason === "not-in-archive" || data.reason === "archive-error")) {
        setNewHandleError("");
        setXLookupAsk({ handle, message: data.error, costUsd: data.x_lookup_cost_usd });
      } else {
        setNewHandleError(data.error || "Error whitelisting user.");
      }
    } finally {
      setWhitelisting(false);
    }
  };

  const handleWhitelistUser = () => {
    const handle = newHandle.trim().replace(/^@/, "");
    if (!handle) {
      setNewHandleError("Handle is required.");
      return;
    }
    submitWhitelist(handle, false);
  };

  let displayedUsers = users
    .filter((u) => showSpam || !u.spam)
    .filter((u) => !hideZeroSpent || (u.total_spending_usd || 0) > 0)
    .filter((u) => !hideZeroMonth || (u.current_month_spending_usd || 0) > 0);
  if (sortColumn) {
    const key =
      sortColumn === "spent"
        ? "total_spending_usd"
        : "current_month_spending_usd";
    displayedUsers = [...displayedUsers].sort((a, b) => {
      const av = a[key] || 0;
      const bv = b[key] || 0;
      return sortDir === "desc" ? bv - av : av - bv;
    });
  }

  return (
    <div style={{ padding: "20px" }}>
      <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", marginBottom: "20px" }}>
        {tabs.map((t) => (
          <button
            key={t.key}
            onClick={() => { setActivityFocus(null); openTab(t.key); }}
            style={adminBubbleStyle(activeTab === t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <h1 style={{
        fontFamily: "var(--serif)", fontSize: "2rem", fontWeight: 300,
        color: "var(--text-primary)", margin: "0 0 20px",
      }}>
        {tabs.find((t) => t.key === activeTab).label}
      </h1>

      {activeTab === "polls" && <AdminPolls />}
      {activeTab === "activity" && <AdminActivity key={activityFocus || ""} focus={activityFocus} />}
      {activeTab === "feedback" && <AdminFeedback />}
      {activeTab === "subscriptions" && <AdminSubscriptions />}
      {activeTab === "cohorts" && (
        <Suspense fallback={<div style={{ color: "var(--text-muted)" }}>Loading…</div>}>
          <AdminCohorts onShowActivity={(username) => {
            setActivityFocus(username);
            openTab("activity");
          }} />
        </Suspense>
      )}

      {activeTab === "users" && (<>
      {/* Whitelist New User Section */}
      <div style={{ marginBottom: "20px", padding: "10px", border: "1px solid var(--border)" }}>
        <h2>Whitelist a New User</h2>
        <input
          type="text"
          value={newHandle}
          onChange={(e) => setNewHandle(e.target.value)}
          placeholder="Enter user handle"
          style={{ padding: "8px", marginRight: "10px" }}
        />
        <button onClick={handleWhitelistUser} disabled={whitelisting}>
          {whitelisting ? "Whitelisting…" : "Whitelist User"}
        </button>
        {newHandleError && <div style={{ color: "var(--error)" }}>{newHandleError}</div>}
        {newHandleNotice && <div style={{ color: "var(--text-secondary)" }}>{newHandleNotice}</div>}
      </div>
      <AdminPrefillBundles onLoaded={fetchUsers} />
      <AdminUnclaimedAccounts />
      <XLookupConfirmDialog
        open={!!xLookupAsk}
        handle={xLookupAsk?.handle}
        message={xLookupAsk?.message}
        costUsd={xLookupAsk?.costUsd}
        onClose={() => setXLookupAsk(null)}
        onConfirm={() => {
          const ask = xLookupAsk;
          setXLookupAsk(null);
          submitWhitelist(ask.handle, true);
        }}
      />
      <ProfileBuildConfirmDialog
        open={!!buildAsk}
        username={buildAsk?.username}
        backoff={buildAsk?.profile_backoff}
        onClose={() => setBuildAsk(null)}
        onConfirm={() => {
          const ask = buildAsk;
          setBuildAsk(null);
          buildProfile(ask.id, true);
        }}
      />
      <IntentionsReplaceDialog
        ask={intentionsAsk}
        onClose={closeIntentionsAsk}
        onConfirm={() => {
          const ask = intentionsAsk;
          setIntentionsAsk(null);
          inferIntentions(ask.userId, ask.mode, ask.cancelPending,
            { versionId: ask.versionId, changedAt: ask.changedAt });
        }}
      />
      <AdminRefusalDialog refusal={refusal} onClose={() => setRefusal(null)} />
      <PurgeDataDialog user={purgeAsk} onClose={closePurge} onStarted={() => fetchUsers()} />
      <AdminDeleteAccountDialog user={deleteAsk} onClose={closeDelete} onStarted={() => fetchUsers()} />

      {error && <div style={{ color: "var(--error)" }}>{error}</div>}
      {signupEmail !== null && (
        <div style={{ margin: "8px 0", color: "var(--text-primary)" }}>
          <Switch checked={signupEmail} onChange={(on) => changeSignupEmail(on)}>
            Email me about new signups
          </Switch>
        </div>
      )}
      <table style={{ width: "100%", borderCollapse: "collapse", color: "var(--text-primary)" }}>
        <thead>
          <tr>
            <th style={{ border: "1px solid var(--border)", padding: "8px" }}>ID</th>
            <th style={{ border: "1px solid var(--border)", padding: "8px", whiteSpace: "nowrap" }}>
              Username
              <button
                type="button"
                onClick={() => setShowSpam((v) => !v)}
                title={showSpam ? "Showing spam accounts — click to hide" : "Spam accounts hidden — click to show"}
                aria-label={showSpam ? "Hide spam accounts" : "Show spam accounts"}
                style={{
                  marginLeft: "6px", padding: 0, background: "none", border: "none",
                  cursor: "pointer", verticalAlign: "middle", fontSize: "0.9em",
                  color: showSpam ? "var(--accent)" : "var(--text-muted)",
                }}
              >
                {showSpam ? <FaEye /> : <FaEyeSlash />}
              </button>
            </th>
            <th style={{ border: "1px solid var(--border)", padding: "8px" }}>Approved</th>
            <th style={{ border: "1px solid var(--border)", padding: "8px" }}>Plan</th>
            <th style={{ border: "1px solid var(--border)", padding: "8px" }}>Email</th>
            <th style={{ border: "1px solid var(--border)", padding: "8px", width: "110px", whiteSpace: "nowrap" }}>
              Spent
              <ZeroFilterToggle
                active={hideZeroSpent}
                onToggle={() => setHideZeroSpent((v) => !v)}
                label="Spent"
              />
              <SortToggle
                dir={sortColumn === "spent" ? sortDir : null}
                onToggle={() => toggleSort("spent")}
                label="Spent"
              />
            </th>
            <th style={{ border: "1px solid var(--border)", padding: "8px", width: "140px", whiteSpace: "nowrap" }}>
              This Month
              <ZeroFilterToggle
                active={hideZeroMonth}
                onToggle={() => setHideZeroMonth((v) => !v)}
                label="This Month"
              />
              <SortToggle
                dir={sortColumn === "month" ? sortDir : null}
                onToggle={() => toggleSort("month")}
                label="This Month"
              />
            </th>
            <th
              style={{ border: "1px solid var(--border)", padding: "8px", width: "90px", whiteSpace: "nowrap" }}
              title="Spending above the limit in earlier months, counted toward this month's limit (#594). This Month shows only this month's own spending. A limit of 0 clears it."
            >
              Carried
            </th>
            <th style={{ border: "1px solid var(--border)", padding: "8px", width: "85px", whiteSpace: "nowrap" }}>Limit ($)</th>
            <th
              style={{ border: "1px solid var(--border)", padding: "8px", width: "150px", whiteSpace: "nowrap" }}
              title="Pre-fill status: profile chain (✓ = at rest, ⏳ = batch in flight / rebuild requested), intentions runs, seed source, and tweet-seed consent."
            >
              Pre-fill
            </th>
            <th
              style={{ border: "1px solid var(--border)", padding: "8px", width: "85px", whiteSpace: "nowrap" }}
              title={`Prompt-cache hit-rate over conversation turns since ${cacheSinceLabel} (when prompt caching launched): input tokens served from cache ÷ total prompt input. Covers both Anthropic and OpenAI caching.`}
            >
              Cache
            </th>
            <th style={{ border: "1px solid var(--border)", padding: "8px" }}>Actions</th>
          </tr>
        </thead>
        <tbody>
          {displayedUsers.map((u) => (
            <tr key={u.id}>
              <td style={{ border: "1px solid var(--border)", padding: "8px" }}>{u.id}</td>
              <td style={{ border: "1px solid var(--border)", padding: "8px" }}>
                {u.username}
                {letInWithoutApproval && isNewAccount(u) && (
                  <span style={{ marginLeft: "6px", fontSize: "0.75em", color: "var(--accent)" }}
                        title={`Made in the last ${NEW_ACCOUNT_DAYS} days`}>new</span>
                )}
                {u.spam && (
                  <span style={{ marginLeft: "6px", fontSize: "0.75em", color: "var(--error)" }} title="Flagged as spam">spam</span>
                )}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px" }}>
                {statusLabel(u, letInWithoutApproval)}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px" }}>
                <select
                  value={u.plan || "free"}
                  onChange={(e) => updatePlan(u.id, e.target.value)}
                  style={{ ...adminSelectStyle,
                           padding: "6px 10px", fontSize: "0.85rem" }}
                >
                  {allowedPlans.map((p) => (
                    <option key={p} value={p}>{p}</option>
                  ))}
                </select>
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px" }}>
                {u.email || "None"}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px", width: "110px" }}>
                ${(u.total_spending_usd || 0).toFixed(2)}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px", width: "140px", whiteSpace: "nowrap" }}>
                ${(u.current_month_spending_usd || 0).toFixed(2)}
                {u.spend_period_start && (
                  <span
                    title={`Counted against the limit in the paid period since ${new Date(u.spend_period_start).toLocaleDateString()}`}
                    style={{ color: "var(--text-muted)", marginLeft: "6px", fontSize: "0.85em" }}
                  >
                    (period ${(u.spend_period_usd || 0).toFixed(2)})
                  </span>
                )}
                {u.spend_blocked && (
                  <FaTimesCircle
                    title="Blocked this month"
                    aria-label="Blocked this month"
                    style={{ color: "var(--error)", marginLeft: "6px", verticalAlign: "middle" }}
                  />
                )}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px", width: "90px", whiteSpace: "nowrap" }}>
                {(u.spend_carried_usd || 0) > 0 ? (
                  <>
                    ${u.spend_carried_usd.toFixed(2)}
                    <button
                      type="button"
                      onClick={() => clearCarry(u)}
                      title="Clear the carry: only this month's own spending counts toward the limit"
                      aria-label={`Clear the carry of ${u.username}`}
                      style={{
                        marginLeft: "6px", padding: 0, background: "none", border: "none",
                        cursor: "pointer", verticalAlign: "middle", fontSize: "0.85em",
                        color: "var(--text-muted)",
                      }}
                    >
                      clear
                    </button>
                  </>
                ) : (
                  <span style={{ color: "var(--text-muted)" }}>—</span>
                )}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px", width: "85px" }}>
                <input
                  type="number"
                  min="0"
                  step="1"
                  value={limitEdits[u.id] ?? ""}
                  onChange={(e) =>
                    setLimitEdits((prev) => ({ ...prev, [u.id]: e.target.value }))
                  }
                  onKeyDown={(e) => {
                    // Enter and Cmd/Ctrl+Enter both fire with key === "Enter".
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                  onBlur={() => maybeSaveLimit(u.id)}
                  style={{ width: "48px", padding: "8px 4px", boxSizing: "border-box" }}
                  title={
                    u.spend_limit_is_override
                      ? "Custom per-user limit"
                      : "Inherited from the global default"
                  }
                />
              </td>
              <td
                style={{ border: "1px solid var(--border)", padding: "8px", width: "150px", whiteSpace: "nowrap", fontSize: "0.9em" }}
                title={
                  u.profile?.last_created_at
                    ? `Latest version: ${u.profile.last_generation_type} at ${formatDateTime(u.profile.last_created_at)}`
                    : "No profile yet"
                }
              >
                {u.profile?.state === "complete" && (
                  <span style={{ color: "var(--success)" }}>
                    ✓ profile v{u.profile.versions}
                  </span>
                )}
                {u.profile?.state === "generating" && u.profile.seed_error && (
                  <span
                    style={{ color: "var(--error)" }}
                    title={`The seeder reached this account but could not build its batch request: ${u.profile.seed_error}. Fix the cause, then Build profile (an Inactive account is not retried by the hourly seeder).`}
                  >
                    ✗ seed failed{u.profile.versions ? ` (${u.profile.versions} so far)` : ""}
                  </span>
                )}
                {u.profile?.state === "generating" && !u.profile.seed_error && u.profile.waiting === "inactive" && (
                  <span
                    style={{ color: "var(--text-muted)" }}
                    title="A profile build is requested, nothing is in flight, and the account is Inactive: the hourly seeder only walks approved accounts. Activate it, or Build profile, which seeds immediately regardless of status."
                  >
                    ⏸ waiting: inactive{u.profile.versions ? ` (${u.profile.versions} so far)` : ""}
                  </span>
                )}
                {u.profile?.state === "generating" && !u.profile.seed_error && u.profile.waiting !== "inactive" && (
                  <span
                    style={{ color: u.profile.incomplete || u.profile.batch_attempts ? "var(--error)" : "var(--warning)" }}
                    title={u.profile.incomplete ? "Data remains after the latest version's cutoff and no batch job is in flight — the last chunk failed; the hourly seeder retries" : undefined}
                  >
                    ⏳ {u.profile.incomplete ? "stuck" : "profile"}{u.profile.versions ? ` (${u.profile.versions} so far)` : ""}{u.profile.batch_attempts ? ` · ${u.profile.batch_attempts} failed` : ""}
                  </span>
                )}
                {(!u.profile || u.profile.state === "none") && (
                  <span style={{ color: "var(--text-muted)" }}>—</span>
                )}
                {u.profile_backoff && u.profile_backoff.state === "blocked" && (
                  <div
                    style={{ color: "var(--error)" }}
                    title="The provider's content-policy filter blocked a profile request for this user, so the profile job is stopped: the hourly seeder, imports and saved versions do not start it again. Only Build profile (after confirming) lifts the stop and sends it again."
                  >
                    ⛔ stopped: provider policy block ({u.profile_backoff.code})
                  </div>
                )}
                {u.profile_backoff && u.profile_backoff.state !== "blocked" && (
                  <div
                    style={{ color: u.profile_backoff.state === "stopped" ? "var(--error)" : "var(--warning)" }}
                    title={u.profile_backoff.state === "stopped"
                      ? "The model's output was cut off or refused twice in a row, so the profile job is stopped for this user: the hourly seeder skips it. An import that triggers a rebuild, a saved version, or Build profile (after confirming) starts it again."
                      : `The model's output was cut off or refused once; the next automatic try is after ${formatDateTime(u.profile_backoff.until)}. A second one stops the profile job.`}
                  >
                    {u.profile_backoff.state === "stopped" ? "⛔ stopped: output cut off or refused" : "⏸ retry after cut-off or refusal"}
                  </div>
                )}
                {u.intentions && u.intentions.state === "generating" && (
                  <div style={{ color: "var(--warning)" }}
                       title={`Intentions batch ${u.intentions.batch?.batch_id || ""} submitted ${u.intentions.batch?.submitted_at || ""} — persisted, survives restarts; the poller collects it on a ~60 s beat, the provider's SLA is 24 h`}>
                    ⏳ intentions batch{u.intentions.batch?.resubmitted ? " (resubmitted)" : ""}
                    {u.intentions.batch?.submitted_at ? ` · ${elapsedLabel(u.intentions.batch.submitted_at)}` : ""}
                    {u.intentions.versions ? ` · v${u.intentions.versions} so far` : ""}
                    <div style={{ display: "flex", gap: "4px", marginTop: "3px" }}>
                      <button
                        onClick={() => cancelIntentions(u.id)}
                        disabled={["queued", "running"].includes(intent[u.id]?.status)}
                        style={smallActionStyle}
                        title="Cancel the in-flight batch (provider-side, best effort — an item already being processed may still bill) and forget it here"
                      >
                        Cancel batch
                      </button>
                      <button
                        onClick={() => inferIntentions(u.id, "sync", true)}
                        disabled={["queued", "running"].includes(intent[u.id]?.status)}
                        style={{ ...smallActionStyle, color: "var(--accent)", borderColor: "var(--accent)" }}
                        title="Cancel the in-flight batch, then run the same inference synchronously: full price instead of the batch discount, saved within minutes"
                      >
                        Cancel, run now
                      </button>
                    </div>
                  </div>
                )}
                {u.intentions && u.intentions.state !== "generating" && (
                  <div style={{ color: u.intentions.state === "failed" ? "var(--error)" : "var(--text-muted)" }}
                       title={u.intentions.state === "failed"
                         ? "The last intentions run gave up (batch failed twice, or the output was cut off before any text) — check the worker log, then re-run (batch or now)"
                         : u.intentions.state === "kept"
                           ? "The last intentions run was not saved: the user changed their intentions while it ran, and their version is the current one. Its cost is logged."
                           : u.intentions.last_created_at ? `latest intentions version ${u.intentions.last_created_at}` : undefined}>
                    {u.intentions.state === "failed"
                      ? <>✗ intentions failed</>
                      : <>✓ intentions v{u.intentions.versions}{u.intentions.state === "kept" ? " · the user's version kept" : ""}</>}
                  </div>
                )}
                {u.prefilled_handle && (
                  <div style={{ color: "var(--text-muted)", fontSize: "0.85em" }}>
                    pre-filled @{u.prefilled_handle}
                  </div>
                )}
                {u.prefill_consent && (
                  <div
                    style={{ color: u.prefill_consent === "yes" ? "var(--success)" : "var(--text-muted)", fontSize: "0.85em" }}
                    title={u.prefill_consent_at ? `answered ${formatDateTime(u.prefill_consent_at)}` : undefined}
                  >
                    {u.prefill_consent === "yes" ? "✓ opted in to tweet seed" : "✗ declined tweet seed"}
                  </div>
                )}
              </td>
              <td
                style={{ border: "1px solid var(--border)", padding: "8px", width: "85px", whiteSpace: "nowrap" }}
                title={
                  u.cache_hit_rate == null
                    ? `No conversation prompt input since ${cacheSinceLabel}`
                    : `${(u.cache_served_tokens || 0).toLocaleString()} of ${(u.cache_input_tokens || 0).toLocaleString()} prompt-input tokens served from cache since ${cacheSinceLabel}`
                }
              >
                {u.cache_hit_rate == null
                  ? "—"
                  : `${(u.cache_hit_rate * 100).toFixed(0)}%`}
              </td>
              <td style={{ border: "1px solid var(--border)", padding: "8px" }}>
                {letInWithoutApproval ? (
                  // Payments on (#697): nobody waits for approval. Block /
                  // Unblock on any account; one never approved also keeps
                  // Activate, which approves it by hand as before.
                  <>
                    <button onClick={() => blockUser(u.id, !u.blocked)}>
                      {u.blocked ? "Unblock" : "Block"}
                    </button>
                    {!u.approved && !u.blocked && (
                      <>
                        {u.email && (
                          <>
                            {" "}
                            <button onClick={() => activateAndWelcome(u.id)}>
                              Activate &amp; Welcome
                            </button>
                          </>
                        )}
                        {" "}
                        <button onClick={() => toggleApproved(u.id)}>
                          Activate
                        </button>
                      </>
                    )}
                  </>
                ) : !u.approved && u.email ? (
                  <>
                    <button onClick={() => activateAndWelcome(u.id)}>
                      Activate &amp; Welcome
                    </button>{" "}
                    <button onClick={() => toggleApproved(u.id)}>
                      Activate
                    </button>
                  </>
                ) : (
                  <button onClick={() => toggleApproved(u.id)}>
                    {u.approved ? "Deactivate" : "Activate"}
                  </button>
                )}{" "}
                <button onClick={() => updateEmail(u.id, u.email)}>
                  Update Email
                </button>{" "}
                <button
                  onClick={() => openPrefill(u, "ca")}
                  title="Import this account's public tweets from the Community Archive and queue a batch profile build"
                >
                  Pre-fill from CA
                </button>{" "}
                <button
                  onClick={() => openPrefill(u, "x")}
                  title="Paid: pull the account's most recent posts from the X API (~$0.005/post incl. retweets, ≤3,200; retweets are dropped on import) and queue a batch profile build"
                >
                  Pre-fill from X
                </button>{" "}
                <button
                  onClick={() => (u.profile_backoff ? setBuildAsk(u) : buildProfile(u.id))}
                  disabled={u.profile_batch_pending}
                  title="Force a from-scratch batch profile build now, ignoring the token gate (for small corpora you want profiled anyway)"
                >
                  Build profile
                </button>{" "}
                <span style={{ display: "inline-flex", verticalAlign: "middle" }}>
                  <button
                    onClick={() => inferIntentions(u.id, "batch")}
                    disabled={["queued", "running"].includes(intent[u.id]?.status) || u.intentions?.state === "generating"}
                    style={{ borderTopRightRadius: 0, borderBottomRightRadius: 0 }}
                    title={u.intentions?.state === "generating"
                      ? "A batch is already in flight — cancel it in the Profile column first"
                      : "Generate the Intentions artifact from this account's public tweets via the Batch API: ~50% cheaper, but it can sit for hours (24 h SLA). Progress shows in the Profile column."}
                  >
                    Infer intentions
                  </button>
                  <button
                    onClick={() => inferIntentions(u.id, "sync")}
                    disabled={["queued", "running"].includes(intent[u.id]?.status) || u.intentions?.state === "generating"}
                    style={{ borderTopLeftRadius: 0, borderBottomLeftRadius: 0, borderLeft: 0, color: "var(--accent)" }}
                    title={u.intentions?.state === "generating"
                      ? "A batch is already in flight — use “Cancel, run now” in the Profile column"
                      : "Same inference, run synchronously right now: full price instead of the batch discount, saved within minutes. For when the person is waiting."}
                  >
                    Run now
                  </button>
                </span>{" "}
                <button
                  onClick={() => toggleSpam(u.id)}
                  title={u.spam
                    ? "Unmark as spam"
                    : letInWithoutApproval
                      // Payments on (#713): the mark also holds the account.
                      ? "Mark as spam: hides the row behind the eye toggle, and an account you did not approve by hand is not active from now on, until you Activate it or unmark it"
                      : "Mark as spam (hides the row behind the eye toggle; does not deactivate)"}
                  style={u.spam ? { color: "var(--error)" } : undefined}
                >
                  {u.spam ? "Not spam" : "Spam"}
                </button>{" "}
                <button
                  onClick={() => setPurgeAsk(u)}
                  disabled={u.data_purge?.status === "running"}
                  title={'Hide all of this user\'s content now and delete it after the grace period, like their own "Delete all my content" (dry run first). The account stays.'}
                  style={{ color: "var(--error)" }}
                >
                  Purge data
                </button>{" "}
                <button
                  onClick={() => setDeleteAsk(u)}
                  disabled={u.data_purge?.status === "running"}
                  title="Delete this account and all its data, like the user's own account deletion: hidden now, deleted after the grace period (dry run first)."
                  style={{ color: "var(--error)" }}
                >
                  Delete account
                </button>
                {u.data_purge && (
                  <div style={{ marginTop: "4px", fontSize: "0.85em", color: u.data_purge.status === "failed" ? "var(--error)" : "var(--text-secondary)" }}>
                    {purgeLabel(u.data_purge)}
                    {u.data_purge.undoable && (
                      <>
                        {" "}
                        <button
                          onClick={() => undoDeletion(u)}
                          style={smallActionStyle}
                          title={u.data_purge.delete_account
                            ? "Show the account again, as the user's own restore does"
                            : "Show the content again, as the user's own restore does"}
                        >
                          Undo
                        </button>
                      </>
                    )}
                  </div>
                )}
                {(intentLabel(intent[u.id])) && (
                  <div style={{ marginTop: "4px", fontSize: "0.85em", color: intent[u.id]?.status === "failed" || (intent[u.id]?.error && !intent[u.id]?.status) ? "var(--error)" : "var(--text-secondary)" }}>
                    {intentLabel(intent[u.id])}
                  </div>
                )}
                {prefill[u.id]?.open && (
                  <div style={{ marginTop: "6px", display: "flex", gap: "6px", alignItems: "center", flexWrap: "wrap" }}>
                    <input
                      type="text"
                      value={prefill[u.id].handle || ""}
                      placeholder={prefill[u.id].source === "x" ? "X handle" : "CA handle"}
                      onChange={(e) => patchPrefill(u.id, { handle: e.target.value, check: null })}
                      onKeyDown={(e) => { if (e.key === "Enter") startPrefill(u.id); }}
                      style={{ width: "140px", padding: "4px" }}
                      disabled={["queued", "running"].includes(prefill[u.id].status)}
                    />
                    {prefill[u.id].source === "x" && (
                      <input
                        type="number"
                        min="1"
                        max={prefill[u.id].check?.fetchable || 3200}
                        value={prefill[u.id].maxTweets || ""}
                        placeholder="max (≤3200)"
                        title="Most recent posts to fetch; capped at min(3200, account's tweet count)"
                        onChange={(e) => patchPrefill(u.id, { maxTweets: e.target.value })}
                        style={{ width: "110px", padding: "4px" }}
                        disabled={["queued", "running"].includes(prefill[u.id].status)}
                      />
                    )}
                    <label style={{ fontSize: "0.85em", whiteSpace: "nowrap" }}>
                      <input
                        type="checkbox"
                        checked={prefill[u.id].includeReplies !== false}
                        onChange={(e) => patchPrefill(u.id, { includeReplies: e.target.checked })}
                      />{" "}
                      replies
                    </label>
                    <button
                      onClick={() => checkPrefill(u.id)}
                      disabled={prefill[u.id].checking || ["queued", "running"].includes(prefill[u.id].status)}
                      title={prefill[u.id].source === "x"
                        ? "Look up the account on X: tweet count, protected?, fetchable posts and cost (one ~$0.01 user read)"
                        : "What the Community Archive actually holds for this handle (before paying for an import)"}
                    >
                      {prefill[u.id].checking ? "Checking…" : "Check"}
                    </button>
                    <button
                      onClick={() => startPrefill(u.id)}
                      disabled={["queued", "running"].includes(prefill[u.id].status) || (prefill[u.id].source === "x" && prefill[u.id].check?.protected)}
                      style={prefill[u.id].check && prefill[u.id].check.est_tokens != null && prefill[u.id].check.est_tokens < (prefill[u.id].check.profile_threshold_tokens || 5000) ? { opacity: 0.6 } : undefined}
                    >
                      Start
                    </button>
                    <button onClick={() => patchPrefill(u.id, { open: false })}>Close</button>
                    {prefill[u.id].check && !prefill[u.id].status && (
                      <span style={{ fontSize: "0.85em", color: "var(--text-secondary)", flexBasis: "100%" }}>
                        @{prefill[u.id].check.username}: {checkLabel(prefill[u.id].check)}
                      </span>
                    )}
                    {(prefillLabel(prefill[u.id]) || prefill[u.id].error) && (
                      <span style={{ fontSize: "0.85em", color: prefill[u.id].status === "failed" || prefill[u.id].error ? "var(--error)" : "var(--text-secondary)" }}>
                        {prefill[u.id].error && !prefill[u.id].status ? prefill[u.id].error : prefillLabel(prefill[u.id])}
                      </span>
                    )}
                  </div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </>)}
    </div>
  );
}

export default AdminPanel;