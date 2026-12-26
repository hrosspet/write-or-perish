// Filling the account from the person's public tweets (#662, A.202): the
// question (PrefillConsentCard), asked only when Loore knows it has the
// tweets (the server's `prefill_offer`), and the answer, which the person
// can change on the Account page both ways. The iPhone app has the same
// words (PrefillText.swift, AccountModel.tweetSeedHelp): change both
// together.
//
// What a no does (backend utils/privacy): no pre-fill runs for the
// account, and every AI read of the person's writing as a whole leaves
// the tweets a pre-fill brought in out. What was already made stays, and
// the profile and intentions stay in use (replies, Glean) until edited;
// neither can be deleted.

// The handle the tweets come from: the one Loore pre-filled from, else
// the X account the person signs in with, else the username (the card's
// wording before #662).
export function tweetSeedHandle(user) {
  return (user && (user.prefilled_handle || user.twitter_handle || user.username)) || "";
}

// Where the Account page's row applies: X sign-ins; an account Loore
// pre-filled holds tweets; an answer, once given, can always be changed.
export function showsTweetSeed(user) {
  return Boolean(user && (user.twitter_login || user.prefilled_handle || user.prefill_consent));
}

// The Account page's row (its label matches the question's words).
export const TWEET_SEED_LABEL = "Fill your account from your tweets";

export function tweetSeedHelp(user) {
  const text =
    `With Yes, Loore fills your account with your public tweets as @${tweetSeedHandle(user)} ` +
    "from the Community Archive, as private entries that no other user can read, and " +
    "drafts your profile from them. With No, it brings in no more of them and leaves the ones it " +
    "brought in out whenever it reads through your writing. What it already " +
    "made stays: those tweets, which you can delete, and your profile and " +
    "intentions, which Loore keeps using in replies and Glean until you edit them.";
  return user && user.prefill_consent ? text : `${text} Until you answer, Loore may still bring them in.`;
}

// ── The question (A.202; Peter's wording, 14 December 2026) ───────────
export const PREFILL_HEADING = "Your public tweets are in the Community Archive";
export const PREFILL_YES = "Yes, fill my account";
export const PREFILL_NOT_NOW = "Not now";
export const PREFILL_LATER = "You can change your answer later on your Account page.";

// The server's `prefill_offer` when the question is to be asked: kind
// "bundle" (the lab drafted a profile, perhaps intentions) or "tweets"
// (the archive has the tweets; the profile is drafted from them here, or,
// with `has_profile`, the account's profile takes them in when it is next
// updated).
export function prefillAsks(user) {
  const offer = user && user.prefill_offer;
  return !!(offer && offer.state === "ask");
}

export function prefillChecking(user) {
  const offer = user && user.prefill_offer;
  return !!(offer && offer.state === "checking");
}

// After a Yes: the material is still coming in, and the server's wait
// limit has not passed.
export function waitsForStartingPoint(sp) {
  return !!(sp && (sp.status === "checking" || sp.status === "preparing")
    && !sp.waited_out);
}

const START = "Loore can start from them. Your tweets come into your account as private entries that no other user can read";
const ASK = "Should Loore fill your account with them?";

export function prefillQuestionBody(offer) {
  if (offer && offer.kind === "bundle" && offer.profile && offer.intentions) {
    return `${START}, together with a profile and a list of intentions Loore has drafted from them. ${ASK}`;
  }
  if (offer && offer.kind === "bundle" && offer.profile) {
    return `${START}, together with a profile Loore has drafted from them. ${ASK}`;
  }
  // The tweets alone into an account that has a profile already (it holds
  // writing of its own, so a bundle gave way to the tweets alone; Peter,
  // 2026-12-15): the import's hand-off rebuilds the profile, reading them
  // with the rest of the writing.
  if (offer && offer.has_profile) {
    return `${START}. Loore takes them into account when it next updates your profile. ${ASK}`;
  }
  return `${START}, and Loore drafts your profile from them. ${ASK}`;
}

// The small progress state while Loore looks (a few seconds at most).
export const PREFILL_LOOKING = "Looking for your public tweets…";

