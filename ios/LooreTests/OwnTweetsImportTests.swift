import XCTest
@testable import Loore

// Your own tweets from the Community Archive, as entries (A.184; Peter,
// 2026-12-11: "yes, but we need to explain the choice"), on the iPhone as on
// the web: the Import card for an account whose X account Loore knows, a
// fetch that names no handle and opens the X archive's dialog with the new
// tweets, the confirm to the Community Archive's route, and the References
// card's question before saving one's own tweets as references.

@MainActor
final class OwnTweetsImportTests: StubbedAppTestCase {
    private let fetched = #"""
    {"import_token":"ca-1","source":"community_archive","handle":"alice_x",
     "total_tweets":4,"original_count":3,"reply_count":1,"skipped_retweets":1,
     "total_tokens":40,"original_tokens":30,"total_size":160,
     "new_count":3,"held_count":0,"capped":false,"max_tweets":10000}
    """#

    func testTheUserCarriesTheHandleLooreKnows() throws {
        let user = try decode(CurrentUser.self, #"{"id":5,"username":"s","own_tweets_handle":"alice_x"}"#)
        XCTAssertEqual(user.ownTweetsHandle, "alice_x")
        XCTAssertNil(try decode(CurrentUser.self, #"{"id":5,"username":"s"}"#).ownTweetsHandle)
    }

    func testTheFilePickersLeaveTheArchiveOut() {
        XCTAssertEqual(ImportKind.fileKinds, [.claude, .chatgpt, .markdown, .twitter])
        XCTAssertTrue(ImportKind.communityArchive.isTweets)
        XCTAssertTrue(ImportKind.twitter.isTweets)
        XCTAssertFalse(ImportKind.markdown.isTweets)
    }

    func testTheWordsAreTheWebs() {
        XCTAssertEqual(OwnTweetsText.title, "Your tweets from the Community Archive")
        XCTAssertEqual(OwnTweetsText.explainedLead + OwnTweetsText.explainedLink + OwnTweetsText.explainedTail,
                       "Bring in your own tweets as entries. Loore treats them as your writing: they shape your profile and intentions, and the AI reads them like anything else you wrote. If you only want to search and quote them, save them as references on the References page instead.")
        XCTAssertEqual(OwnTweetsText.source("alice_x"),
                       "Loore reads the tweets of @alice_x, your X account, from the open Community Archive. The archive has only what was uploaded to it, so it may miss your newest tweets. Import Tweets below, with the archive file X lets you download, brings in everything up to the day you downloaded it.")
        XCTAssertEqual(OwnTweetsText.choiceTitle, "These are your own tweets")
        XCTAssertEqual(OwnTweetsText.choiceText,
                       "As references, Loore can search and quote them, and they stay out of your profile. As entries, on the Import page, they also shape your profile and intentions.")
        XCTAssertEqual(OwnTweetsText.saveAsReferences, "Save as references")
        XCTAssertEqual(OwnTweetsText.importAsEntries, "Import as entries")
    }

    // Peter, 2026-12-11, on one line pointing to Connect X: "yes pls".
    func testWithoutAKnownXAccountOneLinePointsToConnectX() {
        XCTAssertEqual(OwnTweetsText.hintLead + OwnTweetsText.hintLink + OwnTweetsText.hintTail,
                       "Loore can bring in your tweets as entries once it knows your X account: connect X on your Account page.")
        XCTAssertEqual(OwnTweetsText.offer(handle: nil, signedIn: true, compact: false), .hint)
        XCTAssertEqual(OwnTweetsText.offer(handle: "", signedIn: true, compact: false), .hint)
        XCTAssertEqual(OwnTweetsText.offer(handle: "alice_x", signedIn: true, compact: false),
                       .card(handle: "alice_x"), "a known X account gets the card, not the line")
        XCTAssertEqual(OwnTweetsText.offer(handle: nil, signedIn: false, compact: false), .nothing,
                       "nothing before the account is known")
        XCTAssertEqual(OwnTweetsText.offer(handle: nil, signedIn: true, compact: true), .nothing,
                       "not in the Welcome sheet")
        XCTAssertEqual(OwnTweetsText.offer(handle: "alice_x", signedIn: true, compact: true), .nothing)
    }

    func testTheOwnHandleIsComparedWithoutAtOrCase() {
        XCTAssertTrue(OwnTweetsText.sameHandle(" @Alice_X ", "alice_x"))
        XCTAssertFalse(OwnTweetsText.sameHandle("alice_x2", "alice_x"))
        XCTAssertFalse(OwnTweetsText.sameHandle("alice_x", nil))
        XCTAssertFalse(OwnTweetsText.sameHandle("@", ""))
    }

    // Peter, 2026-12-18: replies are always imported, so the lines count them.
    func testTheDialogLinesCountOriginalsAndReplies() throws {
        let data = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(fetched.utf8)) as? [String: Any])
        let analysis = ImportAnalysis(kind: .communityArchive, raw: data)
        XCTAssertEqual(analysis.handle, "alice_x")
        XCTAssertEqual(analysis.newLine, "3 of them would be imported now.")
        let none = ImportAnalysis(kind: .communityArchive, raw: ["new_count": 0])
        XCTAssertEqual(none.newLine, "None of them would be imported now.")
        let one = ImportAnalysis(kind: .communityArchive, raw: ["new_count": 1])
        XCTAssertEqual(one.newLine, "1 of them would be imported now.")
        let held = ImportAnalysis(kind: .communityArchive, raw: ["new_count": 2241, "held_count": 5])
        XCTAssertEqual(held.newLine, "2,241 of them would be imported now. 5 are already in Loore.")
        let heldOne = ImportAnalysis(kind: .communityArchive, raw: ["new_count": 0, "held_count": 1])
        XCTAssertEqual(heldOne.newLine, "None of them would be imported now. 1 is already in Loore.")
        let capped = ImportAnalysis(kind: .communityArchive, raw: ["capped": true, "max_tweets": 10000])
        XCTAssertTrue(capped.capped)
        XCTAssertEqual(capped.capLine,
                       "Loore reads up to your newest 10,000 tweets from the archive at once, and this read reached that limit. For older ones, use Import Tweets with your X archive file.")
    }

    // The review of #890: the dialog says how far the read went and what
    // happens to tweets already in Loore (the web's words).
    func testTheDialogSaysWhatHappensToTweetsAlreadyInLoore() {
        let base: [String: Any] = ["handle": "alice_x", "total_tweets": 200, "original_count": 180, "reply_count": 20]
        func analysis(_ extra: [String: Any]) -> ImportAnalysis {
            ImportAnalysis(kind: .communityArchive, raw: base.merging(extra) { _, new in new })
        }
        XCTAssertEqual(analysis(["stopped": "end"]).readLine,
                       "Found 200 tweets of @alice_x in the Community Archive (180 original, 20 replies)")
        XCTAssertEqual(analysis(["stopped": "known_page"]).readLine,
                       "Read the 200 newest tweets of @alice_x in the Community Archive (180 original, 20 replies). Older tweets are already in Loore, so the read stopped there.")
        XCTAssertEqual(analysis(["stopped": "cap"]).readLine,
                       "Read the 200 newest tweets of @alice_x in the Community Archive (180 original, 20 replies).")
        let held = analysis(["in_loore_count": 450, "withheld_count": 450])
        XCTAssertEqual(held.inLooreLine,
                       "450 tweets already in Loore become part of this import and take the AI usage chosen here.")
        XCTAssertEqual(analysis(["in_loore_count": 1]).inLooreLine,
                       "1 tweet already in Loore becomes part of this import and takes the AI usage chosen here.")
        XCTAssertNil(analysis([:]).inLooreLine)
        XCTAssertEqual(held.withheldLine,
                       "You said no to “Start from your tweets”, so the AI has not read the 450 tweets Loore prepared for you. After this import it reads them, unless AI usage is None.")
        XCTAssertNil(analysis([:]).withheldLine)
        // The case that remains: a stop at a page without replies whose tweets
        // an archive upload or a pre-fill brought in (the server's replies_complete).
        let partial = analysis(["stopped": "known_page", "replies_complete": false])
        XCTAssertEqual(partial.repliesLine,
                       "Replies older than the point where this read stopped were not read, so older replies may be missing. To bring in all your replies, use Import Tweets with your X archive file.")
        XCTAssertNil(analysis(["stopped": "known_page", "replies_complete": true]).repliesLine)
        XCTAssertNil(analysis(["stopped": "end"]).repliesLine)
        XCTAssertNil(analysis(["stopped": "cap", "replies_complete": false]).repliesLine)
    }

    /// The review's point 4: the file importers wait while the fetch runs, and
    /// a finished fetch never replaces an open dialog.
    func testTheFileImportersWaitWhileTheFetchRuns() async {
        var release = false
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/community-archive/analyze" {
                return .json(202, #"{"task_id":"f1"}"#)
            }
            return release
                ? .json(200, #"{"status":"completed","result":{"import_token":"ca-1","handle":"alice_x"}}"#)
                : .json(200, #"{"status":"running","done":10,"total":null}"#)
        }
        let model = ImportModel(app: app)
        model.pollInterval = 0.05
        XCTAssertTrue(model.fileImportersEnabled)
        let fetching = Task { await model.fetchOwnTweets() }
        for _ in 0..<40 where !model.fetchingOwnTweets { try? await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertTrue(model.fetchingOwnTweets)
        XCTAssertFalse(model.fileImportersEnabled)
        model.openPicker(.twitter)
        XCTAssertFalse(model.showingPicker, "no file picker while the fetch runs")
        // Should a dialog be open anyway when the fetch ends, it stays.
        model.analysis = ImportAnalysis(kind: .markdown, raw: ["total_files": 1])
        release = true
        await fetching.value
        XCTAssertEqual(model.analysis?.kind, .markdown)
        XCTAssertTrue(model.fileImportersEnabled)
        model.openPicker(.twitter)
        XCTAssertTrue(model.showingPicker)
    }

    func testTheFetchNamesNoHandleAndOpensTheDialog() async {
        var polls = 0
        let fetched = self.fetched
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/community-archive/analyze" {
                return .json(202, #"{"task_id":"f1","status":"queued","handle":"alice_x"}"#)
            }
            polls += 1
            return polls == 1
                ? .json(200, #"{"status":"running","done":200,"total":null}"#)
                : .json(200, #"{"status":"completed","result":\#(fetched)}"#)
        }
        let model = ImportModel(app: app)
        model.pollInterval = 0.05
        model.includeReplies = false
        await model.fetchOwnTweets()
        XCTAssertEqual(calls.first, "POST /api/import/community-archive/analyze")
        XCTAssertTrue(calls.dropFirst().allSatisfy { $0 == "GET /api/import/status/f1" })
        let sent = StubURLProtocol.requests.first?.httpBody ?? Data()
        XCTAssertTrue(sent.isEmpty, "the fetch names no handle")
        XCTAssertEqual(model.analysis?.kind, .communityArchive)
        XCTAssertEqual(model.analysis?.importToken, "ca-1")
        XCTAssertEqual(model.analysis?.newCount, 3)
        XCTAssertEqual(model.aiUsage, .chat, "the account's AI usage, as for the archive file")
        XCTAssertFalse(model.fetchingOwnTweets)
        XCTAssertNil(model.ownTweetsMessage)
    }

    func testAFailedFetchShowsTheServersSentence() async {
        let notThere = "The Community Archive has no tweets of @alice_x. It holds only the tweets people have uploaded to it. To bring in your tweets, use Import Tweets with the archive file X lets you download."
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/community-archive/analyze" {
                return .json(202, #"{"task_id":"f1"}"#)
            }
            return .json(200, #"{"status":"failed","error":"\#(notThere)"}"#)
        }
        let model = ImportModel(app: app)
        model.pollInterval = 0.05
        await model.fetchOwnTweets()
        XCTAssertEqual(model.ownTweetsMessage, notThere)
        XCTAssertNil(model.analysis)
    }

    func testARefusedFetchShowsTheServersSentence() async {
        StubURLProtocol.install { _ in
            .json(429, #"{"error":"You fetched from the Community Archive many times today. Please try again tomorrow.","code":"too_many_fetches"}"#)
        }
        let model = ImportModel(app: app)
        await model.fetchOwnTweets()
        XCTAssertEqual(model.ownTweetsMessage,
                       "You fetched from the Community Archive many times today. Please try again tomorrow.")
        XCTAssertEqual(calls, ["POST /api/import/community-archive/analyze"])
    }

    /// Replies are always sent as included for one's own tweets, whatever the
    /// archive file's checkbox was left at; the archive file keeps its answer.
    func testTheConfirmAlwaysIncludesRepliesForOnesOwnTweets() {
        let model = ImportModel(app: app)
        model.includeReplies = false
        let own = ImportAnalysis(kind: .communityArchive, raw: ["import_token": "ca-1"])
        XCTAssertEqual(model.confirmBody(own, onDeleted: nil)["include_replies"] as? Bool, true)
        XCTAssertTrue(model.repliesIncluded(.communityArchive))
        let file = ImportAnalysis(kind: .twitter, raw: ["import_token": "tw-1"])
        XCTAssertEqual(model.confirmBody(file, onDeleted: nil)["include_replies"] as? Bool, false)
        XCTAssertFalse(model.repliesIncluded(.twitter))
    }

    func testTheConfirmSendsTheDialogsValuesToTheArchivesConfirm() async {
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/community-archive/confirm" {
                return .json(202, #"{"task_id":"i1","status":"queued","total":4}"#)
            }
            return .json(200, #"{"status":"completed","result":{"created":2,"skipped":1,"restored":0,"updated":0}}"#)
        }
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .communityArchive, raw: ["import_token": "ca-1"])
        model.importType = "single_thread"
        model.includeReplies = false
        model.pollInterval = 0.05
        await model.confirm()
        let sent = body(of: "POST /api/import/community-archive/confirm")
        XCTAssertEqual(sent?["import_token"] as? String, "ca-1")
        XCTAssertEqual(sent?["import_type"] as? String, "single_thread")
        XCTAssertEqual(sent?["include_replies"] as? Bool, true)
        XCTAssertEqual(sent?["privacy_level"] as? String, "private")
        XCTAssertEqual(sent?["ai_usage"] as? String, "chat")
        XCTAssertFalse(calls.contains("POST /api/import/twitter/confirm"))
        XCTAssertEqual(model.result?.created, 2)
    }
}
