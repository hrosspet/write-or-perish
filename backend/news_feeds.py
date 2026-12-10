"""The feeds the news collector reads (NEWS_GLEAN_V1, experimental;
utils/news_feeds.py).

Most of the feeds marked "sentinel" below come from the English-language
RSS feeds of Sentinel's news collector (collect/news/rss/config.ts in
SentinelTeam/sentinel-monitor), used under its MIT licence:

    MIT License

    Copyright (c) 2026 Sentinel

    Permission is hereby granted, free of charge, to any person obtaining
    a copy of this software and associated documentation files (the
    "Software"), to deal in the Software without restriction, including
    without limitation the rights to use, copy, modify, merge, publish,
    distribute, sublicense, and/or sell copies of the Software, and to
    permit persons to whom the Software is furnished to do so, subject to
    the following conditions:

    The above copyright notice and this permission notice shall be
    included in all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
    EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
    MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
    NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
    LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
    OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
    WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Left out of Sentinel's list: its Google Alerts feeds, its feeds in other
languages than English, and the state-run outlets it keeps as a record of
what a state publishes (RT, RT Russia, ECNS), which is a monitoring
purpose and not a reading one. The feeds marked "loore" were added here:
general world news, science, technology and AI research.

Each entry: ``key`` (stable, stored on NewsItem.feed_key), ``title``
(shown as the article card's byline and in the prompt's list), ``url``,
``source`` ("sentinel" or "loore"), and optionally:

- ``enabled`` (default True): False keeps the source out of every run
  (`flask news-fetch --feed KEY` still reads it, to try it);
- ``kind`` (default "feed", an RSS or Atom document): "hn_algolia" (Hacker
  News stories through the public Algolia API, with ``min_points``) or
  "wikipedia_current_events" (Wikipedia's Current events portal through
  the public MediaWiki API);
- ``text_from_feed``: the feed carries the text itself (an abstract, a
  forum post); it is the article's text for the news glean's second
  step, and the page is never fetched;
- ``max_items`` (default NEWS_MAX_ITEMS_PER_FEED): the most articles taken
  from one run;
- ``lang`` (default "en") and ``utc_offset_hours`` (for a feed that writes
  dates without a time zone).

Every source was fetched once when it was added; one that did not answer,
or whose newest article was months old, is not listed.
"""

