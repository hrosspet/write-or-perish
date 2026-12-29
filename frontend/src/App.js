import React, { useState, useEffect, useRef } from 'react';
import { Routes, Route, Navigate, useNavigate, useParams, useLocation } from 'react-router-dom';
import LandingPage from "./components/LandingPage";
import Log from "./components/Log";
import NavBar from "./components/NavBar";
import NodeFormModal from "./components/NodeFormModal";
import SpendCapBanner from "./components/SpendCapBanner";
import SubscriptionBanner from "./components/SubscriptionBanner";
import DataDeletionBanner from "./components/DataDeletionBanner";
import TermsModal from "./components/TermsModal";
import ClipperPrivacyPage from "./pages/ClipperPrivacyPage";
import { CLIPPER_PRIVACY_PATH } from "./utils/clipperConnect";
import PricingPage from "./pages/PricingPage";
import { PRICING_PATH } from "./utils/pricing";
import SubscribePage from "./pages/SubscribePage";
import InvitePage from "./pages/InvitePage";
import InviteMismatchPage from "./pages/InviteMismatchPage";
import SwitchAccountPage from "./pages/SwitchAccountPage";
import ReviewSignInPage from "./pages/ReviewSignInPage";
import { notLetIn } from "./utils/subscription";
import AdminPanel from "./components/AdminPanel";
import NodeDetailWrapper from "./components/NodeDetailWrapper";
import EndedReflectionRoute from "./components/EndedReflectionRoute";
import NodeOpeningSpinner from "./components/NodeOpeningSpinner";
import useNodePrefetch from "./hooks/useNodePrefetch";
import useStartAtTop from "./hooks/useStartAtTop";
import LoginPage from "./components/LoginPage";
import ProtectedRoute from "./components/ProtectedRoute";
import PlayerRoom from "./components/PlayerRoom";
import PendingDestination, { ForgetArrivalHere, useRememberArrival } from "./components/PendingDestination";
import VisionPage from "./pages/VisionPage";
import WhyLoorePage from "./pages/WhyLoorePage";
import HowToPage from "./pages/HowToPage";
import LegalPage, { LEGAL_PATHS } from "./pages/LegalPage";
import AlphaThankYouPage from "./pages/AlphaThankYouPage";
import WelcomePage from "./pages/WelcomePage";
import FirstReflectionPage from "./pages/FirstReflectionPage";
import HomePage from "./pages/HomePage";
import VoicePage from "./pages/VoicePage";
import WritePage from "./pages/WritePage";
import ProfilePage from "./pages/ProfilePage";
import TodoPage from "./pages/TodoPage";
import ImportPage from "./pages/ImportPage";
import ClipperConnectPage from "./pages/ClipperConnectPage";
import ReferencesPage from "./pages/ReferencesPage";
import ReferenceDetailPage from "./pages/ReferenceDetailPage";
import AccountPage from "./pages/AccountPage";
import VoiceChoicePage from "./pages/VoiceChoicePage";
import { VOICE_CHOICE_PATH } from "./utils/voices";
import ConfirmEmailPage from "./pages/ConfirmEmailPage";
import ConfirmAccountDeletionPage from "./pages/ConfirmAccountDeletionPage";
import AccountDeletedPage from "./pages/AccountDeletedPage";
import AccountRestorePage from "./pages/AccountRestorePage";
import PreparedAccountPage from "./pages/PreparedAccountPage";
import ArtifactsPage from "./pages/ArtifactsPage";
import SharePage from "./pages/SharePage";
import PublicSharePage from "./pages/PublicSharePage";
import CommonsPage from "./pages/CommonsPage";
import PublicThreadPage from "./pages/PublicThreadPage";
import { INTRODUCTIONS_PATH, INTRODUCTION_PAGE_PREFIX } from "./utils/introductionsPlace";
import ProfileGenerationWatcher from "./components/ProfileGenerationWatcher";
import UpdatesModal from "./components/UpdatesModal";
import InvitationPage from "./pages/InvitationPage";
import CohortProfileBanner from "./components/cohort/CohortProfileBanner";
import FreePeriodDialog from "./components/FreePeriodDialog";
import FreePeriodAccount from "./components/FreePeriodAccount";
import FreePeriodNotice from "./components/FreePeriodNotice";
import useFreePeriodGate from "./hooks/useFreePeriodGate";
import { freePeriodEnded } from "./utils/freePeriod";
import BothProvidersDialog from "./components/BothProvidersDialog";
import { AppDialogProvider } from "./contexts/AppDialogContext";
import PromptsPage from "./pages/PromptsPage";
import PromptDetailPage from "./pages/PromptDetailPage";
import SearchModal from "./components/SearchModal";
import api from "./api";
import { useUser } from "./contexts/UserContext";
import { AudioProvider } from "./contexts/AudioContext";
import { useSessionUpdates } from "./hooks/useSessionUpdates";
import { useBothProvidersQuestion } from "./hooks/useBothProvidersQuestion";
import whenOpened from "./utils/whenOpened";

