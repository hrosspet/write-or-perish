// Saved references (#232): shared bits for the References log and the
// reference page. A reference is not a node — it is content the user
// saved elsewhere — but it is shown with the Log's card so the two
// surfaces read as one family.

export const SOURCE_LABEL = {
  web_clip: 'Page',
  document: 'Document',
  twitter_bookmark: 'Tweet',
  twitter_like: 'Tweet',
  community_archive: 'Archive tweet',
  read_pick: 'Archive tweet',
  // A glean's picks the user has not saved (NEWS_GLEAN_V1): an article of
  // the news, an item of Sentinel's digest.
  news_pick: 'Article',
  world_risk_pick: 'Item',
  // The text of an introduction, attached to an entry (INTRODUCTIONS_V1).
  introduction: 'Introduction',
};

export function sourceLabel(item) {
  if (youtubeVideo(item)) return 'Video';
  return SOURCE_LABEL[item.source] || item.source;
}

// Sources whose reference is a tweet (the backend's TWEET_SOURCES).
export const TWEET_SOURCES = ['twitter_bookmark', 'twitter_like', 'community_archive', 'read_pick'];

export function hostOf(url) {
  try { return url ? new URL(url).hostname.replace(/^www\./, '') : null; } catch (e) { return null; }
}

// What a reference is, for its page: a YouTube clip is a 'video', the
// tweet sources are a 'tweet', and everything else is a 'page'.
export function referenceKind(item) {
  if (youtubeVideo(item)) return 'video';
  if (TWEET_SOURCES.includes(item.source)) return 'tweet';
  return 'page';
}

const TWEET_ORIGIN = {
  community_archive: 'Tweet from the Community Archive',
  read_pick: 'Tweet from the Community Archive',
  twitter_bookmark: 'Tweet from your Twitter bookmarks',
  twitter_like: 'Tweet from your Twitter likes',
};

// The first line of a reference's card (Peter, 2026-10-13): what it is
// and where it came from, in a plain sentence.
export function sourceLine(item) {
  const kind = referenceKind(item);
  if (kind === 'video') return 'Video from YouTube';
  if (kind === 'tweet') return TWEET_ORIGIN[item.source];
  if (item.source === 'web_clip') {
    const host = hostOf(item.url);
    return host ? `Page from ${host}` : 'Saved page';
  }
  if (item.source === 'news_pick') {
    const host = hostOf(item.url);
    return host ? `Article from ${host}` : 'Article';
  }
  if (item.source === 'world_risk_pick') return "Item of Sentinel's digest";
  if (item.source === 'introduction') return 'Introduction';
  // A PDF the user uploaded as someone else's writing (backend
  // SOURCE_DOCUMENT): no URL, so nothing to name but the upload.
  if (item.source === 'document') return 'Document you uploaded';
  // A source this list does not know yet: its label, as the log shows it.
  return sourceLabel(item);
}

// The link out of a reference's card, named after where it goes. The
// tweet's label matches the gleaning card's.
export function sourceLinkLabel(item) {
  const kind = referenceKind(item);
  if (kind === 'tweet') return 'Twitter ↗';
  if (kind === 'video') return 'YouTube ↗';
  return 'Open page ↗';
}

// Sources whose author is a byline (a name, or a site), not an @handle
// (the backend's BYLINE_SOURCES).
export const BYLINE_SOURCES = ['web_clip', 'document', 'introduction'];

// Tweets carry an @handle, after the display name when the archive has
// one (#435); a page's or a document's author is a byline or the site.
export function authorLabel(item) {
  if (!item.author_handle) return null;
  if (BYLINE_SOURCES.includes(item.source)) return item.author_handle;
  return item.author_name
    ? `${item.author_name} @${item.author_handle}`
    : `@${item.author_handle}`;
}

// Bubble reads a node; hand it a reference in node clothing. The title
// takes the thread-name slot so the first line of the text stays in the
// body (a tweet has no title and its first line is the card heading).
export function asCardNode(item) {
  return {
    id: item.id,
    preview: item.preview || '',
    thread_name: item.title || '',
    created_at: item.posted_at || item.fetched_at,
    child_count: 0,
  };
}

// The extension stores the article title separately AND Readability often
// keeps it as the first heading of the text. Show it once: drop a leading
// heading line that repeats the title.
export function bodyWithoutTitle(item) {
  const content = item.content || '';
  if (!item.title) return content;
  // Whole first line: a lazy `.+?` here matched one character and the
  // comparison never succeeded, so the title showed twice.
  const m = content.match(/^\s*#{1,6}[ \t]+([^\n]+?)[ \t]*(?:\n|$)/);
  if (m && m[1].trim().toLowerCase() === item.title.trim().toLowerCase()) {
    return content.slice(m[0].length);
  }
  return content;
}

const YOUTUBE_HOSTS = new Set(['youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtube-nocookie.com']);
const YOUTUBE_ID_RE = /^[A-Za-z0-9_-]{11}$/;

// "1h2m3s", "90s", "90" → seconds; anything else → 0.
function startSeconds(t) {
  if (!t) return 0;
  if (/^\d+$/.test(t)) return parseInt(t, 10);
  const m = t.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/);
  if (!m || !m[0]) return 0;
  return (parseInt(m[1] || 0, 10) * 3600) + (parseInt(m[2] || 0, 10) * 60) + parseInt(m[3] || 0, 10);
}

// A web clip of a YouTube watch page: { id, start } for the player
// (start in seconds when the saved URL carried t=). Null for everything
// else, including channel pages and playlists without a video.
export function youtubeVideo(item) {
  if (!item || item.source !== 'web_clip' || !item.url) return null;
  let u;
  try { u = new URL(item.url); } catch (e) { return null; }
  if (!YOUTUBE_HOSTS.has(u.hostname.toLowerCase())) return null;
  let id = null;
  if (u.hostname.toLowerCase() === 'youtu.be') {
    id = u.pathname.slice(1).split('/')[0];
  } else if (u.pathname === '/watch') {
    id = u.searchParams.get('v');
  } else {
    const m = u.pathname.match(/^\/(?:embed|shorts|live|v)\/([^/]+)/);
    id = m ? m[1] : null;
  }
  if (!id || !YOUTUBE_ID_RE.test(id)) return null;
  return { id, start: startSeconds(u.searchParams.get('t') || u.searchParams.get('start')) };
}
