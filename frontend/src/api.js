import axios from "axios";

// Base URL is set by the proxy in package.json (or you can set REACT_APP_API_URL in .env)
const api = axios.create({
  baseURL: process.env.REACT_APP_API_URL || "/api",
  withCredentials: true, // important if your Flask app uses sessions/cookies
  timeout: 60000, // 60 seconds timeout (long operations now handled by async Celery tasks)
});

// Attach the browser's IANA timezone on every request as a lightweight signal
// for the backend (used for LLM temporal grounding, #130). The authoritative
// persistence happens via PATCH /dashboard/timezone in UserContext; this header
// is a redundant, always-current hint. Detection is wrapped defensively so a
// missing Intl API never breaks requests.
// Not with the letter of an introduction (/introduction/<token>): whoever
// opens that page tells Loore nothing about themselves.
api.interceptors.request.use((config) => {
  if ((config.url || "").startsWith("/introductions/page/")) return config;
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz) {
      config.headers = config.headers || {};
      config.headers["X-Timezone"] = tz;
    }
  } catch (e) {
    // Ignore — timezone is an optional hint.
  }
  return config;
});

// Surface the per-user monthly spend cap (HTTP 402) as a global banner,
// regardless of which cost action hit it. The call site's own error handling
// still runs (we re-reject), so spinners stop as usual. SpendCapBanner listens.
api.interceptors.response.use(
  (response) => response,
  (error) => {
    const data = error.response && error.response.data;
    if (error.response && error.response.status === 402 &&
        data && data.error === "monthly_spend_limit_reached") {
      try {
        window.dispatchEvent(new CustomEvent("loore:spend-capped", {
          detail: {
            message: data.message,
            liftsOn: data.lifts_on,
            // Payments on (#438): a cap only the first payment lifts.
            liftsWithPayment: !!data.lifts_with_payment,
            // First letters: a free period's ceiling (write to the
            // founder; no payment lifts it).
            freePeriodMessage: data.lifts_with_founder ? data.message : null,
          },
        }));
      } catch (e) {
        // Ignore — CustomEvent unavailable; the rejection below still flows.
      }
    }
    // Payments on (#438): the account is not let in (never had a
    // subscription, or its first payment failed): UserContext reads the
    // user again and the app shows the subscribe page.
    if (error.response && error.response.status === 402 &&
        data && data.error === "no_subscription") {
      try {
        window.dispatchEvent(new CustomEvent("loore:no-subscription"));
      } catch (e) {
        // Ignore — CustomEvent unavailable.
      }
    }
    // First letters (#849): the account's free period has not started, and
    // the call was outside its letter and its first reflection (or a write
    // after the reflection's limit, `reason: first_reflection_limit`). The
    // dialog that starts the period opens (App, FreePeriodGate): the
    // backstop to the pages App keeps from such an account.
    if (error.response && error.response.status === 402 &&
        data && data.error === "free_period_not_started") {
      try {
        window.dispatchEvent(new CustomEvent("loore:free-period-not-started", {
          detail: { reason: data.reason || null, message: data.message },
        }));
      } catch (e) {
        // Ignore — CustomEvent unavailable.
      }
    }
    // Payments on (#438): a reply refused for an account without AI
    // replies raises SubscriptionBanner, which links to Settings.
    if (error.response && error.response.status === 402 &&
        data && data.error === "subscription_required") {
      try {
        window.dispatchEvent(new CustomEvent("loore:subscription-required", {
          detail: { message: data.message },
        }));
      } catch (e) {
        // Ignore — CustomEvent unavailable.
      }
    }
    return Promise.reject(error);
  }
);

export default api;