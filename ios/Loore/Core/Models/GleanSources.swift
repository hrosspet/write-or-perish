import Foundation

// Glean's sources (NEWS_GLEAN_V1, experimental; web `utils/gleanSources.js`,
// backend `utils/glean_sources.py`): People (the Community Archive's tweets,
// Glean as it has always been), News (the last day of news articles) and World
// risks (the Sentinel monitor's digest). The server sends `glean_sources` (the
// enabled ones, in order), `glean_source` (the chosen one) and
// `glean_source_choices` (Account's switches) only inside the experiment;
// without them the one source is People, exactly as before.

/// One source the Glean menus offer: `{key, name}` in `glean_sources`.
struct GleanSourceRow: Decodable, Equatable, Hashable, Sendable {
    var key: String
    var name: String

    enum CodingKeys: String, CodingKey { case key, name }

    init(key: String, name: String? = nil) {
        self.key = key
        self.name = name ?? GleanSources.names[key] ?? key
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let key: String = c.tolerant(.key, default: "")
        let name: String? = c.tolerant(.name)
        self.init(key: key, name: (name?.isEmpty ?? true) ? nil : name)
    }
}

/// One of Account's "What Glean reads" switches (`glean_source_choices`): every
/// source, whether Loore can offer it (`available`; World risks needs a Sentinel
/// sign-in), whether it is on, and why it is not offered (`note`).
struct GleanSourceChoice: Decodable, Equatable, Hashable, Sendable {
    var key: String
    var name: String
    var available: Bool
    var ticked: Bool
    var note: String?

    enum CodingKeys: String, CodingKey { case key, name, available, ticked, note }

    init(key: String, name: String? = nil, available: Bool = true, ticked: Bool = false, note: String? = nil) {
        self.key = key
        self.name = name ?? GleanSources.names[key] ?? key
        self.available = available
        self.ticked = ticked
        self.note = note
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let key: String = c.tolerant(.key, default: "")
        let name: String? = c.tolerant(.name)
        let note: String? = c.tolerant(.note)
        self.init(key: key, name: (name?.isEmpty ?? true) ? nil : name,
                  available: c.tolerant(.available, default: false), ticked: c.tolerant(.ticked, default: false),
                  note: (note?.isEmpty ?? true) ? nil : note)
    }
}

/// `GET /api/read/sources`: each enabled source with what a glean of it would read
/// ("635 articles, last day"), and the one the Glean button gleans.
struct GleanSourcesAnswer: Decodable, Sendable {
    struct Row: Decodable, Sendable {
        var key: String
        var waiting: String

        enum CodingKeys: String, CodingKey { case key, waiting }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            key = c.tolerant(.key, default: "")
            waiting = c.tolerant(.waiting, default: "")
        }
    }

    var sources: [Row]
    var selected: String?

    enum CodingKeys: String, CodingKey { case sources, selected }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sources = c.tolerant(.sources, default: [])
        selected = c.tolerant(.selected)
    }

    /// `{key: line}`, empty lines left out (the menu then shows the name alone).
    var lines: [String: String] {
        var out: [String: String] = [:]
        for row in sources where !row.key.isEmpty && !row.waiting.isEmpty { out[row.key] = row.waiting }
        return out
    }
}

enum GleanSources {
    static let people = "people"
    static let news = "news"
    static let worldRisks = "world_risks"
    /// The server's order (`glean_sources.ORDER`).
    static let order = [people, news, worldRisks]

    static let names: [String: String] = [people: "People", news: "News", worldRisks: "World risks"]

    /// What each source is, in one line (the web's tooltip on the home card's
    /// words; here the line under each switch in Account and the VoiceOver hint).
    static let about: [String: String] = [
        people: "Today's tweets from the Community Archive, where people share their Twitter archives.",
        news: "The last day of articles from news sites, blogs and forums.",
        worldRisks: "The Sentinel monitor's selection: the news its forecasters flag as bearing on large-scale risks.",
    ]

    /// What a press of Glean does, for News and World risks (web `GLEAN_TITLES`);
    /// People keeps the thread page's own two hints (first glean, glean again).
    static let titles: [String: String] = [
        news: "Read the last day of news against this thread, your profile and your intentions",
        worldRisks: "Read the Sentinel monitor's latest digest against this thread, your profile and your intentions",
    ]

    /// What the Voice screen's Glean does, for VoiceOver (web VoicePage `GLEAN_WHAT`).
    static let voiceHints: [String: String] = [
        people: "Find today's tweets worth your time, from what you have said so far",
        news: "Find today's news worth your time, from what you have said so far",
        worldRisks: "Find what in the Sentinel monitor's latest digest is worth your time, from what you have said so far",
    ]

    /// The heading of a fresh Text or Voice screen opened from Home's Glean card
    /// (the owner's words, 2026-12-22; web `GLEAN_QUESTION`).
    static let question = "What are you up to today?"

    /// The quiet line under that question, by the chosen source (web `gleanLine`).
    static func line(_ source: String?) -> String {
        let what = switch source {
        case news: "today's news"
        case worldRisks: "the latest world risks"
        default: "today's tweets"
        }
        return "Loore looks through \(what) for what could help. After Loore replies, press Glean."
    }

    /// The prompt a glean of each source attaches: its entry offers Glean, set to
    /// that source (web `SOURCE_OF_PROMPT_KEY`).
    static let sourceOfPromptKey: [String: String] = [
        "read": people, "read_thread": people, "read_news": news, "read_world_risks": worldRisks,
    ]

