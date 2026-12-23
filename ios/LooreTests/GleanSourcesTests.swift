import XCTest
@testable import Loore

/// Glean's sources in the app (NEWS_GLEAN_V1, experimental, PR #817 on the web):
/// the user's fields and what they decide, the routes, the home card's row, the
/// thread's Glean and its list, the article picks' cards, the bookmark, and
/// Account's "What Glean reads". Without the experiment's fields the app is as
/// before: one source, People, on the tweets' route.
final class GleanSourcesModelTests: XCTestCase {
    static let threeSources = #"""
        [{"key": "people", "name": "People"}, {"key": "news", "name": "News"},
         {"key": "world_risks", "name": "World risks"}]
        """#

    func testWithoutTheExperimentNothingChanges() throws {
        let user = try decode(CurrentUser.self, #"{"id": 5, "glean_available": true, "glean_enabled": true}"#)
        XCTAssertNil(user.gleanSources)
        XCTAssertNil(user.gleanSourceChoices)
        let caps = UserCapabilities(user: user)
        XCTAssertTrue(caps.gleanEnabled)
        XCTAssertEqual(caps.gleanSources.map(\.key), ["people"], "People alone, as Glean always was")
        XCTAssertEqual(caps.gleanSource, "people")
        XCTAssertFalse(caps.choosesGleanSource)
        XCTAssertEqual(GleanSources.label(sources: caps.gleanSources, key: caps.gleanSource), "Glean")
        XCTAssertEqual(GleanSources.path(caps.gleanSource, nodeId: 20), "/api/read/from-node/20")
        XCTAssertTrue(HomeView.cardSources(caps).isEmpty, "the Glean card has no row of sources")

        let off = UserCapabilities(user: try decode(CurrentUser.self, #"{"id": 5, "glean_enabled": false}"#))
        XCTAssertFalse(off.gleanEnabled)
        XCTAssertTrue(off.gleanSources.isEmpty)
        XCTAssertNil(off.gleanSource)
    }

    func testTheExperimentsFields() throws {
        let user = try decode(CurrentUser.self, """
        {"id": 5, "glean_enabled": true, "glean_sources": \(Self.threeSources), "glean_source": "news",
         "glean_source_choices": [
           {"key": "people", "name": "People", "available": true, "ticked": true, "note": null},
           {"key": "news", "name": "News", "available": true, "ticked": true, "note": null},
           {"key": "world_risks", "name": "World risks", "available": false, "ticked": true,
            "note": "Needs a Sentinel sign-in (flask news-sentinel-login)."}]}
        """)
        XCTAssertEqual(user.gleanSources?.map(\.key), ["people", "news", "world_risks"])
        XCTAssertEqual(user.gleanSource, "news")
        XCTAssertEqual(user.gleanSourceChoices?.count, 3)
        XCTAssertEqual(user.gleanSourceChoices?[2].available, false)
        XCTAssertEqual(user.gleanSourceChoices?[2].note, "Needs a Sentinel sign-in (flask news-sentinel-login).")
        XCTAssertNil(user.gleanSourceChoices?[0].note)
        let caps = UserCapabilities(user: user)
        XCTAssertTrue(caps.gleanEnabled)
        XCTAssertTrue(caps.choosesGleanSource)
        XCTAssertEqual(caps.gleanSource, "news")
        XCTAssertEqual(HomeView.cardSources(caps).map(\.name), ["People", "News", "World risks"])
    }

    func testOneSourceGleansItWithThePlainButton() throws {
        let user = try decode(CurrentUser.self, #"""
            {"id": 5, "glean_enabled": true, "glean_sources": [{"key": "news", "name": "News"}], "glean_source": null}
            """#)
        let caps = UserCapabilities(user: user)
        XCTAssertTrue(caps.gleanEnabled)
        XCTAssertFalse(caps.choosesGleanSource, "no list and no row with one source")
        XCTAssertEqual(caps.gleanSource, "news", "the first enabled one while the user has not chosen")
        XCTAssertEqual(GleanSources.label(sources: caps.gleanSources, key: caps.gleanSource), "Glean")
        XCTAssertEqual(GleanSources.path(caps.gleanSource, nodeId: 20), "/api/read/news/from-node/20")
        XCTAssertTrue(HomeView.cardSources(caps).isEmpty)
    }

    func testNoEnabledSourceIsNoGlean() throws {
        let user = try decode(CurrentUser.self, #"{"id": 5, "glean_enabled": true, "glean_sources": []}"#)
        let caps = UserCapabilities(user: user)
        XCTAssertFalse(caps.gleanEnabled, "Glean with nothing to glean shows nothing")
        XCTAssertNil(caps.gleanSource)
    }

    func testAChoiceNoLongerOfferedFallsBackToTheFirst() throws {
        let user = try decode(CurrentUser.self, #"""
            {"id": 5, "glean_enabled": true, "glean_source": "world_risks",
             "glean_sources": [{"key": "people", "name": "People"}, {"key": "news", "name": "News"}]}
            """#)
        XCTAssertEqual(UserCapabilities(user: user).gleanSource, "people")
    }

    func testASourceTheAppDoesNotKnowIsLeftOut() throws {
        let user = try decode(CurrentUser.self, #"""
            {"id": 5, "glean_enabled": true, "glean_source": "books",
             "glean_sources": [{"key": "books", "name": "Books"}, {"key": "news"}, {"name": "No key"}]}
            """#)
        let caps = UserCapabilities(user: user)
        XCTAssertEqual(caps.gleanSources, [GleanSourceRow(key: "news", name: "News")], "a missing name is the app's own")
        XCTAssertEqual(caps.gleanSource, "news")
    }

    func testRoutesAndLabels() {
        XCTAssertEqual(GleanSources.path(nil, nodeId: 7), "/api/read/from-node/7")
        XCTAssertEqual(GleanSources.path("people", nodeId: 7), "/api/read/from-node/7")
        XCTAssertEqual(GleanSources.path("news", nodeId: 7), "/api/read/news/from-node/7")
        XCTAssertEqual(GleanSources.path("world_risks", nodeId: 7), "/api/read/world-risks/from-node/7")
        let two = [GleanSourceRow(key: "people"), GleanSourceRow(key: "world_risks")]
        XCTAssertEqual(GleanSources.label(sources: two, key: "world_risks"), "Glean: World risks")
        XCTAssertEqual(GleanSources.label(sources: two, key: "people"), "Glean: People")
        XCTAssertEqual(GleanSources.label(sources: [GleanSourceRow(key: "people")], key: "people"), "Glean")
    }

    func testTheWaitingLines() throws {
        let answer = try decode(GleanSourcesAnswer.self, #"""
            {"sources": [{"key": "people", "name": "People", "waiting": "1,240 tweets, last day"},
                         {"key": "news", "name": "News", "waiting": "635 articles, last day"},
                         {"key": "world_risks", "name": "World risks", "waiting": ""}],
             "selected": "news"}
            """#)
        XCTAssertEqual(answer.selected, "news")
        XCTAssertEqual(answer.lines, ["people": "1,240 tweets, last day", "news": "635 articles, last day"],
                       "an empty line shows the name alone")
    }

    func testAGleansPromptIsTaggedGlean() {
        XCTAssertEqual(BubblePreview.promptLabel("read"), "Glean")
        XCTAssertEqual(BubblePreview.promptLabel("read_thread"), "Glean")
        XCTAssertEqual(BubblePreview.promptLabel("read_news"), "Glean: News")
        XCTAssertEqual(BubblePreview.promptLabel("read", severalSources: true), "Glean: People")
        XCTAssertEqual(BubblePreview.promptLabel("read_thread", severalSources: true), "Glean: People")
        XCTAssertEqual(BubblePreview.promptLabel("read_news", severalSources: true), "Glean: News")
        XCTAssertEqual(BubblePreview.promptLabel("read_world_risks"), "Glean: World risks")
        XCTAssertEqual(BubblePreview.promptLabel("voice"), "Voice")
    }

    @MainActor
    func testTheNounsOfAPick() {
        XCTAssertEqual(GleanSources.pickNoun(kind: "read"), "tweet")
        XCTAssertEqual(GleanSources.pickNoun(kind: "news"), "article")
        XCTAssertEqual(GleanSources.pickNoun(kind: "risk"), "item")
        XCTAssertEqual(GleanSources.pickNoun(kind: nil), "tweet")
        XCTAssertEqual(ThreadModel.gleaningsSubline(picks: 2, noun: "article"),
                       "2 articles from today, chosen for what you said.")
        XCTAssertEqual(ThreadModel.gleaningsSubline(picks: 1, noun: "item"), "1 item from today, chosen for what you said.")
        XCTAssertEqual(ThreadModel.gleaningsSubline(picks: 3), "3 tweets from today, chosen for what you said.")
    }
}

/// A news or World risks gleaning's reply: what it read, and its source.
final class GleanSourcesReplyTests: XCTestCase {
    func testANewsRepliesWindow() throws {
        let node = try decode(NodeDetail.self, #"""
            {"id": 32, "content": "Two worth your time.", "node_type": "llm", "glean_source": "news",
             "news_window": {"articles": 600, "feeds": 40, "steps": 2, "step1": "score", "shortlisted": 120,
                             "sent": 120, "with_text": 80, "description_only": 40, "cut": 3, "failed_batches": 1,
                             "window_start": "2026-12-02T07:00:00Z", "window_end": "2026-12-03T07:00:00Z"}}
            """#)
        XCTAssertEqual(node.gleanSource, "news")
        let window = try XCTUnwrap(node.newsWindow)
        XCTAssertNil(node.worldRisksWindow)
        XCTAssertEqual(NewsWindowLine.text(window),
                       "600 articles of the last day. 120 kept after they were scored; 80 read in full, "
                       + "40 from their description only. 3 left out for length (still to read next time). "
                       + "1 scoring batches failed.")
        XCTAssertEqual(NewsWindowLine.text(NewsWindow(articles: 1200, steps: 1)), "1,200 articles of the last day.")
        XCTAssertEqual(NewsWindowLine.text(NewsWindow(articles: 50, steps: 2, step1: "shortlist", shortlisted: 9,
                                                      withText: 9, descriptionOnly: 0)),
                       "50 articles of the last day. 9 kept after they were shortlisted; 9 read in full, "
                       + "0 from their description only.")
        XCTAssertNil(NewsWindowLine.text(NewsWindow(articles: 0)))
    }

    func testAWorldRisksRepliesWindowNamesSentinel() throws {
        let node = try decode(NodeDetail.self, #"""
            {"id": 33, "content": "One.", "node_type": "llm", "glean_source": "world_risks",
             "world_risks_window": {"articles": 410, "shortlisted": 90, "sent": 90, "step1": "score",
                                    "failed_batches": 0, "digest_date": "2026-12-02", "via": "Sentinel",
                                    "site": "https://sentinel.example"}}
            """#)
        let window = try XCTUnwrap(node.worldRisksWindow)
        XCTAssertNil(node.newsWindow)
        XCTAssertEqual(WorldRisksWindowLine.text(window),
                       "410 items of the digest of 2026-12-02. 90 kept after they were scored; 90 read with Sentinel's summary.")
        XCTAssertEqual(WorldRisksWindowLine.via(window), "via Sentinel")
        XCTAssertEqual(window.site, "https://sentinel.example")
        XCTAssertEqual(WorldRisksWindowLine.text(NewsWindow(articles: 5)), "5 items.")
    }
}

/// The pick card of an article (news_pick, world_risk_pick): outlet byline, what
/// Loore read, the verdict nouns, the bookmark.
@MainActor
final class GleanArticleCardTests: XCTestCase {
    private func quote(_ json: String) throws -> ResolvedQuotes.QuotedExternal {
        try decode(ResolvedQuotes.QuotedExternal.self, json)
    }

    func testAnArticlePickCarriesWhatLooreReadAndWhetherItIsSaved() throws {
        let resolved = try decode(ResolvedQuotes.self, #"""
            {"has_quotes": true, "quotes": {}, "external_quotes": {"51": {
              "id": 51, "content": "The article's text.", "source": "news_pick", "title": "A bridge reopens",
              "author_name": "The Daily Example", "url": "https://www.example.org/bridge", "user_id": 5,
              "posted_at": "2026-12-03T06:00:00Z", "recommendation_kind": "news", "saved": false,
              "loore_read": {"mode": "text", "chars": 4812, "reason": null, "via": null,
                             "discussion_url": null, "site": null}}}}
            """#)
        let card = try XCTUnwrap(resolved.externalQuotes.values[51] ?? nil)
        XCTAssertEqual(card.saved, false)
        XCTAssertEqual(card.looreRead?.label, "What Loore read · 4,812 characters")
        XCTAssertNil(card.looreRead?.discussionURL)
        XCTAssertEqual(ExternalQuoteBubble.byline(card).name, "A bridge reopens")
        XCTAssertEqual(ExternalQuoteBubble.byline(card).handle, "The Daily Example", "the outlet, not the site")
        XCTAssertTrue(ExternalQuoteBubble.isPickKind(card.recommendationKind))

        let noOutlet = try quote(#"{"id": 52, "content": "x", "source": "news_pick", "title": "T", "url": "https://www.example.org/a"}"#)
        XCTAssertEqual(ExternalQuoteBubble.byline(noOutlet).handle, "example.org")
        let olderServer = try quote(#"{"id": 53, "content": "x", "source": "read_pick", "author_handle": "ann"}"#)
        XCTAssertNil(olderServer.saved)
        XCTAssertNil(olderServer.looreRead)
    }

    func testWhatLooreReadInPlainWords() throws {
        let description = try decode(LooreRead.self, #"""
            {"mode": "description", "chars": 210, "reason": "this site does not allow programs to read its pages"}
            """#)
        XCTAssertEqual(description.label,
                       "What Loore read · the outlet's description only: this site does not allow programs to read its pages.")
        XCTAssertEqual(LooreRead(mode: "description").label, "What Loore read · the outlet's description only.")
        let summary = try decode(LooreRead.self, #"""
            {"mode": "summary", "chars": 300, "via": "Sentinel", "discussion_url": "https://forum.example/t/1",
             "site": "https://sentinel.example"}
            """#)
        XCTAssertEqual(summary.label, "Summary by Sentinel")
        XCTAssertEqual(summary.siteURL?.absoluteString, "https://sentinel.example")
        XCTAssertEqual(summary.discussionURL?.absoluteString, "https://forum.example/t/1")
        XCTAssertNil(LooreRead(mode: "text", site: "https://sentinel.example").siteURL, "only a summary links Sentinel")
        XCTAssertNil(LooreRead(mode: "other").label)
    }

    func testTheVerdictsNameTheItem() {
        XCTAssertEqual(PickVerdict.label(.tweet, "good", noun: "article"), "Good article")
        XCTAssertEqual(PickVerdict.label(.tweet, "bad", noun: "item"), "Bad item")
        XCTAssertEqual(PickVerdict.label(.tweet, "good"), "Good tweet")
        XCTAssertEqual(PickVerdict.label(.pick, "good", noun: "article"), "Good pick")
        XCTAssertEqual(PickVerdict.partTitle(.tweet, noun: "article"), "The article")
        XCTAssertEqual(PickVerdict.partTitle(.intro, noun: "article"), "The intro")
        // The request still says "tweet" for the item's own verdict.
        XCTAssertEqual(PickVerdict.body(.tweet, "good", marks: .init()), ["tweet": .string("good")])
    }

    /// Every gleaning's pick has the bookmark, tweet picks included, for every
    /// Glean user, as on the web since #817 (not behind the experiment's switch).
    func testWhereThePickCardHasTheBookmark() {
        XCTAssertTrue(ExternalQuoteBubble.showsSaveBookmark(kind: "news"))
        XCTAssertTrue(ExternalQuoteBubble.showsSaveBookmark(kind: "risk"))
        XCTAssertTrue(ExternalQuoteBubble.showsSaveBookmark(kind: "read"), "a tweet pick too, outside the experiment")
        XCTAssertFalse(ExternalQuoteBubble.showsSaveBookmark(kind: "quote"), "a reference a reply quoted is no pick")
        XCTAssertFalse(ExternalQuoteBubble.showsSaveBookmark(kind: nil))
    }

    func testTheReferencePageNamesAPicksSource() throws {
        XCTAssertEqual(ReferenceUtils.sourceLine(source: "news_pick", url: "https://www.example.org/a"),
                       "Article from example.org")
        XCTAssertEqual(ReferenceUtils.sourceLine(source: "news_pick", url: nil), "Article")
        XCTAssertEqual(ReferenceUtils.sourceLine(source: "world_risk_pick", url: "https://x.example/1"),
                       "Item of Sentinel's digest")
        XCTAssertEqual(ReferenceUtils.sourceLabel(source: "news_pick", url: nil), "Article")
        XCTAssertEqual(ReferenceUtils.sourceLabel(source: "world_risk_pick", url: nil), "Item")
        let item = try decode(ExternalItem.self, #"""
            {"id": 51, "source": "world_risk_pick", "loore_read": {"mode": "summary", "chars": 300,
             "discussion_url": "https://forum.example/t/1"}}
            """#)
        XCTAssertEqual(item.looreRead?.label, "Summary by Sentinel")
        XCTAssertEqual(item.looreRead?.discussionURL?.absoluteString, "https://forum.example/t/1")
        XCTAssertNil(try decode(ExternalItem.self, #"{"id": 3, "source": "web_clip"}"#).looreRead)
    }

    func testTheBookmarkSavesAndTakesBack() async throws {
        StubURLProtocol.install { request in
            request.httpMethod == "POST"
                ? .json(200, #"{"saved": true, "id": 51, "source": "web_clip"}"#)
                : .json(200, #"{"saved": false, "id": 51, "source": "news_pick"}"#)
        }
        defer { StubURLProtocol.reset() }
        let api = makeStubbedClient()
        let saved = try await PickSaveBookmark.send(itemId: 51, save: true, api: api)
        XCTAssertEqual(saved, PickSaveAnswer(saved: true, id: 51, source: "web_clip"))
        let back = try await PickSaveBookmark.send(itemId: 51, save: false, api: api)
        XCTAssertFalse(back.saved)
        XCTAssertEqual(StubURLProtocol.requests.map { "\($0.httpMethod ?? "") \($0.url?.path ?? "")" },
                       ["POST /api/external/items/51/save", "DELETE /api/external/items/51/save"])
    }

    func testABookmarkRefusedSaysWhy() async throws {
        StubURLProtocol.install { _ in .json(409, #"{"error": "It is in your references already.", "id": 60}"#) }
        defer { StubURLProtocol.reset() }
        do {
            _ = try await PickSaveBookmark.send(itemId: 51, save: true, api: makeStubbedClient())
            XCTFail("a 409 throws")
        } catch let error as APIError {
            XCTAssertEqual(error.userMessage(fallback: PickSaveBookmark.failureText), "It is in your references already.")
        }
    }
}

/// The thread page: Glean names its source, the list beside it chooses one, "Glean
/// again" repeats the reply's source, and each source posts to its own route.
@MainActor
final class GleanSourcesThreadTests: StubbedAppTestCase {
    private func useUser(sources: [String]?, chosen: String? = nil) throws {
        var fields = #""glean_available":true,"glean_enabled":true"#
        if let sources {
            let rows = sources.map { #"{"key":"\#($0)","name":"\#(GleanSources.names[$0] ?? $0)"}"# }
            fields += #","glean_sources":[\#(rows.joined(separator: ","))]"#
            fields += #","glean_source":\#(chosen.map { "\"\($0)\"" } ?? "null")"#
        }
        let user = try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":false,
         "preferred_model":"claude-opus-4.6","default_privacy_level":"private","default_ai_usage":"chat",
         "voice_mode_enabled":true,"timezone":"UTC",\(fields)}
        """)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
    }

    private static let entry = """
    {"id":20,"content":"I keep going back and forth on the battery idea.","node_type":"user",
     "user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat",
     "child_count":0,"children":[],"ancestors":[],"glean_thread":GLEAN}
    """
    private static let voiceRoot = """
    {"id":10,"content":"","node_type":"user","user_id":5,"ai_usage":"chat","privacy_level":"private",
     "is_system_prompt":true,"prompt_key":"voice"}
    """
    private static let newsPrompt = """
    {"id":31,"content":"","node_type":"user","user_id":5,"ai_usage":"chat","privacy_level":"private",
     "is_system_prompt":true,"prompt_key":"read_news"}
    """
    private static let newsReply = """
    {"id":32,"content":"Two worth your time.","node_type":"llm","llm_model":"gpt-5.6-luna",
     "user":{"id":3,"username":"gpt-5.6-luna"},"parent_user_id":5,"privacy_level":"private","ai_usage":"chat",
     "llm_task_status":"completed","tool_calls_meta":[{"name":"_live"}],"glean_source":"news",
     "news_window":{"articles":600,"steps":1},"child_count":0,"children":[],
     "ancestors":[\(voiceRoot),\(newsPrompt)],"glean_thread":true}
    """

    private func load(_ id: Int, _ json: String) async -> ThreadModel {
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            if path == "/api/nodes/\(id)" { return .json(200, json) }
            if path.hasPrefix("/api/read/"), request.httpMethod == "POST" {
                return .json(202, #"{"llm_node_id":41,"task_id":"t"}"#)
            }
            if path == "/api/dashboard/user" {
                let sent = (request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) }
                            as? [String: Any])?["glean_source"] as? String ?? "people"
                return .json(200, """
                {"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"glean_enabled":true,
                 "glean_sources":[{"key":"people","name":"People"},{"key":"news","name":"News"},
                                  {"key":"world_risks","name":"World risks"}],"glean_source":"\(sent)"}}
                """)
            }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: id, awaitLLM: nil, app: app)
        await model.load()
        return model
    }

    private func posted(_ path: String) async -> Bool {
        for _ in 0..<40 {
            if StubURLProtocol.requests.contains(where: {
                $0.httpMethod == "POST" && $0.url?.path(percentEncoded: true) == path
            }) { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return false
    }

    func testWithoutTheExperimentGleanIsAsBefore() async throws {
        try useUser(sources: nil)
        let model = await load(20, Self.entry.replacingOccurrences(of: "GLEAN", with: "true"))
        XCTAssertTrue(model.readActions(craftMode: false))
        XCTAssertEqual(model.readLabel, "Glean")
        XCTAssertEqual(model.readTitle, ThreadModel.gleanTitle)
        XCTAssertEqual(model.gleanSources.count, 1)
        model.gleanHere()
        let done = await posted("/api/read/from-node/20")
        XCTAssertTrue(done, "the tweets' route")
    }

    func testGleanNamesTheChosenSourceAndPostsToItsRoute() async throws {
        try useUser(sources: ["people", "news", "world_risks"], chosen: "news")
        let model = await load(20, Self.entry.replacingOccurrences(of: "GLEAN", with: "true"))
        XCTAssertEqual(model.groupSource, "news")
        XCTAssertEqual(model.readLabel, "Glean: News")
        XCTAssertEqual(model.readTitle, GleanSources.titles["news"])
        model.gleanHere()
        let done = await posted("/api/read/news/from-node/20")
        XCTAssertTrue(done)
    }

    func testChoosingASourceRemembersItAndGleanThenReadsIt() async throws {
        try useUser(sources: ["people", "news", "world_risks"], chosen: "people")
        let model = await load(20, Self.entry.replacingOccurrences(of: "GLEAN", with: "true"))
        XCTAssertEqual(model.readLabel, "Glean: People")
        model.chooseGleanSource("world_risks")
        XCTAssertEqual(model.readLabel, "Glean: World risks", "at once")
        XCTAssertEqual(app.capabilities.gleanSource, "world_risks", "every screen follows at once")
        var saved = false
        for _ in 0..<40 where !saved {
            saved = StubURLProtocol.requests.contains { $0.httpMethod == "PUT" && $0.url?.path == "/api/dashboard/user" }
            if !saved { try await Task.sleep(nanoseconds: 50_000_000) }
        }
        XCTAssertTrue(saved)
        XCTAssertEqual(body(of: "PUT /api/dashboard/user")?["glean_source"] as? String, "world_risks")
        model.gleanHere()
        let done = await posted("/api/read/world-risks/from-node/20")
        XCTAssertTrue(done)
    }

    func testGleanAgainRepeatsTheRepliesSource() async throws {
        try useUser(sources: ["people", "news"], chosen: "people")
        let model = await load(32, Self.newsReply)
        XCTAssertTrue(model.isReadReply)
        XCTAssertTrue(model.readActions(craftMode: false))
        XCTAssertEqual(model.groupSource, "news", "the reply's source, not the remembered one")
        XCTAssertEqual(model.readLabel, "Glean: News")
        XCTAssertEqual(model.gleaningsSubline, nil, "no picks quoted in this reply")
        XCTAssertEqual(model.node?.newsWindow?.articles, 600)
        model.gleanHere()
        let done = await posted("/api/read/news/from-node/32")
        XCTAssertTrue(done)
    }

    /// Review of #823: under an older People gleaning Glean reads People while the
    /// user's source is News. Tapping the checked People row (to close the list)
    /// changes nothing, as on the web; another row is saved as the user's source.
    func testTheCheckedRowOfTheListSavesNothing() async throws {
        try useUser(sources: ["people", "news", "world_risks"], chosen: "news")
        let peopleReply = """
        {"id":34,"content":"A quiet day.","node_type":"llm","llm_model":"gpt-5.6-luna",
         "user":{"id":3,"username":"gpt-5.6-luna"},"parent_user_id":5,"privacy_level":"private","ai_usage":"chat",
         "llm_task_status":"completed","tool_calls_meta":[{"name":"_live"}],"glean_source":"people","read_reply":true,
         "child_count":0,"children":[],"ancestors":[\(Self.voiceRoot)],"glean_thread":true}
        """
        let model = await load(34, peopleReply)
        XCTAssertEqual(model.groupSource, "people")
        XCTAssertEqual(model.userSource, "news")
        model.gleanSourceListChose("people")
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertFalse(StubURLProtocol.requests.contains { $0.httpMethod == "PUT" }, "nothing saved")
        XCTAssertEqual(app.capabilities.gleanSource, "news", "the user's source stays News")
        XCTAssertEqual(model.groupSource, "people")

        model.gleanSourceListChose("world_risks")
        XCTAssertEqual(model.groupSource, "world_risks")
        XCTAssertEqual(app.capabilities.gleanSource, "world_risks")
        var saved = false
        for _ in 0..<40 where !saved {
            saved = StubURLProtocol.requests.contains { $0.httpMethod == "PUT" && $0.url?.path == "/api/dashboard/user" }
            if !saved { try await Task.sleep(nanoseconds: 50_000_000) }
        }
        XCTAssertEqual(body(of: "PUT /api/dashboard/user")?["glean_source"] as? String, "world_risks")
    }

    func testANewsEntryIsGleansEntryOnlyWhileTheUserHasNews() async throws {
        let entry = """
        {"id":31,"content":"","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
         "ai_usage":"chat","is_system_prompt":true,"prompt_key":"read_news","child_count":0,"children":[],
         "ancestors":[],"glean_thread":false}
        """
        try useUser(sources: ["people", "news"], chosen: "people")
        let withNews = await load(31, entry)
        XCTAssertTrue(withNews.isGleanEntry)
        XCTAssertEqual(withNews.groupSource, "news", "a news entry gleans news")
        XCTAssertTrue(withNews.readActions(craftMode: false))

        try useUser(sources: nil)
        let withoutExperiment = await load(31, entry)
        XCTAssertFalse(withoutExperiment.isGleanEntry, "with the experiment off it is an ordinary prompt")
        XCTAssertFalse(withoutExperiment.readActions(craftMode: false))
    }

    func testTheMenuGleansTheUsersSourceOrTheOneItNames() async throws {
        try useUser(sources: ["people", "news", "world_risks"], chosen: "news")
        let model = await load(20, Self.entry.replacingOccurrences(of: "GLEAN", with: "false"))
        XCTAssertFalse(model.readActions(craftMode: false), "a Reflect thread: Glean is in the ⋯ menu")
        XCTAssertTrue(model.offersGleanInMenu(owned: true, deleted: false, isSystemPrompt: false, aiUsage: .chat))
        model.gleanFromMenu(under: 20)
        let news = await posted("/api/read/news/from-node/20")
        XCTAssertTrue(news, "the user's source")
    }

    func testTheMenusEntryForASourceGleansItAndRemembersIt() async throws {
        try useUser(sources: ["people", "news", "world_risks"], chosen: "news")
        let model = await load(20, Self.entry.replacingOccurrences(of: "GLEAN", with: "false"))
        model.gleanFromMenu(under: 20, source: "world_risks")
        let done = await posted("/api/read/world-risks/from-node/20")
        XCTAssertTrue(done)
        XCTAssertEqual(app.capabilities.gleanSource, "world_risks")
        XCTAssertEqual(model.userSource, "world_risks")
    }

    func testTheWaitingLinesAreKeptForEveryGleanControl() async throws {
        try useUser(sources: ["people", "news"], chosen: "people")
        StubURLProtocol.install { request in
            request.url?.path == "/api/read/sources"
                ? .json(200, #"{"sources":[{"key":"people","name":"People","waiting":"tweets, last day"},{"key":"news","name":"News","waiting":"635 articles, last day"}],"selected":"people"}"#)
                : .json(200, "{}")
        }
        XCTAssertNil(app.gleanWaiting)
        app.refreshGleanWaiting()
        app.refreshGleanWaiting()  // one request at a time
        for _ in 0..<40 where app.gleanWaiting == nil { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertEqual(app.gleanWaiting?["news"], "635 articles, last day")
        XCTAssertEqual(StubURLProtocol.requests.filter { $0.url?.path == "/api/read/sources" }.count, 1)

        // A failed answer keeps the last one.
        StubURLProtocol.install { _ in .json(500, #"{"error":"x"}"#) }
        app.refreshGleanWaiting()
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(app.gleanWaiting?["people"], "tweets, last day")
    }
}

/// Account's "What Glean reads": a switch per source, and the server's rule.
@MainActor
final class GleanSourcesAccountTests: StubbedAppTestCase {
    private func useUser(choices: String?, gleanEnabled: Bool = true) throws {
        let extra = choices.map { #","glean_sources":[{"key":"people","name":"People"}],"glean_source_choices":\#($0)"# } ?? ""
        let user = try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"glean_enabled":\(gleanEnabled)\(extra)}
        """)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
    }

    private static let choices = #"""
        [{"key":"people","name":"People","available":true,"ticked":true,"note":null},
         {"key":"news","name":"News","available":true,"ticked":false,"note":null},
         {"key":"world_risks","name":"World risks","available":false,"ticked":true,
          "note":"Needs a Sentinel sign-in (flask news-sentinel-login)."}]
        """#

    func testOnlyInsideTheExperimentAndWhileGleanIsOn() throws {
        try useUser(choices: nil)
        XCTAssertNil(AccountModel(app: app).gleanSourceChoices, "no row outside the experiment")
        try useUser(choices: Self.choices, gleanEnabled: false)
        XCTAssertNil(AccountModel(app: app).gleanSourceChoices, "no row with Glean off")
        try useUser(choices: Self.choices)
        XCTAssertEqual(AccountModel(app: app).gleanSourceChoices?.map(\.key), ["people", "news", "world_risks"])
    }

    func testTheLastSourceLooreCanOfferStaysOn() throws {
        let choices = try decode([GleanSourceChoice].self, Self.choices)
        // World risks is on but not offered (no Sentinel sign-in): People is the last one.
        XCTAssertTrue(AccountModel.isLastSource(choices[0], in: choices))
        XCTAssertFalse(AccountModel.isLastSource(choices[1], in: choices), "an unticked one is never locked")
        XCTAssertFalse(AccountModel.isLastSource(choices[2], in: choices), "one not offered is not counted")
        var two = choices
        two[1].ticked = true
        XCTAssertFalse(AccountModel.isLastSource(two[0], in: two))
    }

    func testTheSwitchSendsTheListThatStaysOn() throws {
        let choices = try decode([GleanSourceChoice].self, Self.choices)
        XCTAssertEqual(AccountModel.tickedSources(choices, switching: "news", on: true), ["people", "news", "world_risks"])
        XCTAssertEqual(AccountModel.tickedSources(choices, switching: "people", on: false), ["world_risks"])
    }

    /// Review of #823: a source the app does not know has no switch, but a save
    /// sends it on while it is on, so the app never switches it off; the lock
    /// counts it as the server does.
    func testASaveKeepsASourceTheAppDoesNotKnow() async throws {
        try useUser(choices: #"""
            [{"key":"people","name":"People","available":true,"ticked":true,"note":null},
             {"key":"news","name":"News","available":true,"ticked":true,"note":null},
             {"key":"books","name":"Books","available":true,"ticked":true,"note":null}]
            """#)
        let model = AccountModel(app: app)
        XCTAssertEqual(model.gleanSourceChoices?.map(\.key), ["people", "news"], "no switch for Books")
        StubURLProtocol.install { _ in .json(200, #"{"user":{"id":5,"username":"seowriter","glean_enabled":true}}"#) }
        await model.saveGleanSources(switching: "news", on: false)
        let sent = try XCTUnwrap(body(of: "PUT /api/dashboard/user"))
        XCTAssertEqual(sent["glean_sources"] as? [String], ["people", "books"])
    }

    func testTheLockCountsASourceTheAppDoesNotKnow() throws {
        try useUser(choices: #"""
            [{"key":"people","name":"People","available":true,"ticked":true,"note":null},
             {"key":"news","name":"News","available":true,"ticked":false,"note":null},
             {"key":"books","name":"Books","available":true,"ticked":true,"note":null}]
            """#)
        let model = AccountModel(app: app)
        let people = try XCTUnwrap(model.gleanSourceChoices?.first)
        XCTAssertFalse(model.isLastGleanSource(people), "Books is on too, so People may go off")
        try useUser(choices: #"""
            [{"key":"people","name":"People","available":true,"ticked":true,"note":null},
             {"key":"books","name":"Books","available":false,"ticked":true,"note":null}]
            """#)
        let alone = AccountModel(app: app)
        XCTAssertTrue(alone.isLastGleanSource(try XCTUnwrap(alone.gleanSourceChoices?.first)),
                      "a source Loore cannot offer does not count")
    }

    func testSavingSendsTheListAndARefusalSaysWhy() async throws {
        try useUser(choices: Self.choices)
        let model = AccountModel(app: app)
        StubURLProtocol.install { _ in .json(400, #"{"error":"Tick at least one source, or turn Glean off."}"#) }
        await model.saveGleanSources(switching: "news", on: true)
        let sent = try XCTUnwrap(body(of: "PUT /api/dashboard/user"))
        XCTAssertEqual(sent["glean_sources"] as? [String], ["people", "news", "world_risks"])
        XCTAssertEqual(model.gleanSourcesError, "Tick at least one source, or turn Glean off.")
        XCTAssertFalse(model.isSaving("glean_sources"))
    }
}
