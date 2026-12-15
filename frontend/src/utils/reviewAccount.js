// The review account (backend/utils/review_account.py): the level "test"
// a store's reviewer signs in to. It uses no AI, keeps everything
// private, and cannot change its username or email, connect X, invite,
// or delete itself or its content. The server refuses all of these; the
// Account page disables or hides their controls.
export const REVIEW_PLAN = "test";

export const REVIEW_ACCOUNT_TEXT = {
  notice: "This is a review account. It doesn't use AI, everything in it stays private, and some settings can't be changed.",
  x: "A review account can't connect an X account.",
  aiUsage: "A review account doesn't use AI, so its Default AI usage stays None.",
  deletion: "A review account can't be deleted from here, and its content can't be deleted all at once.",
};

export function isReviewAccount(user) {
  return !!user && user.plan === REVIEW_PLAN;
}