    /// A news or World risks glean refused before any model call: nothing in the
    /// source yet, or the thread has gleaned all of it (web VoicePage
    /// `OTHER_SOURCE_REFUSALS`). The Voice screen shows it and stays.
    static let otherSourceRefusals: Set<String> = [
        "news_glean_empty", "news_glean_done", "world_risks_empty", "world_risks_done",
    ]
    /// The toast when such a refusal comes without the server's words.
    static let nothingNewText = "Nothing new to glean there yet."

    /// The sources the Glean menus offer the user (web `gleanSourcesOf`): the
    /// server's list inside the experiment, else People while Glean is on. A
    /// source the app has no route for is left out.
    static func sources(sent: [GleanSourceRow]?, gleanEnabled: Bool) -> [GleanSourceRow] {
        if let sent { return sent.filter { order.contains($0.key) } }
        return gleanEnabled ? [GleanSourceRow(key: people)] : []
    }

    /// The source the Glean button gleans (web `chosenSource`): the user's choice
    /// while it is offered, else the first one; nil without any.
    static func chosen(_ choice: String?, among sources: [GleanSourceRow]) -> String? {
        if let choice, sources.contains(where: { $0.key == choice }) { return choice }
        return sources.first?.key
    }

    /// The button's label (web `gleanLabel`): plain "Glean" with one source, else
    /// "Glean: <name>".
    static func label(sources: [GleanSourceRow], key: String?) -> String {
        guard sources.count > 1 else { return "Glean" }
        let name = sources.first { $0.key == key }?.name ?? key.flatMap { names[$0] } ?? ""
        return "Glean: \(name)"
    }

    /// The route that starts a glean of `source` under `nodeId` (web `gleanPath`).
    static func path(_ source: String?, nodeId: Int) -> String {
        switch source {
        case news: return APIPath.readNewsFromNode(nodeId)
        case worldRisks: return APIPath.readWorldRisksFromNode(nodeId)
        default: return APIPath.readFromNode(nodeId)
        }
    }

    /// A gleaning's pick kinds (backend `reference_log.PICK_KINDS`): a tweet of
    /// People, an article of News, an item of World risks.
    static let pickKinds: Set<String> = ["read", "news", "risk"]

    /// How a pick's verdicts and counts name the picked thing, by its kind (web
    /// ExternalQuoteBubble `PICK_NOUN`).
    static func pickNoun(kind: String?) -> String {
        switch kind {
        case "news": return "article"
        case "risk": return "item"
        default: return "tweet"
        }
    }

    /// The same noun by the source a gleaning read (`glean_source` on its reply).
    static func pickNoun(source: String?) -> String {
        switch source {
        case news: return "article"
        case worldRisks: return "item"
        default: return "tweet"
        }
    }

    /// The tag a glean's prompt entry wears in a card. Users know the feature as
    /// Glean; the tag names the source: "Glean: News", "Glean: World risks", and
    /// for People "Glean: People" when the viewer has several sources (`several`),
    /// else plain "Glean" (one source: nothing to tell apart).
    static func promptTag(_ promptKey: String, several: Bool = false) -> String? {
        switch sourceOfPromptKey[promptKey] {
        case people? where !several: return "Glean"
        case let source?: return "Glean: \(names[source] ?? source)"
        case nil: return nil
        }
    }
}

/// What Loore read of a glean's pick of an article (`loore_read`, backend
/// `news_glean.loore_read_fields`): the article's text, the outlet's description
/// only (with why), or for a World risks item Sentinel's summary.
struct LooreRead: Decodable, Equatable, Hashable, Sendable {
    var mode: String
    var chars: Int
    var reason: String?
    var via: String?
    var discussionUrl: String?
    var site: String?

    enum CodingKeys: String, CodingKey {
        case mode, chars, reason, via, site
        case discussionUrl = "discussion_url"
    }

    init(mode: String, chars: Int = 0, reason: String? = nil, via: String? = nil, discussionUrl: String? = nil,
         site: String? = nil) {
        self.mode = mode
        self.chars = chars
        self.reason = reason
        self.via = via
        self.discussionUrl = discussionUrl
        self.site = site
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mode = c.tolerant(.mode, default: "")
        chars = c.flexibleInt(.chars) ?? 0
        reason = c.tolerant(.reason)
        via = c.tolerant(.via)
        discussionUrl = c.tolerant(.discussionUrl)
        site = c.tolerant(.site)
    }

    /// The line's words (web `looreReadLabel`); nil for a mode the app does not know.
    var label: String? {
        switch mode {
        case "text":
            return "What Loore read · \(jsLocaleNumber(chars)) characters"
        case "description":
            let why = (reason?.isEmpty ?? true) ? "" : ": \(reason ?? "")"
            return "What Loore read · the outlet's description only\(why)."
        case "summary":
            return "Summary by Sentinel"
        default:
            return nil
        }
    }

    /// Sentinel's site, linked as "via Sentinel" after a summary's line.
    var siteURL: URL? {
        guard mode == "summary", let site, !site.isEmpty else { return nil }
        return URL(string: site)
    }

    var discussionURL: URL? {
        guard let discussionUrl, !discussionUrl.isEmpty else { return nil }
        return URL(string: discussionUrl)
    }
}

/// `POST` / `DELETE /api/external/items/<id>/save`: the bookmark on a glean's pick.
struct PickSaveAnswer: Decodable, Equatable, Sendable {
    var saved: Bool
    var id: Int?
    var source: String?

    enum CodingKeys: String, CodingKey { case saved, id, source }

    init(saved: Bool, id: Int? = nil, source: String? = nil) {
        self.saved = saved
        self.id = id
        self.source = source
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        saved = c.tolerant(.saved, default: false)
        id = c.flexibleInt(.id)
        source = c.tolerant(.source)
    }
}
