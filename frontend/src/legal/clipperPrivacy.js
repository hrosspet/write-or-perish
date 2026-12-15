// The text of /clipper-privacy: the privacy page of the Chrome extension
// "Loore Clipper", linked from its Chrome Web Store listing and from its
// Options page. All of the page's words are here; pages/ClipperPrivacyPage
// only lays them out, in the look of the public /terms page.
//
// Shape: `sections` in order, each { heading, body }. A heading of null
// shows no heading. `body` holds blocks in order: a string is a
// paragraph, an array of strings is a bulleted list. The contact address
// and any https://loore.org/... address in a block become links.
//
// Every sentence states what the code does (extension/, and the server's
// routes/external.py, utils/api_tokens.py, tasks/embeddings.py,
// tasks/external_digest.py, tasks/llm_completion.py). When the code
// changes, change this text in the same commit, and the store listing
// (extension/store/listing.md) with it.

export const CONTACT_EMAIL = 'info@loore.org';

// Google's required statement (Chrome Web Store User Data Policy), word
// for word; it stays the page's last paragraph.
export const LIMITED_USE_STATEMENT = (
  'The use of information received from the Loore Clipper adheres to the '
  + 'Chrome Web Store User Data Policy, including the Limited Use requirements.');

const clipperPrivacy = {
  documentTitle: 'Loore Clipper privacy — Loore',
  heading: 'Loore Clipper privacy',
  intro: [
    'Loore Clipper is a Chrome extension. It saves the page you are reading '
    + 'to your own Loore account, as a reference. This page says what the '
    + 'extension reads, what it sends, what it keeps, and what Loore does '
    + 'with a saved page. Loore\'s general terms and privacy text are at '
    + 'https://loore.org/terms.',
  ],
  sections: [
    {
      heading: 'When the extension reads a page',
      body: [
        'Only when you press its keyboard shortcut (Alt+Shift+L or '
        + 'Alt+Shift+K) or a button in its toolbar popup. It then reads the '
        + 'tab in front of you, and no other.',
        'On a press it runs its page reader once, in that tab. Between '
        + 'presses it runs nothing on the pages you visit: it does not '
        + 'record which pages you open and keeps no history of them.',
        'It loads no code from the internet. All its code is in the '
        + 'extension, including the two libraries it uses to read a page '
        + '(Mozilla Readability and Turndown).',
      ],
    },
    {
      heading: 'What it sends, and to whom',
      body: [
        'Each press sends one request to your Loore account at loore.org, '
        + 'and to nobody else. The request holds:',
        [
          'the page\'s address;',
          'its title, and its author and date when the page gives them;',
          'its main text, as Markdown, up to 100,000 characters;',
          'any text you had selected on the page, placed at the top as a quote;',
          'for a post on x.com: its text, author and time, a quoted post, '
          + 'link cards, image descriptions and links, and whether the '
          + 'author\'s account shows the lock of a protected account;',
          'for a PDF: its address and title only, not its text;',
          'the extension\'s token, which tells Loore which account the page '
          + 'is for.',
        ],
        'The extension\'s requests never carry your browser\'s Loore '
        + 'sign-in.',
        'Two other requests exist. When you connect the extension, it sends '
        + 'Loore a one-time code and a one-time secret and receives its '
        + 'token. When you press Test connection in its Options, it sends the '
        + 'token, and Loore answers with your username and the number of '
        + 'pages you have clipped.',
      ],
    },
    {
      heading: 'What it keeps in your browser',
      body: [
        'In Chrome\'s storage on this computer (not synced): the token, the '
        + 'Loore address you chose, the Loore username it connected as, and '
        + 'the result of your last press (the page\'s address and title, and '
        + 'whether it was saved). Each press replaces the last result.',
        'While you connect the extension, it keeps a one-time secret in '
        + 'Chrome\'s memory, never on disk. The secret is deleted when the '
        + 'connection succeeds, is not used after 15 minutes, and is gone '
        + 'when the browser closes.',
        'Removing the extension removes what it kept.',
      ],
    },
    {
      heading: 'Permissions',
      body: [
        [
          'activeTab: to read the current tab when you press.',
          'scripting: to run the extension\'s page reader in that tab; and, '
          + 'while you connect, a small script on Loore\'s own connect page.',
          'storage: for what it keeps, listed above.',
          'Access to loore.org: to send the page to your Loore account.',
        ],
        'Two optional addresses, staging.loore.org and localhost:3001, are '
        + 'for people who test Loore itself. Chrome asks before either is '
        + 'used. The extension sends nothing to any other address.',
      ],
    },
    {
      heading: 'Connecting the extension',
      body: [
        'Connect to Loore opens Loore\'s connect page in a tab. After you '
        + 'press Connect there, Loore makes a token for the extension. The '
        + 'token is listed on your References page as "Chrome clipper, '
        + 'connected" with its date, and you can revoke it there at any '
        + 'time. Loore stores only a hash of the token.',
        'The token can add a page to your references, replace a saved '
        + 'page\'s text with a longer copy of the same page, and ask for your '
        + 'username and the number of pages you have clipped. It can also '
        + 'ask Loore to save the page at a link, in which case Loore\'s '
        + 'server opens that public link itself; the extension does not use '
        + 'this. The token cannot read your entries or the text of your '
        + 'references.',
        'If External references are off in your account, the connect page '
        + 'offers a button that turns them on and connects.',
      ],
    },
    {
      heading: 'What Loore does with a saved page',
      body: [
        'A saved page becomes a reference in your Loore account. Its text is '
        + 'encrypted at rest. Its address, title and author are stored '
        + 'unencrypted, so your list of references can be shown. Loore stores '
        + 'the address without its #fragment and without common tracking '
        + 'parameters.',
        'Only you can see your list of references. A saved page can be '
        + 'quoted in an entry, by you or in a Loore reply. Everyone who can '
        + 'open that entry can then read the quoted page: its whole saved '
        + 'text, its title and its address. So if you share such an entry or '
        + 'make it public, the page you quoted in it is shared with it.',
        'With External references off in your Account, Loore refuses every '
        + 'request from the extension and stores nothing. The pages you '
        + 'saved before stay on your References page.',
      ],
    },
    {
      heading: 'When a saved page reaches an AI provider',
      body: [
        'While External references are on and your account\'s Default AI '
        + 'usage is not None:',
        [
          'Search index: the page\'s title and up to 16,000 characters of '
          + 'its text go to OpenAI\'s embeddings model, so Loore can find the '
          + 'page by meaning. If you chose to keep to Anthropic when Loore '
          + 'asked "Use both Anthropic and OpenAI?", this does not happen.',
          'Nightly digest: on a night after your references changed, the '
          + 'title and the first 280 characters of each saved page go to an '
          + 'AI model that writes a topic map of your references. The model '
          + 'is OpenAI\'s if your own model is OpenAI\'s or you chose "Use '
          + 'both", otherwise Anthropic\'s. These requests go through the '
          + 'providers\' batch services. The AI in your conversations can '
          + 'read this topic map.',
          'Conversations: in Voice and Text mode, the AI model you chose '
          + '(Anthropic or OpenAI) can search your saved pages, read the ones '
          + 'it finds in full, and quote them in its reply.',
        ],
        'A saved page you quoted in an entry is read with that entry, in '
        + 'full: by later replies in that conversation, and by the '
        + 'background work that reads your entries to keep your profile and '
        + 'your recent context up to date. In Voice and Text mode the AI '
        + 'can also open a saved page that your recent writing names. All '
        + 'of this holds whether External references are on or off.',
        'Read aloud: if you press the speaker on a saved page, its text goes '
        + 'to OpenAI\'s speech model. This follows your Default AI usage '
        + 'only.',
        'Glean picks what to show you from tweets and news, not from your '
        + 'saved pages.',
        'With Default AI usage set to None, Loore sends nothing of your '
        + 'saved pages to any AI provider. Speech made before still plays.',
        'Loore does not mark a saved page for AI training, and its text '
        + 'is not sent as training content. If you set your account\'s '
        + 'Default AI usage to Train, the texts Loore writes about your '
        + 'writing (the topic map, your profile, your recent context) are '
        + 'marked Train like your other content, and they can draw on your '
        + 'saved pages.',
      ],
    },
    {
      heading: 'Other services',
      body: [
        'When you save a page with the extension, Loore\'s server does not '
        + 'open the page\'s address and contacts no other site. Saved pages '
        + 'are not sold and not used for advertising.',
        'When you open a saved YouTube video in Loore, YouTube\'s player '
        + 'loads in your browser, as on any page that shows a video.',
      ],
    },
    {
      heading: 'Deleting',
      body: [
        [
          'One reference: delete it on its page. It is deleted at once, with '
          + 'its search index entry and any speech made from it. Two '
          + 'exceptions: a page that Glean had also picked for you stays as '
          + 'that pick, and the topic map can name a deleted page until it '
          + 'is next rewritten.',
          'All your content: "Delete all my content" in Account hides your '
          + 'references at once and deletes them after 30 days, unless you '
          + 'cancel.',
          'Your account: "Delete my account" in Account deletes everything '
          + 'after 30 days; signing in before then restores it.',
        ],
        'Copies in Loore\'s backups are erased within 30 days after the '
        + 'deletion.',
        'To stop the extension at once, revoke its token on your References '
        + 'page. Removing the extension does not delete the pages you saved.',
      ],
    },
    {
      heading: 'Contact',
      body: [
        `Questions about this page or your data: ${CONTACT_EMAIL}.`,
      ],
    },
    {
      heading: null,
      body: [LIMITED_USE_STATEMENT],
    },
  ],
};

export default clipperPrivacy;
