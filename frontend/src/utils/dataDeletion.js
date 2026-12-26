import { skipUpdatesOnce } from "../hooks/useSessionUpdates";
// "Delete all my content" (#268): shared helpers for the Account page,
// its dialog and the status notice.
import api from "../api";
import { formatLongDate } from "./date";
import { accountDeleted } from "./unsentAudio";

// The date a scheduled deletion happens, e.g. "November 5, 2026".
export function formatDeletionDate(value) {
  return formatLongDate(value);
}

// The account is deleted, and signed out on the server: a full load drops the
// app's state. `answer`: the server's, with the date until which a sign-in
// restores it; null when it is deleted at once.
export async function leaveDeletedAccount(user, answer) {
  await accountDeleted({
    user_id: user.id, delete_on: answer?.delete_on, restorable: !!answer,
  });
  window.location.assign(answer
    ? `/account-deleted?on=${encodeURIComponent(answer.delete_on || "")}`
    : "/account-deleted?now=1");
}

// Deleting the content (at once) and deleting the account revoke Loore's
// access at X and delete the stored X connection. If X still lists Loore
// (the call failed, or the user also signs in with X), these are the steps
// to remove it there.
export const X_REMOVE_ACCESS_STEPS =
  "on X, open Settings and privacy, then Security and account access, " +
  "Apps and sessions, Connected apps, choose Loore and revoke its permissions.";

// A deletion that is waiting out its grace period or running now.
export function deletionPending(dataDeletion) {
  const status = dataDeletion && dataDeletion.status;
  return status === "scheduled" || status === "running";
}

// The content is hidden now and "Restore my content" brings it back: the
// user's own request, until the purge starts. Servers before the
// rework sent no `restorable`; a scheduled request of the user's counts.
export function writingRestorable(dataDeletion) {
  if (!dataDeletion || dataDeletion.status !== "scheduled") return false;
  if (typeof dataDeletion.restorable === "boolean") return dataDeletion.restorable;
  return dataDeletion.source !== "admin";
}

// Restore my content: the server shows again exactly what the request
// hid. Then the whole user is read again (has_own_entries), so every page
// shows the content at once.
export async function restoreWriting(setUser) {
  const res = await api.post("/account/data/restore");
  setUser((prev) => (prev ? { ...prev, data_deletion: res.data } : prev));
  await reloadUser(setUser);
  return res.data;
}

// After hiding or restoring the content: the user field that describes
// it (has_own_entries) changes too.
export async function reloadUser(setUser) {
  try {
    const res = await api.get("/dashboard", { params: { profile: 0 } });
    if (res?.data?.user) setUser(res.data.user);
  } catch (e) {
    // The next page load reads it; the deletion state is already set.
  }
}

// Load the current page again (after a restore from the status notice,
// every page's data was fetched while the content was hidden).
export function reloadPage() {
  skipUpdatesOnce();
  window.location.reload();
}