// The card's line after "Not now". A no on an account Loore already
// pre-filled does not leave a blank page: what was made stays.
export function tweetSeedNoted(user, answer) {
  if (answer === "yes") return null;
  if (user && user.prefilled_handle) {
    return "Noted. Loore brings in no more of your tweets and leaves the ones it brought in out whenever it reads through your writing. Your profile and intentions stay, and Loore keeps using them until you edit them. You can change this on your Account page.";
  }
  return "Noted. You can fill your account from your tweets later, on your Account page.";
}

// A Yes that brought nothing in, said where the person gave it (the
// server's `prefill_refused`). "own_writing": a bundle refused for the
// account's own writing, and the tweets alone could not come instead
// either (the Community Archive does not hold them, or cannot be asked).
export function prefillRefusedText(code) {
  if (code === "own_writing") {
    return "Your account already holds your own writing, so Loore did not fill it from the Community Archive. To bring in your tweets, upload your X archive on the Import page.";
  }
  if (code === "nothing_found") {
    return "Loore did not find your tweets in the Community Archive. To bring them in, upload your X archive on the Import page.";
  }
  return null;
}

// After the wait, on the first question's page and the cards: the tweets
// are in and the existing Batch seed drafts the profile (Peter, 14
// December 2026: "yes, this"), or the wait ended before the load did.
export const PROFILE_LATER = "Your profile is being drafted from your tweets. It will be ready later today.";
export const STILL_PREPARING = "Your starting point is still being prepared. It will appear when it is ready.";

// The empty account (Home, once), as a dialog (Peter, 17 December 2026:
// "the card's text is good, but it should be a modal"): the card's first
// sentence is the dialog's title, the rest its text; together, the card's
// words. Import, and "Not now" as the app's other dialogs say it.
export const EMPTY_NOTICE_TITLE = "Your Loore is new and empty.";
export const EMPTY_NOTICE_BODY = "You can bring what you have already written: an export of your ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF.";
export const EMPTY_NOTICE = `${EMPTY_NOTICE_TITLE} ${EMPTY_NOTICE_BODY}`;
export const EMPTY_NOTICE_LINK = "Import";
export const EMPTY_NOTICE_NOT_NOW = "Not now";

// ── A prepared account whose owner got no letter (Peter, 15 December
// 2026: "yes pls" to "one sentence shown once to such a person, saying that
// Loore started their account from their public tweets and that they can
// remove them on the Account page"). Home, once (PreparedAccountNotice);
// the server's `prepared_account_notice` says what Loore drafted, which
// picks the sentence. An invited person is not told: their letter did.
const PREPARED_START = "Loore started your account from your public tweets";
const PREPARED_REST = 'so that you begin with your own words. No other user can read them. If you do not want them, "Delete all my content" on the Account page removes them.';

export function preparedNoticeText(notice) {
  if (notice && notice.profile && notice.intentions) {
    return `${PREPARED_START} and drafted a profile and a list of intentions from them, ${PREPARED_REST}`;
  }
  if (notice && notice.profile) {
    return `${PREPARED_START} and drafted a profile from them, ${PREPARED_REST}`;
  }
  return `${PREPARED_START}, ${PREPARED_REST}`;
}

export const PREPARED_NOTICE_LINK = "Account";
export const PREPARED_NOTICE_DISMISS = "Got it";

// What that wait left to say on Home, until the person has written
// something; with no starting point, why a Yes brought nothing in (the
// server's `prefill_refused`).
export function afterWaitLine(user) {
  const sp = user && user.starting_point;
  if (!sp) {
    return user && user.prefill_consent === "yes"
      ? prefillRefusedText(user.prefill_refused) : null;
  }
  if ((sp.status === "checking" || sp.status === "preparing") && sp.waited_out) {
    return STILL_PREPARING;
  }
  if (sp.status === "ready" && sp.kind === "tweets" && sp.profile_later) {
    return PROFILE_LATER;
  }
  if (sp.status === "failed") {
    return "Your starting point isn't ready yet. Something went wrong while bringing it in. We've been alerted and will set it up for you.";
  }
  return null;
}
