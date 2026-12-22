import api from '../api';

// Glean's sources (NEWS_GLEAN_V1, experimental): People (the Community
// Archive's tweets, Glean as it has always been), News (the last day of
// news articles) and World risks (the Sentinel monitor's digest). The
// server sends `glean_sources` (the enabled ones, in order) and
// `glean_source` (the chosen one) only inside the experiment; without
// them the one source is People, exactly as before.

export const PEOPLE = 'people';
export const NEWS = 'news';
export const WORLD_RISKS = 'world_risks';

export const SOURCE_NAMES = {
  [PEOPLE]: 'People',
  [NEWS]: 'News',
  [WORLD_RISKS]: 'World risks',
};

// What each source is, in one line (the tooltip of its name on the home
// page's Glean card).
export const SOURCE_ABOUT = {
  [PEOPLE]: "Today's tweets from the Community Archive, where people share their Twitter archives.",
  [NEWS]: 'The last day of articles from news sites, blogs and forums.',
  [WORLD_RISKS]: "The Sentinel monitor's selection: the news its forecasters flag as bearing "
    + 'on large-scale risks.',
};

// The prompt a glean of each source attaches: its entry offers the Glean
// controls, set to that source.
export const SOURCE_OF_PROMPT_KEY = {
  read: PEOPLE,
  read_thread: PEOPLE,
  read_news: NEWS,
  read_world_risks: WORLD_RISKS,
};

// What a press does, per source (the tooltip of the Glean button). The
// People wording is Peter's (2026-10-13).
export const GLEAN_TITLES = {
  [PEOPLE]: "Loore reads today's Community Archive tweets and shows you those relevant "
    + 'for this thread.',
  [NEWS]: 'Read the last day of news against this thread, your profile and your intentions',
  [WORLD_RISKS]: "Read the Sentinel monitor's latest digest against this thread, your "
    + 'profile and your intentions',
};

// What a screen opened from the Glean card asks, everybody and whatever
// they have written before, with a line on what Glean does with the answer
// (Peter's words, 2026-12-22).
export const GLEAN_QUESTION = 'What are you up to today?';
const LOOKED_THROUGH = {
  [PEOPLE]: "today's tweets",
  [NEWS]: "today's news",
  [WORLD_RISKS]: 'the latest world risks',
};
export const gleanLine = (source) => (
  `Loore looks through ${LOOKED_THROUGH[source] || LOOKED_THROUGH[PEOPLE]} for what `
  + 'could help. After Loore replies, press Glean.');

// What a gleaning's picks are called by the source it read (the iPhone's
// `GleanSources.pickNoun(source:)`): a tweet, an article, an item.
const PICK_NOUN_OF_SOURCE = { [NEWS]: 'article', [WORLD_RISKS]: 'item' };
export const pickNounOfSource = (source) => PICK_NOUN_OF_SOURCE[source] || 'tweet';

/** "2 articles from today, chosen for what you said." */
export const gleaningsSubline = (picks, source) => {
  const noun = pickNounOfSource(source);
  return `${picks} ${picks === 1 ? noun : `${noun}s`} from today, chosen for what you said.`;
};

/** The tag a glean's prompt card wears: "Glean: News", "Glean: World
 * risks", and for People "Glean: People" when the viewer has several
 * sources (*several*), else plain "Glean": with one source there is
 * nothing to tell apart, and "People" is a name they have not met.
 * Null for any other prompt. */
export const gleanPromptTag = (promptKey, several = false) => {
  const source = SOURCE_OF_PROMPT_KEY[promptKey];
  if (!source) return null;
  if (source === PEOPLE && !several) return 'Glean';
  return `Glean: ${SOURCE_NAMES[source]}`;
};

/** The sources the Glean menus offer *user*: [{key, name}]. */
export const gleanSourcesOf = (user) => {
  if (!user) return [];
  if (Array.isArray(user.glean_sources)) return user.glean_sources;
  return user.glean_enabled ? [{ key: PEOPLE, name: SOURCE_NAMES[PEOPLE] }] : [];
};

/** The source the Glean button gleans: the user's choice while it is
 * offered, else the first one; null without any. */
export const chosenSource = (user, sources = gleanSourcesOf(user)) => {
  const keys = sources.map((s) => s.key);
  if (user && keys.includes(user.glean_source)) return user.glean_source;
  return keys[0] || null;
};

/** The button's label: plain "Glean" with one source, else its name. */
export const gleanLabel = (sources, key) => {
  if (sources.length < 2) return 'Glean';
  const found = sources.find((s) => s.key === key);
  return `Glean: ${found ? found.name : SOURCE_NAMES[key] || ''}`;
};

/** The route that starts a glean of *source* under *nodeId*. */
export const gleanPath = (source, nodeId) => {
  if (source === NEWS) return `/read/news/from-node/${nodeId}`;
  if (source === WORLD_RISKS) return `/read/world-risks/from-node/${nodeId}`;
  return `/read/from-node/${nodeId}`;
};

/**
 * Remember *key* as the user's source: at once on the page (setUser),
 * then on the server, whose answer replaces the user. A failed save
 * leaves the page's choice for this visit.
 */
export const saveGleanSource = (key, setUser) => {
  if (setUser) setUser((prev) => (prev ? { ...prev, glean_source: key } : prev));
  return Promise.resolve(api.put('/dashboard/user', { glean_source: key }))
    .then((res) => {
      if (setUser && res && res.data && res.data.user) setUser(res.data.user);
    })
    .catch(() => {});
};
