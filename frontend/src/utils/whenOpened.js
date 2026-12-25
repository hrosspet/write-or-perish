import React, { Suspense, lazy } from 'react';

// The pages of a feature that is off, or that few people open, are no part of
// the app's first load: a page's file is fetched when the page is opened, and
// kept. It can't be had without a connection, nor when Loore was updated
// since this tab was opened; then the page says so, and a reload helps.
export const PAGE_NOT_LOADED = 'This page could not be loaded. Reload it to try again.';
export const PART_NOT_LOADED = 'This part of the page could not be loaded. Reload the page to try again.';

const lineStyle = { fontFamily: 'var(--sans)', fontWeight: 300, color: 'var(--text-secondary)' };
const pageStyle = {
  ...lineStyle, maxWidth: '38rem', margin: '0 auto', padding: '64px 24px', textAlign: 'center',
};

const Loading = () => <p style={{ ...pageStyle, color: 'var(--text-muted)' }}>Loading…</p>;
const NoPage = () => <p role="alert" style={pageStyle}>{PAGE_NOT_LOADED}</p>;
const NoPart = () => <p role="alert" style={lineStyle}>{PART_NOT_LOADED}</p>;

function later(load, waiting, failed) {
  const Loaded = lazy(() => load().catch(() => ({ default: failed })));
  return function Later(props) {
    return <Suspense fallback={waiting}><Loaded {...props} /></Suspense>;
  };
}

/** The page that *load* fetches (`() => import('…')`), as a component. */
export default function whenOpened(load) {
  return later(load, <Loading />, NoPage);
}

/** The same for a part of a page: nothing stands in its place until it is there. */
export function whenShown(load) {
  return later(load, null, NoPart);
}