// Fetched when they are opened: pages of features that have a switch.
const RequestsPage = whenOpened(() => import("./pages/RequestsPage"));
const RequestPage = whenOpened(() => import("./pages/RequestPage"));
const TryCopyPage = whenOpened(() => import("./pages/TryCopyPage"));
const ErrandPage = whenOpened(() => import("./pages/ErrandPage"));
const ShareSuggestionPage = whenOpened(() => import("./pages/ShareSuggestionPage"));
const YearPage = whenOpened(() => import("./pages/YearPage"));
const YearRedirect = whenOpened(() => import("./pages/YearPage").then((m) => ({ default: m.YearRedirect })));
const IntroductionsPage = whenOpened(() => import("./pages/IntroductionsPage"));
const IntroductionLetterPage = whenOpened(() => import("./pages/IntroductionLetterPage"));
const CirclesPage = whenOpened(() => import("./pages/CirclesPage"));
const SharedWithYouPage = whenOpened(() => import("./pages/SharedWithYouPage"));

// /u/:username/:slug — human-readable permalink (#228). Resolves the slug
// to a node id; logged-out visitors keep the pretty URL and get the public
// thread view, members continue to the canonical /node/<id> thread UI.
function PermalinkRoute({ username, slug }) {
  const { user, loading } = useUser();
  const [nodeId, setNodeId] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setNodeId(null);
    setFailed(false);
    api.get(`/commons/permalink/${username}/${slug}`)
      .then((res) => {
        if (cancelled) return;
        // A former handle, or the current one in another case (#253):
        // keep the page, show the canonical URL (query and anchor kept).
        if (res.data.canonical && window.location.pathname === `/@${username}/${slug}`) {
          window.history.replaceState(
            null, '', res.data.canonical + window.location.search + window.location.hash);
        }
        setNodeId(res.data.node_id);
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [username, slug]);
  if (loading || (!nodeId && !failed)) return null;
  if (failed) return <PublicThreadPage nodeIdOverride="missing" />;
  if (user) return <NodeDetailWrapper nodeIdOverride={nodeId} />;
  return <PublicThreadPage nodeIdOverride={nodeId} />;
}

// /node/:id — members get the full thread UI; logged-out visitors get the
// read-only public thread (the funnel, #228). PublicThreadPage 404s for
// anything non-public, so nothing private is reachable without login.
function NodeRoute() {
  const { user, loading } = useUser();
  if (loading) return null;
  if (user && !user.approved) return <WaitingScreen />;
  return user ? <NodeDetailWrapper /> : <PublicThreadPage />;
}

// An account waiting for approval cannot open entries, public ones
// included (the API refuses it): the waiting screen, as for every page the
// app keeps from it, instead of an error. A sign-in's destination is
// dropped there (#704).
function WaitingScreen() {
  return <Navigate to="/beta-thank-you" replace />;
}

// /call, or /call?node=<id>: the live call is on the Voice page.
function CallAddress() {
  const node = Number(new URLSearchParams(useLocation().search).get('node'));
  return <Navigate to={node ? `/voice?parent=${node}` : '/voice'} replace />;
}

// Legacy /dashboard/<username> links (old public dashboard, now deleted)
// land on the user's public page — today's public identity surface.
function DashboardRedirect() {
  const { username } = useParams();
  return <Navigate to={`/@${username}`} replace />;
}

// /@username and /@username/slug — the public identity namespace (#228).
// React Router segments can't mix a literal prefix with a param, so this
// mounts as a root-level dynamic route (declared just above the catch-all;
// all real routes rank ahead of it) and guards on the @.
function AtRoute() {
  const { atName, slug } = useParams();
  const { user, loading } = useUser();
  if (!atName || !atName.startsWith('@') || atName.length < 2) {
    return <Navigate to="/" replace />;
  }
  if (!loading && user && !user.approved) return <WaitingScreen />;
  const username = atName.slice(1);
  if (slug) return <PermalinkRoute username={username} slug={slug} />;
  return <PublicSharePage usernameOverride={username} />;
}

// Pages the Terms dialog stays off (#440): the legal pages, and the
// signed-out pages of an account deletion (#269).
export const TERMS_DIALOG_EXEMPT_PATHS = [
  ...LEGAL_PATHS, "/confirm-account-deletion", "/account-deleted", "/account-restore",
];

// The Vision page too, inside the app's frame: anybody can read it signed
// out, and an announcement read before the Terms links to it (2026-12-22).
// The next page brings the dialog. Not for an account without
// a subscription, which gets the subscribe page at this address. (The
// prices, linked there as well, are shown before any dialog.)
const TERMS_DIALOG_EXEMPT_IN_APP = [...TERMS_DIALOG_EXEMPT_PATHS, "/vision"];

function RootRoute() {
  const { user, loading } = useUser();
  if (loading) return null;
  if (!user) return <Navigate to="/landing" replace />;
  if (!user.approved) return <Navigate to="/beta-thank-you" replace />;
  return <HomePage />;
}

// What the person asked for (FIX_REQUESTS_V1): Home while it is off.
function RequestsRoute({ children }) {
  const { user } = useUser();
  if (user && !user.fix_requests_enabled) return <Navigate to="/" replace />;
  return <ProtectedRoute>{children}</ProtectedRoute>;
}

// The page a private copy is tried on: Loore's strip and the copy, without
// the navigation bar or anything of the app around it (TryCopyPage).
const TRY_PATH = /^\/requests\/\d+\/try\/?$/;

// Where the terms dialog stands while the changelog is asked for before
// it (A.226): its dimmed backdrop, without the dialog, over everything.
const BEFORE_TERMS_COVER = {
  position: "fixed",
  top: 0, left: 0, right: 0, bottom: 0,
  backgroundColor: "rgba(0, 0, 0, 0.7)",
  backdropFilter: "blur(8px)",
  WebkitBackdropFilter: "blur(8px)",
  zIndex: 10000,
};

function App() {
  const [showNewEntry, setShowNewEntry] = useState(false);
  const [showSearch, setShowSearch] = useState(false);
  // 'archive' (the Log) or 'external' (the References page) — set when
  // the modal opens so ⌘K searches whatever the page in front of you lists.
  const [searchScope, setSearchScope] = useState('archive');
  const nodeFormRef = useRef(null);
  const { user, setUser, markHasOwnEntries, reloadUser } = useUser();
  // The terms dialog: for an account whose terms are not accepted or out
  // of date. Not for an account the admin blocked (payments on, #697): it
  // can use nothing the terms are for. Read from the user as it is now,
  // not set by an effect after it changes: the letter's reflection cards
  // agree to the terms and then open the thread or Voice at once, and
  // the dialog must not show there for a moment (the first-visit stories,
  // 2026-12-14). A letter's page and the public terms, privacy, pricing
  // and clipper privacy pages show no dialog (below).
  const showTerms = !!(user && !user.terms_up_to_date && !user.account_blocked);
  const navigate = useNavigate();
  // The page this load arrived on, kept for a new account's steps (#704).
  useRememberArrival();
  // A page opened by a link or from the menu begins at its top (#978).
  useStartAtTop(!!user);
  // A thread opened from a modal (a new entry, a search result): the modal
  // closes, and the thread opens once its node is in, with a spinner over
  // the current page meanwhile; moving elsewhere first drops it.
  const { pending: openingNode, openNode, cancel: cancelOpenNode } = useNodePrefetch();
  const { pathname } = useLocation();
  useEffect(() => { cancelOpenNode(); }, [pathname, cancelOpenNode]);
  // The node already on screen just navigates: its fetched data would wait
  // unused and be shown, out of date, on a later visit.
  const openThread = (id, url = `/node/${id}`) => (
    pathname === `/node/${id}` ? navigate(url) : openNode(id, () => navigate(url)));
  // Dev-update channel (#207): asked once per session; anything unread
  // opens the updates modal. Never for a session that starts on /welcome
  // (#392).
  // Payments on (#438): an account that never had a subscription sees
  // only the subscribe page; nothing else of the app loads for it.
  const noSubscription = notLetIn(user);
  // First letters (#849): a person whose free period has not started has
  // their letter and their first reflection; any other page shows the
  // dialog that starts the period instead (useFreePeriodGate).
  const freePeriod = useFreePeriodGate(user, setUser, showTerms);
  const quiet = noSubscription || freePeriod.notStarted;
  // Nothing of the app comes over a copy that is being tried.
  const trying = TRY_PATH.test(pathname);
  const [updates, clearUpdates, waitingBeforeTerms] = useSessionUpdates(
    quiet || trying ? null : user, pathname);
  // Before the terms (A.226; Peter, 2026-12-21): unread changelog sections
  // first, in place of the terms dialog, which follows however they are
  // closed. Until the ask for them answers, a plain cover stands there
  // instead of either dialog. Either way nothing of the app can be used.
  const changelogBeforeTerms = showTerms && !!(updates && updates.beforeTerms);
  const termsWait = showTerms && (changelogBeforeTerms || !!waitingBeforeTerms);
  const termsStayOff = TERMS_DIALOG_EXEMPT_IN_APP.includes(pathname);
  // The both-providers question (#599) on opening Loore: never over
  // another dialog, a recording, or a Voice or Text session.
  const [askProviders, closeAskProviders] = useBothProvidersQuestion(
    quiet || trying ? null : user, pathname,
    showTerms || !!updates || showNewEntry || showSearch || !!openingNode);

  // One of the dialogs above is open: a page's dialog that opens by itself
  // (Home's empty-account notice) waits until none is (AppDialogContext).
  const appDialogOpen = !!(showTerms || updates || askProviders || freePeriod.open
    || showNewEntry || showSearch || openingNode);

  const openSearch = (scope) => {
    setSearchScope(scope);
    setShowSearch(true);
  };

  // Cmd+K / Ctrl+K to open search, on every system (utils/searchShortcut
  // names the one the viewer presses). With Caps Lock on, the key arrives
  // as "K"; Shift+K stays free. Not before the terms are accepted: the
  // Vision page shows no dialog over it that would stop the search.
  useEffect(() => {
    const handleSearchShortcut = (e) => {
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey
          && typeof e.key === 'string' && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (showTerms) return;
        setSearchScope(window.location.pathname.startsWith('/references')
          ? 'external' : 'archive');
        setShowSearch((prev) => !prev);
      }
    };
    window.addEventListener('keydown', handleSearchShortcut);
    return () => window.removeEventListener('keydown', handleSearchShortcut);
  }, [showTerms]);

  // A letter's page (first letters, /invitation/<code>): a public page of
  // its own, without the navigation bar or anything of the app around it,
  // for everyone (signed out, not let in yet, or let in).
  if (pathname.startsWith('/invitation/')) {
    return (
      <>
        <ForgetArrivalHere />
        <Routes>
          <Route path="/invitation/:code" element={<InvitationPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </>
    );
  }

  // The page of a person somebody wrote to (docs/INTRODUCTIONS.md): a
  // public page of its own, like a letter's: nothing of the app around it
  // or over it, for everyone who has the link.
  if (pathname.startsWith(INTRODUCTION_PAGE_PREFIX)) {
    return (
      <>
        <ForgetArrivalHere />
        <Routes>
          <Route path="/introduction/:token" element={<IntroductionLetterPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </>
    );
  }
  // Not while a dialog of the app has to come first (the terms, a free
  // period not started, no subscription): the request's page shows it.
  if (trying) {
    if (showTerms || quiet) {
      return <Navigate to={pathname.replace(/\/try\/?$/, '')} replace />;
    }
    return (
      <Routes>
        <Route path="/requests/:id/try" element={<RequestsRoute><TryCopyPage /></RequestsRoute>} />
      </Routes>
    );
  }

  // A public page shown before anything of the app, under the app's
  // navigation bar as the about pages are (Peter, 2026-12-22). The
  // providers and the bar stand where the app's own frame has them, so
  // what is playing goes on when the page opens from the menu. A person
  // the subscribe page stands for has no bar there, nor here.
  const publicPage = (page) => (noSubscription ? page(false) : (
    <AudioProvider>
      <AppDialogProvider value={false}>
      <div>
        <NavBar />
        {page(true)}
        <PlayerRoom />
      </div>
      </AppDialogProvider>
    </AudioProvider>
  ));

  // The Terms and the Privacy Policy (#440): public pages for everyone,
  // with no acceptance dialog over them (the dialog's links open them in a
  // new tab, to be read before agreeing). As on a letter's page, an
  // arrival here is forgotten here: kept, it sent every later load of the
  // start page or of Account in this tab back to the terms, where the
  // acceptance dialog does not show.
  if (LEGAL_PATHS.includes(pathname)) {
    return publicPage((underNavBar) => (
      <>
        <ForgetArrivalHere />
        <LegalPage kind={pathname === '/privacy' ? 'privacy' : 'terms'} underNavBar={underNavBar} />
      </>
    ));
  }

  // The Loore Clipper's privacy page (its Chrome Web Store listing links
  // here): public as the terms are, in their frame; an arrival here is
  // forgotten here too.
  if (pathname === CLIPPER_PRIVACY_PATH || pathname === `${CLIPPER_PRIVACY_PATH}/`) {
    return (
      <>
        <ForgetArrivalHere />
        <ClipperPrivacyPage />
      </>
    );
  }

  // The prices: a public page for everyone, as the terms are (the free
  // period's dialog opens it in a new tab). While the Beta's rules are off
  // (payments off, and no free periods before the payment provider is
  // live) the server has no prices, and the page goes where an unknown
  // address goes.
  // As on a letter's page, an arrival here is forgotten here, so the next
  // page load is not sent back to the prices.
  if (pathname === PRICING_PATH || pathname === `${PRICING_PATH}/`) {
    return publicPage((underNavBar) => (
      <>
        <ForgetArrivalHere />
        <PricingPage underNavBar={underNavBar} />
      </>
    ));
  }

  if (noSubscription) {
    return (
      <>
        {showTerms && !TERMS_DIALOG_EXEMPT_PATHS.includes(pathname) && (
          <TermsModal
            onAccepted={() => {
              setUser({ ...user, terms_up_to_date: true });
              // The server offers an account without a letter its free
              // period only once the terms are accepted: read the user
              // again, so the dialog comes instead of this page.
              reloadUser();
            }}
          />
        )}
        <Routes>
          <Route path="/confirm-account-deletion" element={<ConfirmAccountDeletionPage />} />
          <Route path="/account-deleted" element={<AccountDeletedPage />} />
          <Route path="/account-restore" element={<AccountRestorePage />} />
          {/* Connect X found the account prepared for this person (#714). */}
          <Route path="/prepared-account" element={<PreparedAccountPage />} />
          {/* A sign-in link opened while signed in to another account (A.153). */}
          <Route path="/switch-account" element={<SwitchAccountPage />} />
          {/* First letters (#849): after the free period ended, the first
              reflection's thread stays readable ("You can read your letter
              and your first reflection either way"); any other node
              shows the subscribe page. */}
          {freePeriodEnded(user) && (
            <Route path="/node/:id" element={<EndedReflectionRoute />} />
          )}
          <Route path="*" element={<SubscribePage />} />
        </Routes>
      </>
    );
  }

  return (
    <AudioProvider>
      <AppDialogProvider value={appDialogOpen}>
      <div>
        <NavBar />
        <SpendCapBanner />
        <SubscriptionBanner />
        <div style={{ paddingTop: "60px" }}>
        <DataDeletionBanner />
        {/* First letters: the prepared profile, asked about once. */}
        <CohortProfileBanner />
        {/* The free period ends soon (#849). */}
        <FreePeriodNotice />
        {/* Write new entry, from the Log's plus. Without craft mode
            (Peter, 2026-12-11) the form leaves out privacy, AI usage,
            Agentic Reply and Auto-generate; it still sends the values
            those controls would show, prefilled as with craft mode. */}
        {showNewEntry && (
          <NodeFormModal
            title="Write New Entry"
            onClose={() => setShowNewEntry(false)}
            nodeFormProps={{
              ref: nodeFormRef,
              parentId: null,
              allowAgenticPrompt: true,
              hidePowerFeatures: !(user && user.craft_mode),
              onSuccess: (data) => {
                setShowNewEntry(false);
                markHasOwnEntries();
                // When the entry went through /textmode/start, data
                // carries `awaitLlm` so NodeDetail picks up the pending
                // LLM response on the highlighted node.
                const suffix = data.awaitLlm ? `?awaitLlm=${data.awaitLlm}` : '';
                openThread(data.id, `/node/${data.id}${suffix}`);
              },
              onSavedMeanwhile: () => markHasOwnEntries(),
            }}
          />
      )}
      {openingNode && <NodeOpeningSpinner />}

      {showSearch && (
        <SearchModal scope={searchScope} onClose={() => setShowSearch(false)} onOpenNode={openThread} />
      )}

      {/* Before the terms: the changelog, or the cover while it is asked
          for (A.226). Not over the pages the Terms dialog leaves alone. */}
      {changelogBeforeTerms && !termsStayOff && (
        <UpdatesModal data={updates} onClose={clearUpdates} overTerms />
      )}
      {termsWait && !changelogBeforeTerms && !termsStayOff && (
        <div data-testid="before-terms-cover" style={BEFORE_TERMS_COVER} />
      )}

      {/* Render the Terms Modal if the user hasn't accepted the terms yet.
          Not over the pages of an account deletion started from the dialog
          (#440), so a person who doesn't accept can confirm it from the
          emailed link (/terms and /privacy are rendered above). */}
      {showTerms && !termsWait && !termsStayOff && (
        <TermsModal
          onAccepted={() => {
            setUser({ ...user, terms_up_to_date: true });
            // What the server offers once the terms are accepted.
            reloadUser();
            // If user is not approved, redirect to beta-thank-you page
            if (!user.approved) {
              navigate('/beta-thank-you');
            }
          }}
        />
      )}

      {updates && !showTerms && !askProviders && (
        <UpdatesModal data={updates} onClose={clearUpdates} />
      )}

      {askProviders && !showTerms && (
        <BothProvidersDialog onClose={closeAskProviders} />
      )}

        {freePeriod.open && <FreePeriodDialog {...freePeriod.dialogProps} />}
        <ProfileGenerationWatcher />
        <PendingDestination />
        {freePeriod.redirectTo ? (
          // An uninvited person whose free period runs: the question first,
          // until they answer or skip it (Peter, 2026-12-11).
          <Navigate to={freePeriod.redirectTo} replace />
        ) : freePeriod.hideRoutes ? (
          // Outside the letter and the first reflection before the free
          // period starts: the dialog alone, over the app's frame.
          <div style={{ minHeight: '60vh' }} />
        ) : (
        <Routes key={freePeriod.routesKey}>
          <Route path="/" element={<RootRoute />} />
          <Route path="/landing" element={<LandingPage />} />
          <Route path="/login" element={<LoginPage />} />
          {/* A store's reviewer signs in to the review account (linked
              from nowhere; shown only while the server's switch is on). */}
          <Route path="/review-sign-in" element={<ReviewSignInPage />} />
          {/* An invite link (#439): keeps the code for the sign-in. */}
          <Route path="/invite/:code" element={<InvitePage />} />
          {/* A sign-in as someone the invite was not made for (#439). */}
          <Route path="/invite-mismatch" element={<InviteMismatchPage />} />
          {/* A sign-in link opened while signed in to another account
              (A.153): asks before switching. Not ProtectedRoute: a
              waitlisted account is asked too. */}
          <Route path="/switch-account" element={<SwitchAccountPage />} />
          {/* Public about pages */}
          <Route path="/vision" element={<VisionPage />} />
          <Route path="/why-loore" element={<WhyLoorePage />} />
          <Route path="/how-to" element={<HowToPage />} />
          {/* Alpha thank you - public (for unapproved users) */}
          <Route path="/beta-thank-you" element={<AlphaThankYouPage />} />
          {/* The page's address until December 2026: old links and old
              iPhone builds still open it. */}
          <Route path="/alpha-thank-you" element={<Navigate to="/beta-thank-you" replace />} />
          {/* Confirms a new sign-in email (#260). Not ProtectedRoute: waitlisted
              (unapproved) signups confirm theirs here, and it asks for sign-in itself. */}
          <Route path="/confirm-email" element={<ConfirmEmailPage />} />
          {/* Account deletion (#269): signed-out pages, like /confirm-email. */}
          <Route path="/confirm-account-deletion" element={<ConfirmAccountDeletionPage />} />
          <Route path="/account-deleted" element={<AccountDeletedPage />} />
          <Route path="/account-restore" element={<AccountRestorePage />} />
          {/* Connect X found the account prepared for this person (#714).
              Not ProtectedRoute: a waitlisted account answers it too. */}
          <Route path="/prepared-account" element={<PreparedAccountPage />} />
          {/* An uninvited person's first question, once their free period
              runs (Peter, 2026-12-11). */}
          <Route path="/first-reflection" element={<ProtectedRoute><FirstReflectionPage /></ProtectedRoute>} />
          {/* Welcome - protected (for newly approved users) */}
          <Route path="/welcome" element={<ProtectedRoute><WelcomePage /></ProtectedRoute>} />
          {/* Workflow routes */}
          <Route path="/voice" element={<ProtectedRoute><VoicePage /></ProtectedRoute>} />
          {/* The live call once had a page of its own (LIVE_CALL_V1). */}
          <Route path="/call" element={<CallAddress />} />
          <Route path="/textmode" element={<ProtectedRoute><WritePage /></ProtectedRoute>} />
          {/* Profile and Todo */}
          <Route path="/profile" element={<ProtectedRoute><ProfilePage /></ProtectedRoute>} />
          {/* Profile sits beside the other artifacts in the nav, so its
              /artifacts/<kind> spelling works too (#275). /profile stays
              canonical: old links, emails and the app keep using it. */}
          <Route path="/artifacts/profile" element={<Navigate to="/profile" replace />} />
          <Route path="/todo" element={<ProtectedRoute><TodoPage /></ProtectedRoute>} />
          {/* Log (renamed from feed) */}
          <Route path="/log" element={<ProtectedRoute>
            <Log onSearchClick={() => openSearch('archive')} onNewEntryClick={() => setShowNewEntry(true)} />
          </ProtectedRoute>} />
          {/* Backward compatibility redirects */}
          <Route path="/feed" element={<Navigate to="/log" replace />} />
          <Route path="/dashboard" element={<Navigate to="/profile" replace />} />
          {/* Public profile view */}
          <Route path="/dashboard/:username" element={<DashboardRedirect />} />
          <Route path="/prompts" element={<ProtectedRoute><PromptsPage /></ProtectedRoute>} />
          <Route path="/prompts/:promptKey" element={<ProtectedRoute><PromptDetailPage /></ProtectedRoute>} />
          <Route path="/import" element={<ProtectedRoute><ImportPage /></ProtectedRoute>} />
          {/* What the person asked for (FIX_REQUESTS_V1). */}
          <Route path="/requests" element={<RequestsRoute><RequestsPage /></RequestsRoute>} />
          <Route path="/requests/:id" element={<RequestsRoute><RequestPage /></RequestsRoute>} />
          {/* The Chrome clipper's Connect step (A.175): it asks a signed-out
              person to sign in itself, so no ProtectedRoute. */}
          <Route path="/clipper/connect" element={<ClipperConnectPage />} />
          <Route path="/references" element={<ProtectedRoute><ReferencesPage onSearchClick={() => openSearch('external')} /></ProtectedRoute>} />
          <Route path="/references/:id" element={<ProtectedRoute><ReferenceDetailPage /></ProtectedRoute>} />
          {/* AI preferences folded into the artifact model (#158 Slice 5);
              keep the old path working as a redirect. */}
          <Route path="/ai-preferences" element={<Navigate to="/artifacts/ai_preferences" replace />} />
          <Route path="/artifacts" element={<ProtectedRoute><ArtifactsPage /></ProtectedRoute>} />
          <Route path="/artifacts/:kind" element={<ProtectedRoute><ArtifactsPage /></ProtectedRoute>} />
          {/* Introductions (INTRODUCTIONS_V1): the page itself says so when
              the account does not have it. */}
          <Route path={INTRODUCTIONS_PATH} element={<ProtectedRoute><IntroductionsPage /></ProtectedRoute>} />
          <Route path={`${INTRODUCTIONS_PATH}/:id`} element={<ProtectedRoute><IntroductionsPage /></ProtectedRoute>} />
          <Route path="/errands/:id" element={<ProtectedRoute><ErrandPage /></ProtectedRoute>} />
          <Route path="/share" element={<ProtectedRoute><SharePage /></ProtectedRoute>} />
          <Route path="/share/suggestions/:id" element={<ProtectedRoute><ShareSuggestionPage /></ProtectedRoute>} />
          {/* Your year (YEAR_V1): the server answers 404 while it is off,
              and the page goes Home. */}
          <Route path="/year" element={<ProtectedRoute><YearRedirect /></ProtectedRoute>} />
          <Route path="/year/:year" element={<ProtectedRoute><YearPage /></ProtectedRoute>} />
          <Route path="/commons" element={<ProtectedRoute><CommonsPage /></ProtectedRoute>} />
          {/* Before the free period starts (#849): what is open of the
              Account page (FreePeriodAccount). */}
          <Route path="/account" element={<ProtectedRoute>
            {freePeriod.notStarted
              ? <FreePeriodAccount {...freePeriod.accountProps} /> : <AccountPage />}
          </ProtectedRoute>} />
          {/* Circles (dark behind user.circles_enabled; the pages say
              "Not available" without it). */}
          <Route path="/circles" element={<ProtectedRoute><CirclesPage /></ProtectedRoute>} />
          <Route path="/shared" element={<ProtectedRoute><SharedWithYouPage /></ProtectedRoute>} />
          {/* Loore's voice, from the Account page and the phone apps. Without
              a choice on the server it goes to the Account page. */}
          <Route path={VOICE_CHOICE_PATH} element={<ProtectedRoute><VoiceChoicePage /></ProtectedRoute>} />
          <Route path="/node/:id" element={<NodeRoute />} />
          {/* /admin/<tab>: each tab has its own address, so a reload stays
              on it; the bare /admin shows the default tab (AdminPanel). */}
          <Route path="/admin/:tab?" element={<ProtectedRoute><AdminPanel /></ProtectedRoute>} />
          <Route path="/:atName" element={<AtRoute />} />
          <Route path="/:atName/:slug" element={<AtRoute />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        )}
        <PlayerRoom />
        </div>
      </div>
      </AppDialogProvider>
    </AudioProvider>
  );
}

export default App;