NEWS_FEEDS = [
    # ── AI labs and research ────────────────────────────────────────────
    {"key": "openai", "title": "OpenAI",
     "url": "https://openai.com/news/rss.xml", "source": "sentinel"},
    {"key": "deepmind", "title": "Google DeepMind",
     "url": "https://deepmind.google/blog/rss.xml", "source": "sentinel"},
    {"key": "google-ai", "title": "Google AI Blog",
     "url": "https://blog.google/technology/ai/rss/", "source": "sentinel"},
    {"key": "microsoft-research", "title": "Microsoft Research",
     "url": "https://www.microsoft.com/en-us/research/feed/",
     "source": "sentinel"},
    {"key": "huggingface", "title": "Hugging Face",
     "url": "https://huggingface.co/blog/feed.xml", "source": "loore"},
    {"key": "bair", "title": "Berkeley AI Research",
     "url": "https://bair.berkeley.edu/blog/feed.xml", "source": "loore"},
    {"key": "import-ai", "title": "Import AI",
     "url": "https://importai.substack.com/feed", "source": "loore"},
    {"key": "simonwillison", "title": "Simon Willison",
     "url": "https://simonwillison.net/atom/everything/",
     "source": "sentinel"},

    # ── Technology press ────────────────────────────────────────────────
    {"key": "techcrunch-ai", "title": "TechCrunch AI",
     "url": "https://techcrunch.com/category/artificial-intelligence/feed/",
     "source": "sentinel"},
    {"key": "theverge-ai", "title": "The Verge AI",
     "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
     "source": "sentinel"},
    {"key": "arstechnica", "title": "Ars Technica",
     "url": "https://feeds.arstechnica.com/arstechnica/technology-lab",
     "source": "sentinel"},
    {"key": "mit-tech-review", "title": "MIT Technology Review",
     "url": "https://www.technologyreview.com/feed/", "source": "sentinel"},
    {"key": "wired-ai", "title": "Wired AI",
     "url": "https://www.wired.com/feed/tag/ai/latest/rss",
     "source": "sentinel"},
    {"key": "bbc-technology", "title": "BBC Technology",
     "url": "https://feeds.bbci.co.uk/news/technology/rss.xml",
     "source": "loore"},
    {"key": "the-register", "title": "The Register",
     "url": "https://www.theregister.com/headlines.atom", "source": "loore"},
    # The stories of the last day with at least 10 points (the front page
    # feed it replaces held only the 30 on the page at the time).
    {"key": "hacker-news", "title": "Hacker News",
     "url": "https://hn.algolia.com/api/v1/search_by_date",
     "kind": "hn_algolia", "min_points": 10, "max_items": 300,
     "source": "loore"},
    # Forum posts: the frontpage posts with at least 30 karma; the feed
    # carries each post, which is its text.
    {"key": "lesswrong", "title": "LessWrong",
     "url": "https://www.lesswrong.com/feed.xml?view=frontpage-rss"
            "&karmaThreshold=30",
     # Ten whole posts whatever the query says; one very long post made
     # the feed 2.9 MB (2026-12-04), over the 2 MB default. 8 MB is about
     # three times that.
     "max_bytes": 8 * 1024 * 1024,
     "text_from_feed": True, "source": "loore"},
    {"key": "ea-forum", "title": "EA Forum",
     "url": "https://forum.effectivealtruism.org/feed.xml?view=frontpage-rss"
            "&karmaThreshold=30",
     "text_from_feed": True, "source": "loore"},

    # ── Science ─────────────────────────────────────────────────────────
    {"key": "nature", "title": "Nature",
     "url": "https://www.nature.com/nature.rss", "source": "loore"},
    {"key": "science-news", "title": "Science",
     "url": "https://www.science.org/rss/news_current.xml",
     "source": "loore"},
    {"key": "quanta", "title": "Quanta Magazine",
     "url": "https://www.quantamagazine.org/feed/", "source": "loore"},
    {"key": "new-scientist", "title": "New Scientist",
     "url": "https://www.newscientist.com/feed/home/", "source": "loore"},
    {"key": "bbc-science", "title": "BBC Science",
     "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
     "source": "loore"},
    {"key": "guardian-science", "title": "The Guardian Science",
     "url": "https://www.theguardian.com/science/rss", "source": "loore"},
    {"key": "global-biodefense", "title": "Global Biodefense",
     "url": "https://globalbiodefense.com/feed/", "source": "sentinel"},

    # ── World ───────────────────────────────────────────────────────────
    {"key": "bbc-world", "title": "BBC World",
     "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "source": "loore"},
    {"key": "guardian-world", "title": "The Guardian World",
     "url": "https://www.theguardian.com/world/rss", "source": "loore"},
    {"key": "npr", "title": "NPR News",
     "url": "https://feeds.npr.org/1001/rss.xml", "source": "loore"},
    {"key": "aljazeera", "title": "Al Jazeera English",
     "url": "https://www.aljazeera.com/xml/rss/all.xml", "source": "loore"},
    {"key": "nyt-world", "title": "The New York Times World",
     "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml",
     "source": "loore"},
    {"key": "dw", "title": "DW",
     "url": "https://rss.dw.com/rdf/rss-en-all", "source": "loore"},
    # Wikipedia's Current events portal, today and yesterday: one article
    # per event, linked to the news source it cites.
    {"key": "wikipedia-current-events", "title": "Wikipedia Current events",
     "url": "https://en.wikipedia.org/w/api.php",
     "kind": "wikipedia_current_events", "source": "loore"},
    {"key": "un-news", "title": "UN News",
     "url": "https://news.un.org/feed/subscribe/en/news/all/rss.xml",
     "source": "sentinel"},
    {"key": "whitehouse", "title": "White House presidential actions",
     "url": "https://www.whitehouse.gov/presidential-actions/feed/",
     "source": "sentinel"},
    {"key": "scmp-china", "title": "SCMP China",
     "url": "https://www.scmp.com/rss/91/feed", "source": "sentinel"},
    {"key": "indian-express", "title": "Indian Express",
     "url": "https://indianexpress.com/section/india/feed/",
     "source": "sentinel"},
    {"key": "ndtv", "title": "NDTV",
     "url": "https://feeds.feedburner.com/ndtvnews-top-stories",
     "source": "sentinel"},
    {"key": "times-of-india", "title": "Times of India",
     "url": "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms",
     "source": "sentinel"},
    {"key": "moscow-times", "title": "The Moscow Times",
     "url": "https://www.themoscowtimes.com/rss/news", "source": "sentinel"},
    {"key": "disaster-philanthropy", "title": "Disaster Philanthropy",
     "url": "https://disasterphilanthropy.org/feed/", "source": "sentinel"},

    # ── Security ────────────────────────────────────────────────────────
    {"key": "cisa", "title": "CISA advisories",
     "url": "https://www.cisa.gov/cybersecurity-advisories/all.xml",
     "source": "sentinel"},
    {"key": "checkpoint-research", "title": "Check Point Research",
     "url": "https://research.checkpoint.com/feed/", "source": "sentinel"},
    {"key": "bbc-cyber", "title": "BBC cyber attacks",
     "url": "https://www.bbc.com/news/topics/cp3mvpdp1r2t/rss.xml",
     "source": "sentinel"},

    # ── Off by default ──────────────────────────────────────────────────
    # arXiv's new submissions in AI, machine learning, language and
    # statistical learning: about 750 a day. One request per run (arXiv
    # asks for at most one every 3 seconds); the abstract is the text, and
    # the paper's page is never fetched.
    {"key": "arxiv-ai", "title": "arXiv (AI, ML, NLP)",
     "url": "https://rss.arxiv.org/rss/cs.AI+cs.LG+cs.CL+stat.ML",
     "text_from_feed": True, "max_items": 200, "enabled": False,
     "source": "loore"},
]


def enabled_feeds():
    """The sources a run reads: those not switched off."""
    return [feed for feed in NEWS_FEEDS if feed.get("enabled", True)]


# Sources whose feed is their text: their pages are never fetched.
TEXT_FROM_FEED_KEYS = frozenset(
    feed["key"] for feed in NEWS_FEEDS if feed.get("text_from_feed"))
