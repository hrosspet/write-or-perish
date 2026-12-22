import { breadcrumbsIntegration } from "@sentry/react";

// What the browser's Sentry may receive. No user content reaches Sentry
// (the rule behind #422, which did the same for the backend), and the
// browser SDK's defaults send some:
// - every event carries the page address with its query and fragment
//   (/confirm-email?token=…) and a Referer header with the previous page's;
// - xhr/fetch breadcrumbs keep each API call's address with its query
//   (/api/search?q=<the search words>), navigation breadcrumbs the
//   addresses moved from and to;
// - console breadcrumbs carry each console call's arguments, and some of
//   the app's logs quote content (the opening of a voice reply);
// - click and key-press breadcrumbs describe the element with its title,
//   aria-label and alt values, which can be a chapter title taken from a
//   reply, a link from a note, or the account's email address;
// - stack frames of the inlined webpack runtime are filed under the page
//   address, query included;
// - an error thrown in a native event listener carries the DOM event in
//   extra, its element described with the same attribute values.
// Queries and fragments are removed and paths kept, so the route of an
// error stays readable; an artifact's name in a path is replaced (below). Console breadcrumbs are not recorded. An element is
// described by its tag, id and classes only. Extra is dropped.
//
// The SDK's default BrowserSession integration sends a session record on
// each page load (#666): no content, but the request carries the visitor's
// IP address. It feeds Sentry's release-health numbers, which need a
// release name; the build sets none, so the SDK discards those records
// today. The integration is left out, so none is sent if a release is
// ever set. Error reports do not depend on it.

// The name of an artifact a user created is theirs (Peter, 2026-11-20),
// and artifact addresses carry it in the path: the page /artifacts/<name>
// and the API calls /api/artifacts/<name>[/...]. Every name is replaced,
// the ones Loore defines too; the route is what helps debugging. The
// version calls (/api/artifacts/versions/<id>) carry an id and stay.
// The server's Sentry does the same (backend/utils/error_privacy.py).
export const ARTIFACT_NAME_REMOVED = ":kind";
const ARTIFACT_NAME_IN_PATH = /(\/artifacts\/)(?!versions\/\d)[^/\s?#"'<>()[\]{},;]+/g;

export function withoutArtifactNames(url) {
  if (typeof url !== "string" || !url.includes("/artifacts/")) return url;
  return url.replace(ARTIFACT_NAME_IN_PATH, `$1${ARTIFACT_NAME_REMOVED}`);
}

// The page of a person somebody wrote to (docs/INTRODUCTIONS.md) opens for
// whoever has its address: /introduction/<token>, and its API calls
// /api/introductions/page/<token>[/answer]. The token never leaves here.
export const INTRODUCTION_TOKEN_REMOVED = ":token";
const INTRODUCTION_TOKEN_IN_PATH = /(\/introduction\/|\/introductions\/page\/)[^/\s?#"'<>()[\]{},;]+/g;

export function withoutIntroductionTokens(url) {
  if (typeof url !== "string" || !url.includes("/introduction")) return url;
  return url.replace(INTRODUCTION_TOKEN_IN_PATH, `$1${INTRODUCTION_TOKEN_REMOVED}`);
}

// An address without its query and fragment, and without an artifact's
// name or an introduction page's token.
export function withoutQuery(url) {
  return withoutIntroductionTokens(withoutArtifactNames(url.split("?", 1)[0].split("#", 1)[0]));
}

const URL_FIELDS = ["url", "from", "to"];

// The SDK's own limits for an element description: the element and up to
// four ancestors, cut at 80 characters after the first.
const MAX_ELEMENTS = 5;
const MAX_DESCRIPTION_LENGTH = 80;

function describeElement(domEvent) {
  let node = domEvent && domEvent.target ? domEvent.target : domEvent;
  const parts = [];
  let length = 0;
  for (let height = 0; node && node.tagName && height < MAX_ELEMENTS; height++) {
    let part = node.tagName.toLowerCase();
    if (part === "html") break;
    if (node.id) part += `#${node.id}`;
    if (typeof node.className === "string") {
      for (const cls of node.className.split(/\s+/)) {
        if (cls) part += `.${cls}`;
      }
    }
    if (height > 0 && length + parts.length * 3 + part.length >= MAX_DESCRIPTION_LENGTH) {
      break;
    }
    parts.push(part);
    length += part.length;
    node = node.parentNode;
  }
  return parts.length ? parts.reverse().join(" > ") : "<unknown>";
}

export function scrubBreadcrumb(breadcrumb, hint) {
  if (!breadcrumb) return breadcrumb;
  if (breadcrumb.category === "console") return null;
  if (typeof breadcrumb.category === "string" && breadcrumb.category.startsWith("ui.")) {
    breadcrumb.message = describeElement(hint && hint.event);
  }
  const data = breadcrumb.data;
  if (data && typeof data === "object") {
    delete data["http.query"];
    delete data["http.fragment"];
    for (const key of URL_FIELDS) {
      if (typeof data[key] === "string") data[key] = withoutQuery(data[key]);
    }
  }
  return breadcrumb;
}

export function scrubEvent(event) {
  // The SDK puts here the DOM event of a native listener that threw (its
  // target described with title, aria-label and alt), or the whole value
  // of a thrown or rejected non-Error. The app sets no extra of its own.
  delete event.extra;
  const request = event.request;
  if (request && typeof request === "object") {
    delete request.query_string;
    delete request.data;
    if (typeof request.url === "string") request.url = withoutQuery(request.url);
    const headers = request.headers;
    if (headers && typeof headers === "object") {
      for (const name of Object.keys(headers)) {
        if (name.toLowerCase() === "referer" && typeof headers[name] === "string") {
          headers[name] = withoutQuery(headers[name]);
        }
      }
    }
  }
  if (typeof event.transaction === "string") {
    event.transaction = withoutQuery(event.transaction);
  }
  const exceptions = event.exception && event.exception.values;
  for (const exception of Array.isArray(exceptions) ? exceptions : []) {
    const frames = exception && exception.stacktrace && exception.stacktrace.frames;
    for (const frame of Array.isArray(frames) ? frames : []) {
      for (const key of ["filename", "abs_path"]) {
        if (frame && typeof frame[key] === "string") frame[key] = withoutQuery(frame[key]);
      }
    }
  }
  return event;
}

export function sentryPrivacyOptions() {
  return {
    sendDefaultPii: false,
    beforeSend: scrubEvent,
    beforeBreadcrumb: scrubBreadcrumb,
    // The SDK's defaults without BrowserSession (see the top), and the
    // breadcrumbs without the console: scrubBreadcrumb drops any console
    // breadcrumb that still arrives. This instance replaces the default
    // Breadcrumbs one (the SDK keeps the instance that is not a default).
    integrations: (defaults) => [
      ...defaults.filter((integration) => integration.name !== "BrowserSession"),
      breadcrumbsIntegration({ console: false }),
    ],
  };
}
