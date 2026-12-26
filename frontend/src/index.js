import React from "react";
import { createRoot } from "react-dom/client";
import * as Sentry from "@sentry/react";
import { BrowserRouter } from "react-router-dom";
import "./index.css";
import { sentryPrivacyOptions } from "./sentryPrivacy";
import App from "./App";
import UnsentAudio from "./components/UnsentAudio";
import { UserProvider } from "./contexts/UserContext";
import { ToastProvider } from "./contexts/ToastContext";
import { ThemeProvider } from "./contexts/ThemeContext";
import { takeChangelogMark } from "./utils/fromChangelog";

// Error monitoring — no-op unless REACT_APP_SENTRY_DSN is set at build time.
// sentryPrivacy.js keeps user content (queries, console output, element
// labels) out of what is sent.
if (process.env.REACT_APP_SENTRY_DSN) {
  Sentry.init({
    dsn: process.env.REACT_APP_SENTRY_DSN,
    environment: process.env.REACT_APP_SENTRY_ENVIRONMENT || "production",
    ...sentryPrivacyOptions(),
  });
}

// Before the router reads the address.
takeChangelogMark();

const container = document.getElementById("root");
const root = createRoot(container);
root.render(
  <React.StrictMode>
    {/* useTransitions={false}: an address change renders in the same commit
        as the state set next to it, as before React Router 7. Otherwise the
        page being left renders once more as "not moving" and its reply
        handling can navigate over the person's click (useNodePrefetch,
        NodeDetail). */}
    <BrowserRouter useTransitions={false}>
      <ThemeProvider>
        <UserProvider>
          <ToastProvider>
            <App />
            <UnsentAudio />
          </ToastProvider>
        </UserProvider>
      </ThemeProvider>
    </BrowserRouter>
  </React.StrictMode>
);