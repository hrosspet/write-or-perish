import XCTest
import SwiftUI
@testable import Loore

/// Circles: the payloads decode, the wording is the web's, and the routes exist.
/// The fixtures are written by hand from the server's serializers
/// (backend/routes/circles.py, utils/circles.audience_for_viewer).
final class CirclesModelTests: XCTestCase {
    private let decoder = APIClient.makeDecoder()

    func testTheFlagIsOffUnlessTheServerSendsIt() throws {
        let off = try decode(CurrentUser.self, #"{"id": 1, "approved": true}"#)
        XCTAssertFalse(off.circlesEnabled)
        XCTAssertFalse(UserCapabilities(user: off).circlesEnabled)
        let on = try decode(CurrentUser.self, #"{"id": 1, "approved": true, "circles_enabled": true}"#)
        XCTAssertTrue(on.circlesEnabled)
        XCTAssertTrue(UserCapabilities(user: on).circlesEnabled)
    }

    func testCirclesDecode() throws {
        let answer = try decoder.decode(CirclesResponse.self, from: try fixture("circles.json"))
        XCTAssertEqual(answer.circles.map(\.name), ["Close friends", "Family"])
        XCTAssertEqual(answer.circles[0].members.map(\.username), ["anna", "ben"])
        XCTAssertEqual(answer.circles[0].members.map(\.onlyNew), [false, true])
        XCTAssertEqual(answer.circles[0].sharedCount, 12)
        XCTAssertTrue(answer.circles[1].members.isEmpty)
        let preview = try decode(CircleMemberPreview.self,
                                 #"{"username":"dana","circle":"Close friends","already_member":false,"shared_count":12}"#)
        XCTAssertEqual(preview.username, "dana")
        XCTAssertEqual(preview.sharedCount, 12)
        XCTAssertFalse(preview.alreadyMember)
    }

    func testSharedWithMeDecodesAndOlderPagesJoinTheirPerson() throws {
        let page = try decoder.decode(SharedWithMe.self, from: try fixture("shared_with_me.json"))
        XCTAssertEqual(page.people.map(\.username), ["anna", "emeka"])
        XCTAssertEqual(page.people[0].entries.map(\.id), [31, 22])
        XCTAssertEqual(page.people[0].entries[0].lastReplyBy, "ben")
        XCTAssertNil(page.people[0].entries[1].lastReplyBy)
        XCTAssertTrue(page.people[1].entries[0].lastReplyByMe)
        XCTAssertEqual(page.hidden, ["dana"])
        XCTAssertEqual(page.nextBefore, 22)

        let older = [SharedWithMe.Person(username: "anna", entries: [.init(id: 7, title: "Older")]),
                     SharedWithMe.Person(username: "greta", entries: [.init(id: 5, title: "Oldest")])]
        let merged = SharedWithMe.merge(page.people, older: older)
        XCTAssertEqual(merged.map(\.username), ["anna", "emeka", "greta"])
        XCTAssertEqual(merged[0].entries.map(\.id), [31, 22, 7])
    }

    func testANodeCarriesItsAudience() throws {
        let node = try decoder.decode(NodeDetail.self, from: try fixture("node_audience.json"))
        XCTAssertEqual(node.privacyLevel, .circles)
        let audience = try XCTUnwrap(node.audience)
        XCTAssertEqual(audience.entryId, 31)
        XCTAssertEqual(audience.author, "anna")
        XCTAssertFalse(audience.isAuthor)
        XCTAssertEqual(audience.readers, ["ben", "chidi", "seowriter"])
        XCTAssertTrue(audience.isEntry)
        XCTAssertEqual(audience.entryAIUsage, .chat)
        XCTAssertNil(audience.circleIds, "a circle's id never reaches a reader")
        // A node that is not shared has none.
        let plain = try decoder.decode(NodeDetail.self, from: try fixture("node_detail.json"))
        XCTAssertNil(plain.audience)
        // The author's own entry carries what it is shared with.
        let own = try decode(NodeAudience.self, """
        {"entry_id":4,"author":"seowriter","is_author":true,"readers":["ben"],"is_entry":true,
         "entry_ai_usage":"none","circle_ids":[3],"usernames":["ben"]}
        """)
        XCTAssertEqual(own.circleIds, [3])
        XCTAssertEqual(own.usernames, ["ben"])
        XCTAssertEqual(own.entryAIUsage, .off)
        // What an AI reply here would read of the viewer's own: absent = nothing.
        XCTAssertEqual(audience.aiReads, [])
        XCTAssertEqual(own.aiReads, [])
        let reads = try decode(NodeAudience.self, """
        {"entry_id":4,"author":"anna","is_author":false,"readers":["seowriter"],"is_entry":true,
         "entry_ai_usage":"chat","ai_reads":["profile","memory","to-do list"]}
        """)
        XCTAssertEqual(reads.aiReads, ["profile", "memory", "to-do list"])
        XCTAssertEqual(reads.aiReadsKey, "", "absent: no key")
        let keyed = try decode(NodeAudience.self, #"{"entry_id":4,"author":"anna","ai_reads":["profile"],"ai_reads_key":"abc"}"#)
        XCTAssertEqual(keyed.aiReadsKey, "abc")
        XCTAssertEqual(try decode(NodeAudience.self, #"{"entry_id":4,"author":"anna","ai_reads_key":7}"#).aiReadsKey, "")
        let odd = try decode(NodeAudience.self, #"{"entry_id":4,"author":"anna","ai_reads":"profile"}"#)
        XCTAssertEqual(odd.aiReads, [])
        // The edit form's answer: the prompt the thread starts from, for the author.
        let answer = try decode(NodeAudienceAnswer.self, #"{"audience":null,"thread_audience":null,"thread_path":{"count":3,"shared":true}}"#)
        XCTAssertEqual(answer.threadPath?.count, 3)
        XCTAssertEqual(answer.threadPath?.shared, true)
        XCTAssertNil(try decode(NodeAudienceAnswer.self, #"{"audience":null,"thread_path":null}"#).threadPath)
    }

    func testAReaderOfASharedPromptSeesTheirOwnArtifacts() throws {
        // A prompt anna shared, as the server sends it to a reader: the
        // reader's own latest artifacts, no version numbers, and no key for
        // an artifact the reader does not have.
        let node = try decode(NodeDetail.self, """
        {"id":7,"content":"Reflect.\\n{user_profile}\\n{user_memory}","node_type":"user",
         "user":{"id":9,"username":"anna"},"privacy_level":"circles","ai_usage":"chat",
         "is_system_prompt":true,"prompt_title":"Reflect",
         "context_artifacts":{"profile":{"id":70,"content":"The reader's own profile."}}}
        """)
        let artifacts = node.systemPrompt.contextArtifacts
        XCTAssertEqual(ContentSegmenter.segments(node.content),
                       [.text("Reflect.\n"), .artifact(.profile), .text("\n"), .artifact(.memory)])
        // The reader's profile is embedded, without a version in its header.
        let profile = try XCTUnwrap(InlineArtifactSection.artifact(.profile, in: artifacts))
        XCTAssertEqual(profile.content, "The reader's own profile.")
        XCTAssertNil(profile.versionNumber)
        XCTAssertEqual(InlineArtifactSection.headerLabel(.profile, profile), "User Profile")
        // The reader has no memory: the placeholder itself is shown.
        XCTAssertNil(InlineArtifactSection.artifact(.memory, in: artifacts))
        XCTAssertEqual(InlineArtifactSection.missingText(.memory, forOwner: false), "{user_memory}")
        XCTAssertEqual(InlineArtifactSection.missingText(.aiPreferences, forOwner: false), "{user_ai_preferences}")
        // The owner's own view is as before.
        XCTAssertEqual(InlineArtifactSection.missingText(.memory, forOwner: true), "[Memory not available]")
        let pinned = try decode(ContextArtifacts.self, #"{"profile":{"id":1,"version_number":4,"content":"p"}}"#)
        XCTAssertEqual(InlineArtifactSection.headerLabel(.profile, try XCTUnwrap(pinned.profile)), "User Profile v4")
    }

    func testTheShareNoteDecodes() throws {
        let payload = try decode(UpdatesPayload.self, """
        {"changelog":[],"polls":[],"notifications":[
          {"id":8,"type":"circle_share","title":"anna shared an entry with you.",
           "body":"You find it under Shared with you, whenever you want to.","link":"/node/31",
           "created_at":"2026-11-10T09:41:00Z","meta":null,"node_id":31,"actor_username":"anna"},
          {"id":9,"type":"profile_ready","title":"Profile updated","link":"/profile"}]}
        """)
        XCTAssertTrue(payload.notifications[0].isCircleShare)
        XCTAssertEqual(payload.notifications[0].nodeId, 31)
        XCTAssertEqual(payload.notifications[0].actorUsername, "anna")
        XCTAssertFalse(payload.notifications[1].isCircleShare)
        XCTAssertNil(payload.notifications[1].actorUsername)
    }

    func testLeavingAndTheRecordingDecode() throws {
        let plan = try decode(CircleLeavePlan.self, #"{"author":"anna","closes":3,"left":true}"#)
        XCTAssertEqual(plan, CircleLeavePlan(author: "anna", closes: 3))
        let leavable = try decode(SharedWithMe.self, #"{"people":[],"hidden":["anna","emeka"],"hidden_leavable":["anna"]}"#)
        XCTAssertEqual(leavable.hiddenLeavable, ["anna"])
        // An older server sends no list: nothing is offered.
        let older = try decode(SharedWithMe.self, #"{"people":[],"hidden":["anna"]}"#)
        XCTAssertEqual(older.hiddenLeavable, [])
        let recorded = try decode(NodeAudienceAnswer.self, #"{"audience":null,"has_recording":true}"#)
        XCTAssertTrue(recorded.hasRecording)
        let typed = try decode(NodeAudienceAnswer.self, #"{"audience":null}"#)
        XCTAssertFalse(typed.hasRecording)
        XCTAssertEqual(APIPath.circlesLeave, "/api/circles/leave")
        XCTAssertEqual(APIPath.circlesLeavePreview, "/api/circles/leave/preview")
    }

    /// A thread Loore opened for two people has no author: `author` is null
    /// everywhere, and everything still decodes.
    func testAThreadLooreOpenedDecodesWithoutAnAuthor() throws {
        let node = try decode(NodeDetail.self, """
        {"id":50,"content":"# @ben and @seowriter","node_type":"user","by_loore":true,
         "user":{"id":70,"username":"loore-introductions"},"privacy_level":"circles","ai_usage":"chat",
         "children":[],"ancestors":[],
         "audience":{"entry_id":50,"author":null,"by_loore":true,"other":"ben","is_author":false,
                     "readers":["ben","seowriter"],"is_entry":true,"entry_ai_usage":"chat","reads_only_thread":true}}
        """)
        let audience = try XCTUnwrap(node.audience)
        XCTAssertEqual(audience.author, "")
        XCTAssertTrue(audience.byLoore)
        XCTAssertEqual(audience.other, "ben")
        XCTAssertTrue(audience.readsOnlyThread)
        XCTAssertFalse(audience.isAuthor)
        // The footer says "Loore", and there is nobody's page to go to.
        XCTAssertTrue(node.byLoore)
        XCTAssertEqual(NodeFooterText.author(username: node.authorUsername, llmModel: node.llmModel, llmLabel: node.llmLabel,
                                             byLoore: node.byLoore, humanOwnerUsername: nil, isPublic: false), "Loore")
        XCTAssertFalse(NodeFooterText.linksToAuthor(username: node.authorUsername, byLoore: true, humanOwnerUsername: nil))
        XCTAssertFalse(NodeFooterText.linksToAuthor(username: "ben", byLoore: true, humanOwnerUsername: "ben"))
        // Loore's own message in a person's thread leads to that person, and everybody else to their own page.
        XCTAssertTrue(NodeFooterText.linksToAuthor(username: "gpt-6-luna", byLoore: true, humanOwnerUsername: "ben"))
        XCTAssertTrue(NodeFooterText.linksToAuthor(username: "anna", byLoore: false, humanOwnerUsername: nil))

        let gone = try decode(NodeAudience.self,
                              #"{"entry_id":50,"author":null,"by_loore":true,"other":null,"readers":["seowriter"]}"#)
        XCTAssertNil(gone.other)
        // An older server sends none of it.
        let before = try decode(NodeAudience.self, #"{"entry_id":4,"author":"anna"}"#)
        XCTAssertFalse(before.byLoore)
        XCTAssertFalse(before.readsOnlyThread)

        let plan = try decode(CircleLeavePlan.self,
                              #"{"author":null,"by_loore":true,"other":"ben","closes":1,"last":false}"#)
        XCTAssertEqual(plan, CircleLeavePlan(author: "", closes: 1, byLoore: true, other: "ben"))

        // What an AI reply was written with: a sentence, or null.
        let answer = try decode(NodeAudienceAnswer.self, #"{"audience":null,"written_with":"Loore wrote this from this thread only."}"#)
        XCTAssertEqual(answer.writtenWith, "Loore wrote this from this thread only.")
        XCTAssertNil(try decode(NodeAudienceAnswer.self, #"{"audience":null,"written_with":null}"#).writtenWith)
    }

    /// Home's line about a thread of two, and its switch.
    func testTheLineOnHomeDecodes() throws {
        let some = try decode(LineOnHomeAnswer.self, #"{"line":{"entry_id":50,"node_id":77,"username":"matis"}}"#)
        XCTAssertEqual(some.line, LineOnHomeAnswer.Line(entryId: 50, nodeId: 77, username: "matis"))
        XCTAssertNil(try decode(LineOnHomeAnswer.self, #"{"line":null}"#).line)
        XCTAssertNil(try decode(LineOnHomeAnswer.self, #"{"line":{"entry_id":50}}"#).line)
        XCTAssertEqual(try decode(ThreadTellsAnswer.self, #"{"tells":false}"#).tells, false)

        // `tells` is there in a thread of two only: absent or null elsewhere.
        XCTAssertEqual(try decode(NodeAudience.self, #"{"entry_id":50,"by_loore":true,"other":"matis","tells":true}"#).tells, true)
        XCTAssertEqual(try decode(NodeAudience.self, #"{"entry_id":50,"by_loore":true,"other":"matis","tells":false}"#).tells, false)
        XCTAssertNil(try decode(NodeAudience.self, #"{"entry_id":4,"author":"anna","tells":null}"#).tells)
        XCTAssertNil(try decode(NodeAudience.self, #"{"entry_id":4,"author":"anna"}"#).tells)

        XCTAssertEqual(APIPath.canonical(APIPath.circlesLineOnHome), "/api/circles/line-on-home")
        XCTAssertEqual(APIPath.canonical(APIPath.circlesTells(50)), "/api/circles/threads/50/tells")
        XCTAssertEqual(APIPath.canonical(APIPath.circlesShown(50)), "/api/circles/threads/50/shown")
    }

    func testSharedWithYouStandsUnderTheOtherPersonOrLoore() throws {
        let page = try decode(SharedWithMe.self, """
        {"people":[{"username":"anna","entries":[{"id":5,"title":"@anna and @ben","by_loore":true}]},
                   {"username":"emeka","entries":[{"id":6,"title":"@emeka and @ben","by_loore":true},{"id":7,"title":"His own"}]},
                   {"username":null,"entries":[{"id":8,"title":"@ben and @dana","by_loore":true}]}],"hidden":[]}
        """)
        XCTAssertEqual(page.people.map(\.heading), ["@anna", "@emeka", "Loore"])
        // "Stop showing …" only beside an entry of the person's own.
        XCTAssertEqual(page.people.map(\.canStopShowing), [false, true, false])
        XCTAssertEqual(page.people[1].entries.map(\.byLoore), [true, false])
        // Older ones of the same kind join the group under Loore.
        let older = try decode(SharedWithMe.self,
                               #"{"people":[{"username":null,"entries":[{"id":2,"title":"t","by_loore":true}]}]}"#)
        let merged = SharedWithMe.merge(page.people, older: older.people)
        XCTAssertEqual(merged.map(\.username), ["anna", "emeka", ""])
        XCTAssertEqual(merged[2].entries.map(\.id), [8, 2])
    }

    func testRoutesAndPaths() {
        XCTAssertEqual(AppRoute.parse("/circles", environment: .local), .circles)
        XCTAssertEqual(AppRoute.parse("/shared", environment: .local), .sharedWithYou)
        XCTAssertEqual(AppRoute.circles.preferredTab, .more)
        XCTAssertEqual(AppRoute.sharedWithYou.webPath, "/shared")
        XCTAssertEqual(APIPath.canonical(APIPath.circles), "/api/circles")
        XCTAssertEqual(APIPath.circleMembers(3), "/api/circles/3/members")
        XCTAssertEqual(APIPath.circlesMutes, "/api/circles/mutes")
        XCTAssertEqual(APIPath.nodeAudience(9), "/api/nodes/9/audience")
        XCTAssertEqual(DefaultsKey.circleReplyAck(entryId: 31, userId: 5), "loore_circle_reply_ack_5_31")
        // An AI reply has its own "Don't ask again" memory.
        XCTAssertEqual(DefaultsKey.circleAiReplyAck(entryId: 31, userId: 5), "loore_circle_ai_reply_ack_5_31")
    }

    func testAnAIReplyInASharedThreadCarriesItsLabel() throws {
        let node = try decoder.decode(NodeDetail.self, from: try fixture("node_shared_ai_reply.json"))
        XCTAssertEqual(node.llmLabel, "Claude Fable 5.2 via @ben")
        XCTAssertEqual(node.humanOwnerUsername, "ben")
        XCTAssertEqual(node.ancestors[0].llmLabel, nil)
        let child = try XCTUnwrap(node.children.first)
        XCTAssertEqual(child.llmLabel, "GPT-6 Luna via @seowriter")
        XCTAssertEqual(child.humanOwnerUsername, "seowriter")
        XCTAssertEqual(BubbleData(child).llmLabel, "GPT-6 Luna via @seowriter")
        // The label stands in place of the model id in the footer.
        XCTAssertEqual(NodeFooterText.author(username: "anna", llmModel: node.llmModel, llmLabel: node.llmLabel,
                                             humanOwnerUsername: node.humanOwnerUsername, isPublic: false),
                       "Claude Fable 5.2 via @ben")
        // Without a label (a private or public thread, an older server): as before.
        XCTAssertEqual(NodeFooterText.author(username: "anna", llmModel: "claude-opus-5.5", llmLabel: nil,
                                             humanOwnerUsername: "anna", isPublic: false), "claude-opus-5.5")
        XCTAssertEqual(NodeFooterText.author(username: "anna", llmModel: "claude-opus-5.5", llmLabel: "",
                                             humanOwnerUsername: "anna", isPublic: true), "claude-opus-5.5 · via anna")
        XCTAssertEqual(NodeFooterText.author(username: "anna", llmModel: nil, llmLabel: nil,
                                             humanOwnerUsername: nil, isPublic: false), "anna")
        // A label of the wrong type is dropped; the node still decodes.
        let odd = try decode(TreeNode.self, #"{"id":3,"node_type":"llm","llm_model":"m","llm_label":7}"#)
        XCTAssertNil(odd.llmLabel)
        XCTAssertEqual(odd.llmModel, "m")
        let card = try decode(LogCard.self, #"{"id":3,"llm_model":"m","llm_label":"M via @ben","human_owner_username":"ben"}"#)
        XCTAssertEqual(card.llmLabel, "M via @ben")
    }
}

/// The sentences of `frontend/src/utils/circles.js` and the dialogs, word for word.
final class CirclesWordingTests: XCTestCase {
    private func audience(readers: [String], isAuthor: Bool = false, ai: AIUsage = .chat) -> NodeAudience {
        NodeAudience(entryId: 31, author: "anna", isAuthor: isAuthor, readers: readers, entryAIUsage: ai)
    }

    func testNames() {
        XCTAssertEqual(CirclesWording.joinNames([]), "")
        XCTAssertEqual(CirclesWording.joinNames(["ben"]), "@ben")
        XCTAssertEqual(CirclesWording.joinNames(["anna", "ben"]), "@anna and @ben")
        XCTAssertEqual(CirclesWording.joinNames(["ben", "chidi", "dana"]), "@ben, @chidi and @dana")
        // A name is printed with one "@", also when it already has one.
        XCTAssertEqual(CirclesWording.joinNames(["@ben", "@@chidi", ""]), "@ben and @chidi")
        XCTAssertEqual(CirclesWording.at("ben"), "@ben")
        XCTAssertEqual(CirclesWording.at("@ben"), "@ben")
        XCTAssertEqual(CirclesWording.at(""), "")
        XCTAssertEqual(CirclesWording.possessive("anna"), "@anna's")
        XCTAssertEqual(CirclesWording.splitNames("@dana, @emeka  Dana ,,@@x"), ["dana", "emeka", "x"])
        XCTAssertEqual(CirclesWording.splitNames("   "), [])
        XCTAssertTrue(CirclesWording.endsAName("@dana, "))
        XCTAssertTrue(CirclesWording.endsAName(""))
        XCTAssertFalse(CirclesWording.endsAName("@da"))
        XCTAssertEqual(CirclesWording.countWord(2), "two")
        XCTAssertEqual(CirclesWording.countWord(12), "twelve")
        XCTAssertEqual(CirclesWording.countWord(13), "13")
    }

    func testTheReadersSentenceAndTheSaveButton() {
        XCTAssertEqual(CirclesWording.readersSentence(["anna", "ben", "chidi"]),
                       "@anna, @ben and @chidi can read this entry and reply to it. No other user can.")
        XCTAssertEqual(CirclesWording.readersSentence([]), "")
        let circles = [PeopleCircle(id: 3, name: "Close friends"), PeopleCircle(id: 4, name: "Family")]
        XCTAssertEqual(CirclesWording.shareButtonLabel(circles: circles, circleIds: [3], names: [], readers: ["a", "b"]),
                       "Share with Close friends")
        XCTAssertEqual(CirclesWording.shareButtonLabel(circles: circles, circleIds: [3], names: ["dana"],
                                                       readers: ["a", "b", "c", "d", "e"]), "Share with 5 people")
        XCTAssertEqual(CirclesWording.shareButtonLabel(circles: circles, circleIds: [], names: ["dana"], readers: ["dana"]),
                       "Share with 1 person")
        XCTAssertEqual(CirclesWording.shareButtonLabel(circles: circles, circleIds: [3, 4], names: [], readers: []), "Share")
    }

    func testTheBannerNamesTheAuthorAndCountsTheOthers() {
        XCTAssertEqual(CirclesWording.sharedBannerText(audience(readers: ["ben", "chidi", "me"])),
                       "@anna shared this with you and two other people. No other user can read it, and nobody but @anna can make it public.")
        XCTAssertEqual(CirclesWording.sharedBannerText(audience(readers: ["ben", "me"])),
                       "@anna shared this with you and one other person. No other user can read it, and nobody but @anna can make it public.")
        XCTAssertEqual(CirclesWording.sharedBannerText(audience(readers: ["me"])),
                       "@anna shared this with you. No other user can read it, and nobody but @anna can make it public.")
    }

    func testTheBannerSaysWhenLooreReadsOnlyTheThread() {
        var only = audience(readers: ["me"])
        only.readsOnlyThread = true
        XCTAssertEqual(CirclesWording.sharedBannerText(only),
                       "@anna shared this with you. No other user can read it, and nobody but @anna can make it public. Loore reads only this thread.")
        XCTAssertEqual(CirclesWording.threadOnlyLabel, "Loore reads only this thread")
        XCTAssertEqual(CirclesWording.threadOnlyNote,
                       "Whoever asks Loore here gets an answer written from this thread alone. Without it, Loore can also read the profile and the other entries of the person who asks. An answer is always Only me until that person shares it.")
    }

    /// A thread Loore opened for two people: the web's sentences, word for word.
    func testAThreadLooreOpenedForTwo() {
        func opened(other: String? = "ben", readers: [String] = ["me", "ben"]) -> NodeAudience {
            NodeAudience(entryId: 50, author: "", isAuthor: false, readers: readers, readsOnlyThread: true,
                         byLoore: true, other: other)
        }
        XCTAssertEqual(CirclesWording.sharedBannerText(opened()),
                       "Loore opened this thread for you and @ben. No other user can read it. Loore reads only this thread.")
        XCTAssertEqual(CirclesWording.sharedBannerText(opened(readers: ["me"])),
                       "Loore opened this thread for you and @ben. No user but you can read it now. Loore reads only this thread.")
        XCTAssertEqual(CirclesWording.sharedBannerText(opened(other: nil, readers: ["me"])),
                       "Loore opened this thread for two people. No user but you can read it now. Loore reads only this thread.")
        // It belongs to neither of them: the readers list has no author line.
        XCTAssertEqual(CirclesWording.readerLines(opened(), me: "me"), ["@ben", "You"])
        XCTAssertEqual(CirclesWording.replyAudienceNames(opened(), me: "me"), ["ben"])

        let plan = CircleLeavePlan(author: "", closes: 1, byLoore: true, other: "ben")
        XCTAssertEqual(CirclesWording.leaveThreadBody(plan),
                       "You will no longer read this thread or write in it. @ben gets no note, and sees that no other user can read it now.")
        XCTAssertEqual(CirclesWording.leaveThreadBody(CircleLeavePlan(author: "", closes: 1, byLoore: true)),
                       "You will no longer read this thread or write in it. The other person gets no note, and sees that no other user can read it now.")
        XCTAssertEqual(CirclesWording.leaveThreadBody(CircleLeavePlan(author: "", closes: 1, byLoore: true, last: true)),
                       "You will no longer read this thread or write in it. No other user reads it, so what Loore wrote in it is deleted.")
        XCTAssertEqual(CirclesWording.leaveThreadNote(plan),
                       "Your replies stay, with your name. If one should not stay, delete it before you leave.")
        // Any other shared thread: as before.
        let hers = CircleLeavePlan(author: "anna", closes: 2)
        XCTAssertEqual(CirclesWording.leaveThreadBody(hers), CirclesWording.leaveThreadBody(author: "anna", closes: 2))
        XCTAssertEqual(CirclesWording.leaveThreadNote(hers), CirclesWording.leaveNote(author: "anna"))
    }

    /// The line on Home and its switch: the web's sentences, word for word.
    func testTheLineOnHomeAndItsSwitch() {
        XCTAssertEqual(CirclesWording.wroteToYou("matis"), "@matis wrote to you.")
        XCTAssertEqual(CirclesWording.openLabel, "Open")
        XCTAssertEqual(CirclesWording.tellsText(other: "matis", on: true), "Home has a line when @matis writes.")
        XCTAssertEqual(CirclesWording.tellsText(other: "matis", on: false), "Home has no line when @matis writes.")
        XCTAssertEqual(CirclesWording.tellsButton(on: true), "Turn it off")
        XCTAssertEqual(CirclesWording.tellsButton(on: false), "Turn it on")
        XCTAssertEqual(CirclesWording.tellsFailed, "That did not work. Try again.")

        func audience(byLoore: Bool = true, other: String? = "matis", readers: [String] = ["matis", "me"],
                      tells: Bool? = true) -> NodeAudience {
            NodeAudience(entryId: 50, author: byLoore ? "" : "anna", isAuthor: false, readers: readers,
                         byLoore: byLoore, other: other, tells: tells)
        }
        XCTAssertTrue(CirclesWording.hasTellsSwitch(audience()))
        XCTAssertTrue(CirclesWording.hasTellsSwitch(audience(tells: false)))
        // An ordinary shared entry, an older server, a thread one of the two has left, a deleted account.
        XCTAssertFalse(CirclesWording.hasTellsSwitch(audience(byLoore: false)))
        XCTAssertFalse(CirclesWording.hasTellsSwitch(audience(tells: nil)))
        XCTAssertFalse(CirclesWording.hasTellsSwitch(audience(readers: ["me"])))
        XCTAssertFalse(CirclesWording.hasTellsSwitch(audience(other: nil)))
    }

    func testTheReadersListMarksTheAuthorAndTheViewer() {
        XCTAssertEqual(CirclesWording.readersListTitle, "Can read this entry and its replies")
        XCTAssertEqual(CirclesWording.readerLines(audience(readers: ["ben", "chidi", "me"]), me: "me"),
                       ["@anna, the author", "@ben", "@chidi", "You"])
        XCTAssertEqual(CirclesWording.readerLines(audience(readers: ["ben"], isAuthor: true), me: "anna"),
                       ["You, the author", "@ben"])
    }

    func testTheReplyDialogNamesEveryoneButTheWriter() {
        let a = audience(readers: ["ben", "chidi", "me"])
        XCTAssertEqual(CirclesWording.replyAudienceNames(a, me: "me"), ["anna", "ben", "chidi"])
        XCTAssertEqual(CirclesWording.replyAudienceNames(a, me: "anna"), ["ben", "chidi", "me"])
        XCTAssertEqual(CirclesWording.replyAudienceNames(nil, me: "me"), [])
        XCTAssertEqual(CircleReplyDialog.title(aiReply: false), "Send this reply?")
        XCTAssertEqual(CircleReplyDialog.body(names: ["anna", "ben", "chidi"], aiReply: false),
                       "@anna, @ben and @chidi will see it, with your name.")
        XCTAssertEqual(CircleReplyDialog.confirmLabel(aiReply: false), "Send reply")
    }

    func testTheDialogBeforeAnAIReply() {
        XCTAssertEqual(CircleReplyDialog.title(aiReply: true), "Generate an AI reply?")
        // Every AI reply is its requester's alone (Peter, 2026-11-12): the
        // dialog names nobody, whoever reads the thread.
        XCTAssertEqual(CircleReplyDialog.body(names: ["anna", "ben"], aiReply: true), "No other user will see it.")
        XCTAssertEqual(CircleReplyDialog.body(names: ["anna"], aiReply: true, aiReads: []), "No other user will see it.")
        XCTAssertNil(CirclesWording.aiReadsPrivateSentence([]))
        // What the prompt someone else wrote reads of the requester's data: named, without "@".
        XCTAssertEqual(CircleReplyDialog.body(names: ["anna"], aiReply: true, aiReads: ["profile", "memory", "to-do list"]),
                       "No other user will see it. Your AI reads your profile, memory and to-do list for this reply, as the prompt shared in this thread asks.")
        XCTAssertEqual(CirclesWording.joinPlain(["profile", "memory"]), "profile and memory")
        XCTAssertEqual(CirclesWording.aiReadsPrivateSentence(["list of artifacts", "anything else its tools look up (your artifacts, to-do list and writing)"]),
                       "Your AI reads your list of artifacts and anything else its tools look up (your artifacts, to-do list and writing) for this reply, as the prompt shared in this thread asks.")
        XCTAssertEqual(CirclesWording.aiReplyPrivateDialogBody(aiReads: []), "No other user will see it.")
        // The share note's title is the server's, printed as it comes: no second "@".
        XCTAssertEqual(CirclesWording.at("@anna"), "@anna")
        // A typed reply's dialog never carries the sentence.
        XCTAssertEqual(CircleReplyDialog.body(names: ["anna"], aiReply: false, aiReads: ["profile"]),
                       "@anna will see it, with your name.")
        XCTAssertEqual(CirclesWording.sharePathLabel, "Share also the discussion leading up to this node?")
        XCTAssertEqual(CirclesWording.sharePathNote,
                       "Everything from the start of this thread down to this entry is then shared with the same people, including the thread's prompt and the AI replies on the way. People's AI replies use the prompt with their own artifacts, never yours. Without it, only this entry is shared.")
        XCTAssertEqual(CircleReplyDialog.confirmLabel(aiReply: true), "Generate")
        XCTAssertEqual(CirclesWording.foreignSharedNote,
                       "Before your reply is sent, Loore names the people who will see it. An AI reply is generated here only when you press LLM Response, and no other user sees it until you share it.")
    }

    func testTheAIReplyControlIsOffWithItsReason() {
        let reader = audience(readers: ["me"])
        XCTAssertNil(CirclesWording.aiReplyOffReason(reader, nodeAIUsage: .chat, myDefaultAIUsage: .chat))
        XCTAssertEqual(CirclesWording.aiReplyOffReason(audience(readers: ["me"], ai: .off), nodeAIUsage: .chat,
                                                       myDefaultAIUsage: .chat),
                       "@anna set this entry's AI usage to None, so no AI can read it.")
        XCTAssertEqual(CirclesWording.aiReplyOffReason(audience(readers: ["me"], isAuthor: true, ai: .off),
                                                       nodeAIUsage: .off, myDefaultAIUsage: .chat),
                       "This entry's AI usage is None, so no AI can read it.")
        // The node the reply would answer is closed to AI.
        XCTAssertEqual(CirclesWording.aiReplyOffReason(reader, nodeAIUsage: .off, myDefaultAIUsage: .chat),
                       "This entry's AI usage is None, so no AI can read it.")
        XCTAssertEqual(CirclesWording.aiReplyOffReason(reader, nodeAIUsage: .chat, myDefaultAIUsage: .off),
                       "Your own AI usage is set to None in Account settings.")
    }

    func testTheAddDialogAddsForNewEntriesAndStatesTheRealCount() {
        XCTAssertEqual(CirclesWording.addMemberTitle(name: "dana", circle: "Close friends"), "Add @dana to Close friends?")
        XCTAssertEqual(CirclesWording.addMemberBody(name: "dana", circle: "Close friends", sharedCount: 12),
                       "@dana will read every entry you share with Close friends from now on. The 12 entries you have already shared with it stay closed to @dana unless you choose \"Also show earlier entries\".")
        XCTAssertEqual(CirclesWording.addMemberBody(name: "dana", circle: "Close friends", sharedCount: 1),
                       "@dana will read every entry you share with Close friends from now on. The entry you have already shared with it stays closed to @dana unless you choose \"Also show earlier entries\".")
        XCTAssertEqual(CirclesWording.addMemberBody(name: "dana", circle: "Family", sharedCount: 0),
                       "@dana will read every entry you share with Family from now on. You have not shared anything with it yet.")
        // The emphasized button adds for new entries only; the plain one opens the earlier ones too.
        XCTAssertEqual(CirclesWording.addMemberConfirm(name: "dana"), "Add @dana")
        XCTAssertEqual(CirclesWording.addMemberAlsoEarlier, "Also show earlier entries")
        XCTAssertFalse(AddCircleMemberDialog.emphasizedIncludesExisting)
        XCTAssertTrue(AddCircleMemberDialog.plainIncludesExisting)
        XCTAssertTrue(AddCircleMemberDialog.offersEarlier(sharedCount: 1))
        XCTAssertFalse(AddCircleMemberDialog.offersEarlier(sharedCount: 0))
        XCTAssertEqual(CirclesWording.addMemberNote(name: "dana"),
                       "@dana gets a note in Loore the first time there is something to read. You can remove @dana at any time; the entries are closed to @dana from that moment.")
        XCTAssertEqual(CirclesWording.deleteCircleBody(name: "Family", sharedCount: 0),
                       "The list of people is deleted. Nothing was shared with this circle.")
        XCTAssertEqual(CirclesWording.deleteCircleBody(name: "Family", sharedCount: 2),
                       "The 2 entries you shared with Family are closed to its people from this moment, unless you also shared them another way. The entries stay yours.")
        XCTAssertEqual(CirclesWording.removeMemberBody(name: "ben", circleName: "Close friends"),
                       "From this moment @ben no longer reads your entries through Close friends. An entry you also shared with @ben another way (another circle @ben is in, or by name) stays open to @ben. @ben is not told.")
    }

    func testSharedWithYouDatesAndLines() throws {
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC"))
        let iso = ISO8601DateFormatter()
        let now = try XCTUnwrap(iso.date(from: "2026-11-10T15:00:00Z"))
        func at(_ s: String) -> Date? { iso.date(from: s) }
        XCTAssertEqual(CirclesWording.sharedDate(at("2026-11-10T09:40:00Z"), now: now, timeZone: utc), "Today, 9:40")
        XCTAssertEqual(CirclesWording.sharedDate(at("2026-10-28T18:05:00Z"), now: now, timeZone: utc), "28 October")
        XCTAssertEqual(CirclesWording.sharedDate(at("2025-11-02T10:00:00Z"), now: now, timeZone: utc), "2 November 2025")
        XCTAssertEqual(CirclesWording.sharedDate(nil, now: now, timeZone: utc), "")
        let replied = SharedWithMe.Entry(id: 1, title: "t", createdAt: at("2026-11-10T09:40:00Z"), lastReplyBy: "ben")
        XCTAssertEqual(CirclesWording.entryMeta(replied, now: now, timeZone: utc), "Today, 9:40. @ben replied.")
        let mine = SharedWithMe.Entry(id: 1, title: "t", createdAt: at("2026-10-28T18:05:00Z"), lastReplyBy: "me",
                                      lastReplyByMe: true)
        XCTAssertEqual(CirclesWording.entryMeta(mine, now: now, timeZone: utc), "28 October. You replied.")
        let opened = SharedWithMe.Entry(id: 1, title: "t", createdAt: at("2025-10-28T09:00:00Z"), byLoore: true)
        XCTAssertEqual(CirclesWording.entryMeta(opened, now: now, timeZone: utc), "Opened by Loore, 28 October 2025")
        XCTAssertEqual(SharedWithYouView.hideConfirm("anna"), "Don't show @anna's entries")
        XCTAssertEqual(SharedWithYouView.hideTitle("anna"), "Stop showing @anna's entries?")
        XCTAssertEqual(SharedWithYouView.hideBody("anna"),
                       "You will get no notes about @anna's entries and will not see them here. @anna is not told what you choose. You can undo this at the bottom of this page.")
        XCTAssertEqual(SharedWithYouView.nobodySees, "No other user sees whether you have read an entry.")
        XCTAssertEqual(CirclesView.empty,
                       "You have no circles yet. Make one, add people by their Loore name, and choose it under \"Who can read this\" when you edit an entry.")
    }

    /// Leaving (Peter, 2026-11-23): the web's sentences, word for word.
    func testTheLeaveDialogsSayWhatCloses() {
        XCTAssertEqual(CirclesWording.leaveLabel, "Leave")
        XCTAssertEqual(CirclesWording.leaveThreadTitle, "Leave this thread?")
        // Only this entry closes (named for it, or nothing else shared that way).
        XCTAssertEqual(CirclesWording.leaveThreadBody(author: "anna", closes: 1),
                       "You will no longer read this thread or reply in it, and nobody sees your name among its readers any more, @anna included.")
        XCTAssertEqual(CirclesWording.leaveThreadBody(author: "anna", closes: 2),
                       "You will no longer read this thread or reply in it, and nobody sees your name among its readers any more, @anna included. You also stop reading one other entry @anna shared with you the same way as this one.")
        XCTAssertEqual(CirclesWording.leaveThreadBody(author: "anna", closes: 4),
                       "You will no longer read this thread or reply in it, and nobody sees your name among its readers any more, @anna included. You also stop reading three other entries @anna shared with you the same way as this one.")
        XCTAssertEqual(CirclesWording.leaveNote(author: "anna"),
                       "Your replies stay where they are, with your name. @anna gets no note, and can add you again.")
        XCTAssertEqual(CirclesWording.leavePersonTitle(author: "anna"), "Leave everything @anna shares with you?")
        XCTAssertEqual(CirclesWording.leavePersonBody(author: "anna"),
                       "You leave @anna's circles and the entries @anna named you for, and nobody sees your name among their readers any more, @anna included.")
        XCTAssertEqual(CirclesWording.recordingNote,
                       "They can also play its original recording, even after you edit the text.")
    }

    func testThePickerChoices() {
        XCTAssertEqual(PrivacySelectorView.whoCanReadLabel, "Who can read this")
        XCTAssertEqual(PrivacySelectorView.choices(allowCircles: true).map(\.1), ["Only me", "Circles", "Everyone"])
        XCTAssertEqual(PrivacySelectorView.choices(allowCircles: true).map(\.0.rawString), ["private", "circles", "public"])
        XCTAssertEqual(PrivacySelectorView.choices(allowCircles: false).map(\.1), ["Only me", "Everyone"])
        XCTAssertEqual(PrivacySelectorView.threadNote(["anna", "ben"]),
                       "@anna and @ben will see it, with your name. No other user can.")
        XCTAssertEqual(PrivacySelectorView.threadNote(["anna", "ben"], sent: true),
                       "@anna and @ben can read this reply. No other user can.")
        // Everybody else has left the thread, or was taken out of it.
        XCTAssertEqual(PrivacySelectorView.threadNote([]), "No other user can read this now.")
        XCTAssertEqual(PrivacySelectorView.threadNote([], sent: true), "No other user can read this now.")
        // An AI reply in a shared thread: Only me or the thread's people, never Everyone.
        XCTAssertEqual(PrivacySelectorView.choices(allowCircles: true, allowPublic: false).map(\.1), ["Only me", "Circles"])
    }
}

/// The writing form and the thread with Circles on, against a stubbed backend.
@MainActor
final class CirclesFormTests: StubbedAppTestCase {
    static let circlesUserJSON = """
    {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":true,
     "preferred_model":"gpt-6-luna","default_privacy_level":"private","default_ai_usage":"chat",
     "circles_enabled":true,"voice_mode_enabled":true,"timezone":"UTC"}
    """

    override func setUp() async throws {
        try await super.setUp()
        let user = try decode(CurrentUser.self, Self.circlesUserJSON)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
    }

    private func form(_ config: NodeFormConfig) -> (NodeFormModel, () -> NodeFormResult?) {
        let model = NodeFormModel(config: config, app: app, defaults: defaults)
        var captured: NodeFormResult?
        model.onSuccess = { captured = $0 }
        return (model, { captured })
    }

    private func path(_ request: URLRequest) -> String { request.url?.path(percentEncoded: true) ?? "" }

    /// The readers sentence is on the screen, as it is before a person
    /// presses Share (nobody is shared with before it names them).
    private func waitForSentence(_ model: NodeFormModel) async {
        for _ in 0..<40 where model.audience.pending || model.audience.readers.isEmpty {
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
    }

    private var sharedParent: String {
        String(data: (try? fixture("node_audience.json")) ?? Data(), encoding: .utf8) ?? "{}"
    }

    /// Removing a person from a circle and showing a hidden person's entries
    /// again name the person in the request body, never in the address (the
    /// server keeps the address as the account's last-seen place).
    func testRemovingAndShowingAgainNameThePersonInTheBody() async throws {
        let circlesJSON = String(data: try fixture("circles.json"), encoding: .utf8) ?? "{}"
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/circles"): return .json(200, circlesJSON)
            case ("DELETE", "/api/circles/3/members"):
                return .json(200, #"{"circle":{"id":3,"name":"Close friends","members":[{"username":"anna","only_new":false}],"shared_count":12}}"#)
            case ("DELETE", "/api/circles/mutes"): return .json(200, #"{"shown":true}"#)
            case ("GET", "/api/circles/shared-with-me"): return .json(200, #"{"people":[],"hidden":[]}"#)
            default: return .json(404, #"{"error":"Not found"}"#)
            }
        }
        let circles = CirclesModel(api: app.api)
        await circles.load()
        let close = try XCTUnwrap(circles.circles?.first)
        let failure = await circles.removeMember(close, username: "ben")
        XCTAssertNil(failure)
        XCTAssertEqual(circles.circles?.first?.members.map(\.username), ["anna"])
        XCTAssertEqual(body(of: "DELETE /api/circles/3/members")?["username"] as? String, "ben")

        let shared = SharedWithYouModel(api: app.api)
        await shared.show("dana")
        XCTAssertNil(shared.error)
        XCTAssertEqual(body(of: "DELETE /api/circles/mutes")?["username"] as? String, "dana")
        for request in StubURLProtocol.requests {
            let address = request.url?.absoluteString ?? ""
            XCTAssertFalse(address.contains("ben") || address.contains("dana"), address)
        }
    }

    // MARK: Leaving (Peter, 2026-11-23)

    private func stubLeave(previewStatus: Int = 200) {
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("POST", "/api/circles/leave/preview"):
                return previewStatus == 200 ? .json(200, #"{"author":"anna","closes":3}"#)
                    : .json(previewStatus, #"{"error":"Not found"}"#)
            case ("POST", "/api/circles/leave"):
                return .json(200, #"{"left":true,"author":"anna","closes":3}"#)
            case ("GET", "/api/circles/shared-with-me"):
                return .json(200, #"{"people":[],"hidden":["anna"],"hidden_leavable":[]}"#)
            default: return .json(200, "{}")
            }
        }
    }

    func testAReaderLeavesFromTheBannerAndGoesBackToSharedWithYou() async {
        let model = await thread(sharedParent)
        XCTAssertTrue(model.isForeignShared)
        // Opened from Shared with you.
        app.router.selectedTab = .more
        app.router.setPath([.sharedWithYou, .thread(id: 31, awaitLLM: nil)], for: .more)
        stubLeave()
        await model.beginLeave()
        // The dialog's numbers come from the preview, which changes nothing.
        XCTAssertEqual(model.leavePlan, CircleLeavePlan(author: "anna", closes: 3))
        XCTAssertEqual(body(of: "POST /api/circles/leave/preview")?["entry_id"] as? Int, 31)
        XCTAssertFalse(calls.contains("POST /api/circles/leave"))
        let plan = try? XCTUnwrap(model.leavePlan)
        XCTAssertEqual(CirclesWording.leaveThreadBody(author: plan?.author ?? "", closes: plan?.closes ?? 0),
                       "You will no longer read this thread or reply in it, and nobody sees your name among its readers any more, @anna included. You also stop reading two other entries @anna shared with you the same way as this one.")
        await model.confirmLeave()
        XCTAssertEqual(body(of: "POST /api/circles/leave")?["entry_id"] as? Int, 31)
        XCTAssertNil(model.leavePlan)
        // The thread is closed to the reader now: back to Shared with you.
        XCTAssertEqual(app.router.path(for: .more), [.sharedWithYou])
        for request in StubURLProtocol.requests {
            XCTAssertFalse(request.url?.absoluteString.contains("anna") ?? false)
        }
    }

    func testLeavingFromElsewhereOpensSharedWithYou() async {
        let model = await thread(sharedParent)
        app.router.selectedTab = .reflect
        app.router.setPath([.log, .thread(id: 31, awaitLLM: nil)], for: .reflect)
        stubLeave()
        await model.beginLeave()
        await model.confirmLeave()
        XCTAssertEqual(app.router.path(for: .reflect), [])
        XCTAssertEqual(app.router.path(for: app.router.selectedTab).last, .sharedWithYou)
    }

    /// The thread Loore opened for the user and one other person: the banner,
    /// "Leave" and its dialog work without an author.
    func testLeavingAThreadLooreOpened() async {
        let opened = sharedParent
            .replacingOccurrences(of: #""author": "anna""#, with: #""author": null, "by_loore": true, "other": "ben", "reads_only_thread": true"#)
            .replacingOccurrences(of: #""readers": ["ben", "chidi", "seowriter"]"#, with: #""readers": ["ben", "seowriter"]"#)
        let model = await thread(opened)
        XCTAssertTrue(model.isForeignShared)
        XCTAssertFalse(model.isOwner)
        XCTAssertEqual(model.audience.map(CirclesWording.sharedBannerText),
                       "Loore opened this thread for you and @ben. No other user can read it. Loore reads only this thread.")
        StubURLProtocol.install { [self] request in
            path(request).hasPrefix("/api/circles/leave")
                ? .json(200, #"{"author":null,"by_loore":true,"other":"ben","closes":1,"last":true}"#) : .json(200, "{}")
        }
        await model.beginLeave()
        XCTAssertEqual(model.leavePlan, CircleLeavePlan(author: "", closes: 1, byLoore: true, other: "ben", last: true))
        await model.confirmLeave()
        XCTAssertEqual(body(of: "POST /api/circles/leave")?["entry_id"] as? Int, 31)
        XCTAssertNil(model.leavePlan)
    }

    /// The switch for the line on Home: the server's answer is what the banner
    /// shows; without one it stays as it was.
    func testTheLineOnHomeIsTurnedOffAndOnInTheBanner() async {
        let opened = sharedParent
            .replacingOccurrences(of: #""author": "anna""#, with: #""author": null, "by_loore": true, "other": "ben", "tells": true"#)
            .replacingOccurrences(of: #""readers": ["ben", "chidi", "seowriter"]"#, with: #""readers": ["ben", "seowriter"]"#)
        let model = await thread(opened)
        XCTAssertEqual(model.audience.map(CirclesWording.hasTellsSwitch), true)
        StubURLProtocol.install { [self] request in
            path(request) == "/api/circles/threads/31/tells" ? .json(200, #"{"tells":false}"#) : .json(200, "{}")
        }
        let off = await model.setTells(false)
        XCTAssertTrue(off)
        XCTAssertEqual(calls, ["PUT /api/circles/threads/31/tells"])
        XCTAssertEqual(body(of: "PUT /api/circles/threads/31/tells")?["on"] as? Bool, false)
        XCTAssertEqual(model.audience?.tells, false)

        StubURLProtocol.install { _ in .json(404, #"{"error":"Not found"}"#) }
        let on = await model.setTells(true)
        XCTAssertFalse(on)
        XCTAssertEqual(body(of: "PUT /api/circles/threads/31/tells")?["on"] as? Bool, true)
        XCTAssertEqual(model.audience?.tells, false)
    }

    /// The page of a thread of two says which entries it draws; a deleted one
    /// is not among them. The page of an ordinary shared entry says nothing.
    func testThePageOfAThreadOfTwoSaysWhatItShows() async {
        let two = #"""
            {"id": 31, "node_type": "user", "user": {"id": 9, "username": "ben"}, "content": "One.",
             "privacy_level": "circles", "ai_usage": "chat",
             "audience": {"entry_id": 30, "author": null, "by_loore": true, "other": "ben", "readers": ["ben", "seowriter"],
                          "is_author": false, "is_entry": false, "entry_ai_usage": "chat", "tells": false},
             "ancestors": [{"id": 30, "node_type": "user", "content": "The opening."}, {"id": 29, "deleted": true}],
             "children": [{"id": 32, "node_type": "user", "content": "Two.", "children": [
                              {"id": 34, "node_type": "user", "content": "Three.", "children": []}]},
                          {"id": 33, "deleted": true, "children": [
                              {"id": 35, "node_type": "user", "content": "Four.", "children": []}]}]}
            """#
        _ = await thread(two)
        XCTAssertEqual(body(of: "POST /api/circles/threads/30/shown")?["nodes"] as? [Int], [30, 31, 32, 34, 35])
        _ = await thread(sharedParent)
        XCTAssertFalse(calls.contains { $0.hasSuffix("/shown") })
    }

    func testNothingToLeaveOpensNoDialog() async {
        let model = await thread(sharedParent)
        stubLeave(previewStatus: 404)
        await model.beginLeave()
        XCTAssertNil(model.leavePlan)
        XCTAssertFalse(calls.contains("POST /api/circles/leave"))
    }

    func testTheAuthorHasNoLeave() async {
        let mine = sharedParent
            .replacingOccurrences(of: #""user": {"id": 9, "username": "anna"}"#,
                                  with: #""user": {"id": 5, "username": "seowriter"}"#)
            .replacingOccurrences(of: #""is_author": false"#, with: #""is_author": true"#)
        let model = await thread(mine)
        XCTAssertFalse(model.isForeignShared)
        stubLeave()
        await model.beginLeave()
        XCTAssertNil(model.leavePlan)
        XCTAssertTrue(calls.isEmpty)
    }

    func testLeavingAHiddenPersonNamesThemInTheBody() async {
        stubLeave()
        let shared = SharedWithYouModel(api: app.api)
        await shared.leave("anna")
        XCTAssertNil(shared.error)
        XCTAssertEqual(body(of: "POST /api/circles/leave")?["username"] as? String, "anna")
        XCTAssertNil(body(of: "POST /api/circles/leave")?["entry_id"])
        // The page is loaded again: anna stays hidden, nothing left to leave.
        XCTAssertEqual(shared.hidden, ["anna"])
        XCTAssertEqual(shared.hiddenLeavable, [])
        for request in StubURLProtocol.requests {
            XCTAssertFalse(request.url?.absoluteString.contains("anna") ?? false)
        }
    }

    // MARK: The recording line (Peter, 2026-11-23: "keep & say so")

    func testEditingARecordedEntryNamesItsRecording() async {
        for recorded in [true, false] {
            StubURLProtocol.install { [self] request in
                if path(request) == "/api/nodes/31/audience" {
                    return .json(200, #"{"audience":null,"thread_audience":null,"thread_path":null,"has_recording":\#(recorded)}"#)
                }
                return .json(200, "{}")
            }
            let model = NodeFormModel(config: NodeFormConfig(edit: .init(nodeId: 31, initialContent: "spoken",
                                                                          initialPrivacy: .private, initialAIUsage: .chat)),
                                      app: app, defaults: defaults)
            await model.start()
            XCTAssertEqual(model.audience.showsRecordingNote, recorded)
        }
    }

    func testANewEntryWithARecordingOrAnUploadNamesIt() {
        let (model, _) = form(NodeFormConfig(parentId: nil))
        XCTAssertFalse(model.audience.showsRecordingNote)
        model.writing.sessionId = "s1"
        XCTAssertTrue(model.audience.showsRecordingNote)
        model.writing.sessionId = nil
        XCTAssertFalse(model.audience.showsRecordingNote)
        model.uploadedFile = PickedAudioFile(url: URL(fileURLWithPath: "/tmp/x.m4a"), name: "x.m4a", size: 10)
        XCTAssertTrue(model.audience.showsRecordingNote)
        model.uploadedFile = nil
        XCTAssertFalse(model.audience.showsRecordingNote)
    }

    func testANewEntryIsSharedWithItsCirclesAndNames() async {
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["anna","ben","dana"]}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":42,"privacy_level":"circles","audience_set":true}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: nil))
        model.content = "to my friends"
        model.choosePrivacy(.circles)
        model.audience.circleIds = [3]
        model.audience.namesChanged("@dana")   // not yet looked up: the sentence does not name dana
        XCTAssertTrue(model.sharesEntry)
        await model.submit()
        // Nobody is shared with before the sentence names them: the save
        // stops, and the sentence now names everyone who would read it.
        XCTAssertNil(result())
        XCTAssertFalse(calls.contains("POST /api/nodes/"))
        XCTAssertEqual(model.error, CircleAudienceState.readersChangedMessage)
        XCTAssertEqual(model.audience.sentence, "@anna, @ben and @dana can read this entry and reply to it. No other user can.")
        await model.submit()
        XCTAssertEqual(result()?.id, 42)
        let sent = body(of: "POST /api/nodes/")
        XCTAssertEqual(sent?["privacy_level"] as? String, "circles")
        XCTAssertEqual(sent?["circle_ids"] as? [Int], [3])
        XCTAssertEqual(sent?["circle_usernames"] as? [String], ["dana"])
        XCTAssertNil(sent?["circle_usernames_from"], "a new entry starts with no names")
        XCTAssertEqual(body(of: "POST /api/circles/audience-preview")?["usernames"] as? [String], ["dana"])
        XCTAssertFalse(calls.contains("PUT /api/nodes/42/audience"), "the audience went with the entry")
    }

    func testAQuoteTheCircleCannotReadOpensTheDialogAndSavesNothing() async {
        // Peter, 2026-11-12: a shared node never quotes a node its readers
        // cannot read; the check before saving sends the text.
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("POST", "/api/circles/audience-preview"):
                let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
                if (sent?["content"] as? String)?.contains("{quote:7}") == true {
                    return .json(409, """
                    {"code":"quotes_not_shared","error":"This can't be shared with these people yet: it quotes an entry that not all of them can read. Share the quoted entry with them first, or make it public, then try again.",
                     "quoted":[{"id":7,"can_open":true,"preview":"my private note","permalink":"/node/7","privacy_level":"private"}]}
                    """)
                }
                return .json(200, #"{"readers":["ben"]}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":42,"privacy_level":"circles","audience_set":true}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: nil))
        model.content = "see {quote:7}"
        model.choosePrivacy(.circles)
        model.audience.circleIds = [3]
        await model.submit()
        XCTAssertNil(result())
        XCTAssertFalse(calls.contains("POST /api/nodes/"), "nothing is saved")
        XCTAssertEqual(body(of: "POST /api/circles/audience-preview")?["content"] as? String, "see {quote:7}")
        guard case .quotesNotPublic(let refusal)? = model.dialog else {
            return XCTFail("the dialog names the quoted entry")
        }
        XCTAssertTrue(refusal.shared)
        XCTAssertEqual(refusal.title, "Not shared yet")
        XCTAssertEqual(refusal.quoted.map(\.id), [7])
        XCTAssertEqual(refusal.quoted.first?.rowText, "my private note")
        XCTAssertNil(model.error)
        // The public refusal keeps its own title.
        XCTAssertEqual(QuotesNotPublic(message: "x", quoted: []).title, "Not public yet")
    }

    func testSharingWithNobodyOrAnUnknownNameIsRefusedBeforeAnythingIsSaved() async {
        StubURLProtocol.install { [self] request in
            if path(request) == "/api/circles/audience-preview" {
                let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
                if (sent?["usernames"] as? [String])?.contains("nobody") == true {
                    return .json(400, #"{"error":"No one on Loore has that name: @nobody","code":"circle_unknown_name"}"#)
                }
                return .json(200, #"{"readers":[]}"#)
            }
            return .json(200, "{}")
        }
        let (model, result) = form(NodeFormConfig(parentId: nil))
        model.content = "x"
        model.choosePrivacy(.circles)
        await model.submit()
        XCTAssertEqual(model.error, CircleAudienceState.noReadersMessage)
        model.audience.namesChanged("@nobody")
        await model.submit()
        XCTAssertEqual(model.error, "No one on Loore has that name: @nobody")
        XCTAssertNil(result())
        XCTAssertFalse(calls.contains("POST /api/nodes/"))
    }

    func testAnEntryFromAPathWithoutAnAudienceIsSharedInASecondStep() async {
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben"]}"#)
            case ("POST", "/api/textmode/start"): return .json(201, #"{"conversation_id":1,"user_node_id":2,"llm_node_id":3}"#)
            case ("PUT", "/api/nodes/2/audience"):
                return .json(200, #"{"id":2,"privacy_level":"circles","audience":null}"#)
            default: return .json(200, "{}")
            }
        }
        defaults.set(true, forKey: DefaultsKey.agenticReply)
        let (model, result) = form(NodeFormConfig(parentId: nil, allowAgenticPrompt: true))
        model.content = "agentic and shared"
        model.choosePrivacy(.circles)
        model.audience.namesChanged("ben ")
        await waitForSentence(model)
        await model.submit()
        XCTAssertEqual(result()?.userNodeId, 2)
        let second = body(of: "PUT /api/nodes/2/audience")
        XCTAssertEqual(second?["circle_usernames"] as? [String], ["ben"])
        XCTAssertNil(second?["apply_to_descendants"])
    }

    func testAReplyInASharedThreadNamesItsReadersAndIsSentAsCircles() async {
        let parent = sharedParent
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/31"): return .json(200, parent)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":50,"parent_id":31}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: 31, hidePowerFeatures: true))
        await model.start()
        XCTAssertEqual(model.threadAudienceNames, ["anna", "ben", "chidi"])
        XCTAssertTrue(model.lockPrivacy)
        XCTAssertFalse(model.sharesEntry)
        model.content = "grief makes sense to me"
        await model.submit()
        XCTAssertEqual(model.dialog, .circleReply)
        XCTAssertFalse(calls.contains("POST /api/nodes/"), "nothing is sent before the readers are named")
        model.answerCircleReply(true)
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.id, 50)
        let sent = body(of: "POST /api/nodes/")
        XCTAssertEqual(sent?["privacy_level"] as? String, "circles")
        XCTAssertNil(sent?["circle_ids"], "a reply has the thread's audience, none of its own")
        // "Don't ask again in this thread": remembered for this thread and user only.
        XCTAssertEqual(defaults.string(forKey: DefaultsKey.circleReplyAck(entryId: 31, userId: 5)), "true")
        let (again, _) = form(NodeFormConfig(parentId: 31, hidePowerFeatures: true))
        await again.start()
        again.content = "second reply"
        await again.submit()
        XCTAssertNil(again.dialog)
    }

    /// The entry above is shared, or taken back, while the reply form is open under it.
    func testAnOpenReplyAsksAgainWhoReadsTheThread() async {
        let shared = sharedParent
        let own = """
        {"id":31,"node_type":"user","content":"p","user":{"id":5,"username":"seowriter"},
         "privacy_level":"private","ai_usage":"chat"}
        """
        var now = own
        StubURLProtocol.install { [self] request in
            path(request) == "/api/nodes/31" ? .json(200, now) : .json(200, "{}")
        }
        let (model, _) = form(NodeFormConfig(parentId: 31, parentPrivacy: .private))
        await model.start()
        XCTAssertNil(model.threadAudienceNames)
        XCTAssertEqual(model.effectivePrivacy, .private)

        now = shared
        model.parentPrivacyChanged(.circles)
        await model.parentAudienceChanged()
        XCTAssertEqual(model.threadAudienceNames, ["anna", "ben", "chidi"])
        XCTAssertEqual(model.effectivePrivacy, .circles)
        XCTAssertFalse(model.sharesEntry, "the reply is no entry of its own to share")

        now = own
        model.parentPrivacyChanged(.private)
        await model.parentAudienceChanged()
        XCTAssertNil(model.threadAudienceNames)
        XCTAssertEqual(model.effectivePrivacy, .private)
    }

    /// The last reader has left, or was taken out of the circle: "Send this reply?" would name nobody.
    func testAReplyInAThreadThatEverybodyElseHasLeftIsSentWithoutTheQuestion() async {
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/40"):
                return .json(200, #"{"id":40,"content":"Mine","user":{"id":5,"username":"seowriter"},"user_id":5,"privacy_level":"circles","ai_usage":"chat","audience":{"entry_id":40,"author":"seowriter","readers":[],"is_author":true,"is_entry":true}}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":50,"parent_id":40}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: 40, hidePowerFeatures: true))
        await model.start()
        XCTAssertEqual(model.threadAudienceNames, [])
        XCTAssertTrue(model.lockPrivacy)
        model.content = "A reply."
        await model.submit()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(result()?.id, 50)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["privacy_level"] as? String, "circles")
    }

    func testEditingASharedEntrySeedsThePickerAndSendsTheAudience() async {
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/9/audience"):
                return .json(200, """
                {"audience":{"entry_id":9,"author":"seowriter","is_author":true,"readers":["ben"],"is_entry":true,
                 "entry_ai_usage":"chat","circle_ids":[3],"usernames":["ben"]},"thread_audience":null}
                """)
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben","chidi"]}"#)
            case ("PUT", "/api/nodes/9"): return .json(200, #"{"node":{"id":9,"content":"same"},"descendants_updated":0}"#)
            default: return .json(200, "{}")
            }
        }
        let shared = NodeFormConfig(edit: .init(nodeId: 9, initialContent: "same", initialPrivacy: .circles,
                                                initialAIUsage: .chat, hasChildren: true))
        let (first, _) = form(shared)
        await first.start()
        XCTAssertEqual(first.audience.circleIds, [3])
        XCTAssertEqual(first.audience.namesText, "@ben")
        XCTAssertFalse(first.audience.changed)
        // Unchanged: saved without asking about the replies.
        await first.submit()
        XCTAssertNil(first.dialog)
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_ids"] as? [Int], [3])
        // The save names the people the form started with, so a person who
        // left meanwhile is not named again (the server leaves them off).
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_usernames_from"] as? [String], ["ben"])
        // A changed audience on an entry with replies asks whether they follow. (A saved form has closed.)
        let (model, result) = form(shared)
        await model.start()
        model.audience.namesChanged("@ben, @chidi ")
        XCTAssertTrue(model.audience.changed)
        await waitForSentence(model)
        await model.submit()
        XCTAssertEqual(model.dialog, .scope)
        model.answerScope(true)
        await model.dialogSubmit?.value
        XCTAssertNotNil(result())
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_usernames"] as? [String], ["ben", "chidi"])
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_usernames_from"] as? [String], ["ben"])
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["apply_to_descendants"] as? Bool, true)
        // The sentence is asked for this very entry: its circles keep the time
        // they were shared with it.
        XCTAssertEqual(body(of: "POST /api/circles/audience-preview")?["node_id"] as? Int, 9)
    }

    private func pathEdit(shared: Bool?) -> (URLRequest) -> StubResponse {
        let threadPath = shared.map { #"{"count":2,"shared":\#($0)}"# } ?? "null"
        return { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/9/audience"):
                return .json(200, """
                {"audience":{"entry_id":9,"author":"seowriter","is_author":true,"readers":["ben"],"is_entry":true,
                 "entry_ai_usage":"chat","circle_ids":[3],"usernames":[]},"thread_audience":null,"thread_path":\(threadPath)}
                """)
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben"]}"#)
            case ("PUT", "/api/nodes/9"): return .json(200, #"{"node":{"id":9,"content":"same"},"descendants_updated":0}"#)
            default: return .json(200, "{}")
            }
        }
    }

    private func editForm() -> NodeFormModel {
        form(NodeFormConfig(edit: .init(nodeId: 9, initialContent: "same", initialPrivacy: .circles,
                                        initialAIUsage: .chat))).0
    }

    func testTheDiscussionAboveAnEntryIsSharedOnlyWhenChosen() async {
        StubURLProtocol.install(pathEdit(shared: false))
        let first = editForm()
        await first.start()
        XCTAssertTrue(first.audience.offersSharePath)
        XCTAssertFalse(first.audience.sharePath, "off by default: sharing an entry does not share what is above it")
        await first.submit()
        let plain = body(of: "PUT /api/nodes/9")
        XCTAssertNotNil(plain)
        XCTAssertNil(plain?["share_path"], "not shared before and not chosen: the flag is left out")
        let model = editForm()
        await model.start()
        model.audience.sharePath = true
        await model.submit()
        let sent = body(of: "PUT /api/nodes/9")
        XCTAssertEqual(sent?["share_path"] as? Bool, true)
        XCTAssertEqual(sent?["circle_ids"] as? [Int], [3])
    }

    func testASharedPathShowsOnAndCanBeTakenBack() async {
        StubURLProtocol.install(pathEdit(shared: true))
        let first = editForm()
        await first.start()
        XCTAssertTrue(first.audience.sharePath)
        await first.submit()
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["share_path"] as? Bool, true)
        let model = editForm()
        await model.start()
        model.audience.sharePath = false
        await model.submit()
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["share_path"] as? Bool, false)
    }

    // MARK: "Loore reads only this thread"

    private func threadOnlyEdit(saved: Bool) -> (URLRequest) -> StubResponse {
        { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/9/audience"):
                return .json(200, """
                {"audience":{"entry_id":9,"author":"seowriter","is_author":true,"readers":["ben"],"is_entry":true,
                 "entry_ai_usage":"chat","circle_ids":[],"usernames":["ben"],"reads_only_thread":\(saved)},"thread_audience":null}
                """)
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben"]}"#)
            case ("PUT", "/api/nodes/9"): return .json(200, #"{"node":{"id":9,"content":"same"},"descendants_updated":0}"#)
            default: return .json(200, "{}")
            }
        }
    }

    func testTheTickIsOffAndIsSentWhenSet() async {
        StubURLProtocol.install(threadOnlyEdit(saved: false))
        let edit = NodeFormConfig(edit: .init(nodeId: 9, initialContent: "same", initialPrivacy: .circles,
                                              initialAIUsage: .chat, hasChildren: true))
        let (first, _) = form(edit)
        await first.start()
        XCTAssertFalse(first.audience.readsOnlyThread)
        await waitForSentence(first)
        // An entry that never had it sends nothing about it.
        await first.submit()
        XCTAssertNotNil(body(of: "PUT /api/nodes/9"))
        XCTAssertNil(body(of: "PUT /api/nodes/9")?["circle_reads_only_thread"])
        // The tick is the thread's: set alone, it asks nothing about the replies.
        let (model, _) = form(edit)
        await model.start()
        model.audience.readsOnlyThread = true
        XCTAssertFalse(model.audience.changed)
        await model.submit()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_reads_only_thread"] as? Bool, true)
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_usernames"] as? [String], ["ben"])
    }

    func testTheSavedTickIsShownAndTakingItAwayIsSent() async {
        StubURLProtocol.install(threadOnlyEdit(saved: true))
        let model = editForm()
        await model.start()
        XCTAssertTrue(model.audience.readsOnlyThread)
        await waitForSentence(model)
        model.audience.readsOnlyThread = false
        await model.submit()
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["circle_reads_only_thread"] as? Bool, false)
    }

    func testANewEntryCarriesTheTickOnlyWhenItIsOn() async {
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben"]}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":42,"privacy_level":"circles"}"#)
            case ("PUT", "/api/nodes/42/audience"): return .json(200, #"{"id":42,"audience":null}"#)
            default: return .json(200, "{}")
            }
        }
        for on in [false, true] {
            let (model, result) = form(NodeFormConfig(parentId: nil))
            model.content = "to ben"
            model.choosePrivacy(.circles)
            model.audience.namesChanged("ben ")
            model.audience.readsOnlyThread = on
            await waitForSentence(model)
            await model.submit()
            XCTAssertEqual(result()?.id, 42)
            // With the entry, and with the second step where the first carried no audience.
            for call in ["POST /api/nodes/", "PUT /api/nodes/42/audience"] {
                XCTAssertNotNil(body(of: call), call)
                XCTAssertEqual(body(of: call)?["circle_reads_only_thread"] as? Bool, on ? true : nil, call)
            }
        }
    }

    /// The second step (`shareCreated`): only a refusal by Loore itself says that no
    /// other user can read the entry. Otherwise it may be shared, and the form says so.
    func testASharingWithoutLooresOwnAnswerIsNotCalledRefused() async {
        let unknown = "The entry is saved. Loore got no answer about sharing it. Open the entry to see who can read it."
        let cases: [(StubResponse, String)] = [
            (.json(400, #"{"error":"Nobody is in this circle."}"#),
             "The entry is saved and no other user can read it. Sharing it did not work: Nobody is in this circle."),
            (.json(500, #"{"error":"DB error sharing the entry"}"#),
             "The entry is saved and no other user can read it. Sharing it did not work: DB error sharing the entry"),
            (.html(502, "<html>Bad Gateway</html>"), unknown),
            (.html(504, "<html>Gateway Time-out</html>"), unknown),
            (.json(503, #"{"error":"Service unavailable"}"#), unknown),
            (.html(200, "<html>A page of the network</html>"), unknown),
            (StubResponse(failWith: URLError(.networkConnectionLost)), unknown),
        ]
        for (answer, said) in cases {
            StubURLProtocol.install { [self] request in
                switch (request.httpMethod ?? "", path(request)) {
                case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben"]}"#)
                case ("POST", "/api/nodes/"): return .json(201, #"{"id":42,"privacy_level":"circles"}"#)
                case ("PUT", "/api/nodes/42/audience"): return answer
                default: return .json(200, "{}")
                }
            }
            let (model, result) = form(NodeFormConfig(parentId: nil))
            model.content = "to ben"
            model.choosePrivacy(.circles)
            model.audience.namesChanged("ben ")
            await waitForSentence(model)
            await model.submit()
            XCTAssertEqual(result()?.id, 42, "the entry is saved")
            XCTAssertEqual(app.toasts.toasts.last?.message, said)
        }
    }

    func testAnAIReplySaysWhatItWasWrittenWithOnceOthersAreToReadIt() async {
        let statement = "Loore wrote this with your profile and one of your private entries in view."
        StubURLProtocol.install { [self] request in
            path(request) == "/api/nodes/40/audience"
                ? .json(200, #"{"audience":null,"thread_audience":null,"written_with":"\#(statement)"}"#) : .json(200, "{}")
        }
        func edit(isAIReply: Bool) -> NodeFormModel {
            form(NodeFormConfig(edit: .init(nodeId: 40, initialContent: "x", initialPrivacy: .private,
                                            initialAIUsage: .chat, isAIReply: isAIReply))).0
        }
        let reply = edit(isAIReply: true)
        await reply.start()
        XCTAssertEqual(reply.writtenWith, statement)
        XCTAssertNil(PrivacySelectorView.writtenWithLine(reply.writtenWith, privacy: .private))
        XCTAssertEqual(PrivacySelectorView.writtenWithLine(reply.writtenWith, privacy: .circles), statement)
        XCTAssertEqual(PrivacySelectorView.writtenWithLine(reply.writtenWith, privacy: .public), statement)
        XCTAssertNil(PrivacySelectorView.writtenWithLine(nil, privacy: .circles))
        let typed = edit(isAIReply: false)
        await typed.start()
        XCTAssertNil(typed.writtenWith)
    }

    func testAnEntryWithNothingAboveItIsNotAsked() async {
        StubURLProtocol.install(pathEdit(shared: nil))
        let model = editForm()
        await model.start()
        XCTAssertFalse(model.audience.offersSharePath)
        await model.submit()
        let sent = body(of: "PUT /api/nodes/9")
        XCTAssertNotNil(sent)
        XCTAssertNil(sent?["share_path"])
        // A new entry without a parent is not asked either.
        let (fresh, _) = form(NodeFormConfig(parentId: nil))
        await fresh.start()
        XCTAssertFalse(fresh.audience.offersSharePath)
    }

    func testANewEntryUnderTheUsersOwnNodeCanTakeTheDiscussionAlong() async {
        let parentJSON = """
        {"id":20,"content":"earlier","node_type":"user","user":{"id":5,"username":"seowriter"},
         "privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}
        """
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/20"): return .json(200, parentJSON)
            case ("POST", "/api/circles/audience-preview"): return .json(200, #"{"readers":["ben"]}"#)
            case ("POST", "/api/nodes/"):
                let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
                if (sent?["content"] as? String) == "refused" {
                    return .json(400, #"{"error":"A prompt cannot be shared on its own.","code":"circle_prompt_node"}"#)
                }
                return .json(201, #"{"id":21,"parent_id":20,"privacy_level":"circles","audience_set":true}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: 20))
        await model.start()
        XCTAssertTrue(model.audience.offersSharePath)
        XCTAssertFalse(model.audience.sharePath)
        model.content = "the one I share"
        model.choosePrivacy(.circles)
        model.audience.toggle(3)
        model.audience.sharePath = true
        // The entry above gets another AI usage meanwhile, so the form reads it again: the tick stays.
        await model.parentAIUsageChanged(.chat)
        XCTAssertTrue(model.audience.sharePath)
        await waitForSentence(model)
        await model.submit()
        XCTAssertEqual(result()?.id, 21)
        // The check before saving carried the text, the parent and the
        // discussion share, so the discussion's quotes are checked too.
        let checked = body(of: "POST /api/circles/audience-preview")
        XCTAssertEqual(checked?["content"] as? String, "the one I share")
        XCTAssertEqual(checked?["parent_id"] as? Int, 20)
        XCTAssertEqual(checked?["share_path"] as? Bool, true)
        let sent = body(of: "POST /api/nodes/")
        XCTAssertEqual(sent?["share_path"] as? Bool, true)
        XCTAssertEqual(sent?["circle_ids"] as? [Int], [3])
        // The server's refusal is shown in its own words.
        let (refused, _) = form(NodeFormConfig(parentId: 20))
        await refused.start()
        refused.content = "refused"
        refused.choosePrivacy(.circles)
        refused.audience.toggle(3)
        await waitForSentence(refused)
        await refused.submit()
        XCTAssertEqual(refused.error, "A prompt cannot be shared on its own.")
    }

    func testAReplyUnderSomeoneElsesNodeIsNotAsked() async {
        let parent = sharedParent
        StubURLProtocol.install { [self] request in
            path(request) == "/api/nodes/31" ? .json(200, parent) : .json(200, "{}")
        }
        let (model, _) = form(NodeFormConfig(parentId: 31))
        await model.start()
        XCTAssertFalse(model.audience.offersSharePath, "a reply in a shared thread has the thread's people")
    }

    func testAReplyUnderTheUsersOwnOnlyMeNodeInSomeoneElsesThreadIsOnlyMe() async throws {
        // The user's own AI reply, kept to Only me, in a thread someone else
        // shared: the server says a reply under it can only be Only me.
        let parent = """
        {"id":32,"node_type":"llm","content":"my private AI reply","privacy_level":"private","ai_usage":"chat",
         "user":{"id":9,"username":"gpt-6-luna"},"human_owner_username":"seowriter","parent_user_id":5,
         "reply_only_private":true,"children":[],"ancestors":[]}
        """
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/32"): return .json(200, parent)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":60,"parent_id":32}"#)
            default: return .json(200, "{}")
            }
        }
        // An account whose Default privacy is Public: that must not reach the request.
        let publicUser = Self.circlesUserJSON.replacingOccurrences(of: #""default_privacy_level":"private""#,
                                                                   with: #""default_privacy_level":"public""#)
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, publicUser))
        let (model, result) = form(NodeFormConfig(parentId: 32))
        await model.start()
        XCTAssertTrue(model.onlyMe)
        XCTAssertEqual(model.effectivePrivacy, .private)
        XCTAssertFalse(model.audience.offersSharePath)
        XCTAssertFalse(model.sharesEntry)
        await model.parentAIUsageChanged(.chat)
        XCTAssertEqual(model.effectivePrivacy, .private, "also after the form has read it again")
        model.content = "a note to myself"
        await model.submit()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(result()?.id, 60)
        let sent = body(of: "POST /api/nodes/")
        XCTAssertEqual(sent?["privacy_level"] as? String, "private")
        XCTAssertNil(sent?["circle_ids"])
    }

    /// The account was read before Circles was switched on for it. The server names readers only since then,
    /// so the form names them too, and doesn't say that Circles is coming soon.
    func testAnAnswerThatNamesReadersCountsBeforeTheAccountsData() async throws {
        let user = try decode(CurrentUser.self, StubbedAppTestCase.userJSON)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
        let parent = sharedParent
        StubURLProtocol.install { [self] request in
            path(request) == "/api/nodes/31" ? .json(200, parent) : .json(200, "{}")
        }
        let (model, _) = form(NodeFormConfig(parentId: 31))
        await model.start()
        XCTAssertEqual(model.threadAudienceNames, ["anna", "ben", "chidi"])
        XCTAssertTrue(model.lockPrivacy)
        model.content = "hi"
        await model.submit()
        XCTAssertEqual(model.dialog, .circleReply)
        XCTAssertFalse(calls.contains("POST /api/nodes/"))
    }

    func testWithCirclesOffTheFormIsAsBefore() async throws {
        let user = try decode(CurrentUser.self, StubbedAppTestCase.userJSON)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
        // While it is off the server names nobody.
        let parent = #"{"id":31,"content":"x","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"circles","ai_usage":"chat"}"#
        StubURLProtocol.install { [self] request in
            switch (request.httpMethod ?? "", path(request)) {
            case ("GET", "/api/nodes/31"): return .json(200, parent)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":50}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: 31))
        await model.start()
        XCTAssertNil(model.threadAudienceNames)
        XCTAssertFalse(model.sharesEntry)
        model.content = "hi"
        await model.submit()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(result()?.id, 50)
        XCTAssertFalse(calls.contains("POST /api/circles/audience-preview"))
    }

    // MARK: The thread

    private func thread(_ json: String) async -> ThreadModel {
        StubURLProtocol.install { [self] request in
            if path(request) == "/api/nodes/31" { return .json(200, json) }
            if path(request) == "/api/nodes/31/llm" { return .json(202, #"{"node_id":77,"status":"pending"}"#) }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: 31, awaitLLM: nil, app: app)
        await model.load()
        await model.shownReport?.value
        return model
    }

    private func waitFor(_ call: String) async {
        for _ in 0..<40 where !calls.contains(call) {
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
    }

    private func waitForDialog(_ model: ThreadModel) async {
        for _ in 0..<40 where !model.showAIReplyDialog {
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
    }

    private func clearAIReplyMemory() {
        for entry in [30, 31] {
            for key in [DefaultsKey.circleAiReplyAck(entryId: entry, userId: 5), DefaultsKey.circleReplyAck(entryId: entry, userId: 5),
                        "loore_circle_ai_reply_privacy_5_\(entry)"] {
                UserDefaults.standard.removeObject(forKey: key)
            }
        }
    }

    /// seowriter's own reply (node 31) in anna's shared thread (entry 30): where a
    /// member asks for an AI reply (the public rule, Peter 2026-11-12).
    private var ownSharedReply: String {
        sharedParent
            .replacingOccurrences(of: #""user": {"id": 9, "username": "anna"}"#,
                                  with: #""user": {"id": 5, "username": "seowriter"}"#)
            .replacingOccurrences(of: #""entry_id": 31"#, with: #""entry_id": 30"#)
            .replacingOccurrences(of: #""is_entry": true"#, with: #""is_entry": false"#)
            .replacingOccurrences(of: #""ancestors": []"#,
                                  with: #""ancestors": [{"id": 30, "content": "Leaving in March", "node_type": "user", "user_id": 9, "username": "anna", "ai_usage": "chat", "privacy_level": "circles"}]"#)
    }

    func testAReaderHasNoLLMResponseUnderSomeoneElsesNode() async {
        // The public rule (Peter, 2026-11-12): under anna's entry the reader writes
        // a reply first; the note says how to ask.
        let model = await thread(sharedParent)
        XCTAssertTrue(model.isCircleThread)
        XCTAssertTrue(model.isForeignShared)
        XCTAssertFalse(model.isOwner, "the entry is anna's")
        XCTAssertFalse(model.showCraftBar(craftMode: true, autoGenerate: true))
        XCTAssertFalse(model.showCraftBar(craftMode: false, autoGenerate: false))
        XCTAssertEqual(CirclesWording.foreignSharedNoteOthers,
                       "Before your reply is sent, Loore names the people who will see it. To ask your AI, write your reply first and press LLM Response under it. No other user sees the AI reply until you share it.")
    }

    func testAReaderGeneratesAnAIReplyWithTheNormalRequest() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        // "Don't ask again" for typed replies does not matter for an AI reply.
        UserDefaults.standard.set("true", forKey: DefaultsKey.circleReplyAck(entryId: 30, userId: 5))
        let model = await thread(ownSharedReply)
        XCTAssertTrue(model.isCircleThread)
        XCTAssertTrue(model.isSharedThread)
        XCTAssertTrue(model.isForeignShared)
        XCTAssertTrue(model.isOwner, "his own reply in anna's thread")
        XCTAssertFalse(model.autoGenerateActive(true), "no AI reply is generated automatically in a shared thread")
        // The control shows for a reader on his own node, with or without Craft mode.
        XCTAssertTrue(model.showCraftBar(craftMode: true, autoGenerate: true))
        XCTAssertTrue(model.showCraftBar(craftMode: false, autoGenerate: true))
        XCTAssertNil(model.aiReplyOffReason)
        // Every AI reply is created private (Peter, 2026-11-12): with no prompt
        // of someone else's reading the reader's data, nothing is asked.
        model.aiReplyPressed()
        await waitFor("POST /api/nodes/31/llm")
        XCTAssertFalse(model.showAIReplyDialog)
        let sent = body(of: "POST /api/nodes/31/llm")
        XCTAssertNil(sent?["circle_ask"], "the normal request: no circle_ask")
        // No model unless one was picked on the page (#791): the server runs the
        // reply on the requester's own (`resolve_chat_model`).
        XCTAssertNil(sent?["model"], "no model picked: the server uses the requester's own")
        XCTAssertEqual(sent?["source_mode"] as? String, "textmode")
        XCTAssertNil(sent?["privacy_level"], "the server makes every AI reply private")
        XCTAssertNil(sent?["ai_reads_ack"], "the thread has no ai_reads_key: nothing to acknowledge")
        XCTAssertNil(sent?["auto_generate"], "LLM Response is the user's own request")
        XCTAssertNil(UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)))
    }

    /// The reader's own reply in the shared thread, with a prompt someone else shared
    /// (edited, or written from scratch) that fills in the reader's data.
    private func keyedParent(_ key: String, reads: String = #"["profile"]"#) -> String {
        ownSharedReply.replacingOccurrences(of: #""entry_ai_usage": "chat""#,
                                            with: #""entry_ai_usage": "chat", "ai_reads": \#(reads), "ai_reads_key": "\#(key)""#)
    }

    func testTheDialogNamesNobodyAndTheAgreementGoesWithTheRequest() async throws {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        let model = await thread(keyedParent("k1", reads: #"["profile","memory"]"#))
        XCTAssertEqual(model.audience?.aiReadsKey, "k1")
        XCTAssertEqual(model.aiReplyReads, ["profile", "memory"])
        model.aiReplyPressed()
        await waitForDialog(model)
        XCTAssertTrue(model.showAIReplyDialog)
        XCTAssertFalse(calls.contains("POST /api/nodes/31/llm"), "no key is sent before the user saw the list")
        XCTAssertEqual(CircleReplyDialog.body(names: model.aiReplyNames, aiReply: true, aiReads: model.aiReplyReads),
                       "No other user will see it. Your AI reads your profile and memory for this reply, as the prompt shared in this thread asks.")
        model.aiReplyConfirmed(dontAskAgain: true)
        await waitFor("POST /api/nodes/31/llm")
        let sent = body(of: "POST /api/nodes/31/llm")
        XCTAssertEqual(sent?["ai_reads_ack"] as? String, "private:k1")
        XCTAssertNil(sent?["privacy_level"])
        // "Don't ask again" stores the key that was shown, not a yes.
        XCTAssertEqual(UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)),
                       "private:k1")
        // The same key later: not asked, and the stored value is sent.
        let same = await thread(keyedParent("k1"))
        let go = await same.confirmAIReply()
        XCTAssertEqual(go, ThreadModel.AIReplyGo(ack: "private:k1"))
        XCTAssertFalse(same.showAIReplyDialog)
        XCTAssertEqual(same.llmRequestBody(ack: go?.ack)["ai_reads_ack"], .string("private:k1"))
    }

    func testAnOlderDefaultPromptSaysItIsOld() async {
        // Peter, 2026-11-12: "show the dialog for older defaults, but warn the user that they are old".
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        XCTAssertEqual(CircleReplyDialog.body(names: [], aiReply: true, aiReads: ["profile", "memory"], olderDefault: true),
                       "This thread uses an older version of Loore's own prompt. No other user will see the reply. Your AI reads your profile and memory for it.")
        XCTAssertEqual(CircleReplyDialog.body(names: [], aiReply: true, aiReads: [], olderDefault: true),
                       "This thread uses an older version of Loore's own prompt. No other user will see the reply.")
        let older = keyedParent("k1", reads: #"["profile","memory"]"#)
            .replacingOccurrences(of: #""ai_reads_key": "k1""#, with: #""ai_reads_key": "k1", "ai_reads_older_default": true"#)
        let model = await thread(older)
        XCTAssertTrue(model.aiReplyOlderDefault)
        model.aiReplyPressed()
        await waitForDialog(model)
        XCTAssertTrue(model.showAIReplyDialog)
        XCTAssertFalse(calls.contains("POST /api/nodes/31/llm"))
        model.aiReplyConfirmed(dontAskAgain: false)
        await waitFor("POST /api/nodes/31/llm")
        XCTAssertEqual(body(of: "POST /api/nodes/31/llm")?["ai_reads_ack"] as? String, "private:k1")
        // An edited prompt keeps the usual words.
        let edited = await thread(keyedParent("k2"))
        XCTAssertFalse(edited.aiReplyOlderDefault)
    }

    func testAStoredKeyThatDiffersShowsTheDialogAgain() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        let key = DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)
        for stored in ["private:k1", "k1", "1", "true"] {
            UserDefaults.standard.set(stored, forKey: key)
            let model = await thread(keyedParent("k2", reads: #"["profile","memory"]"#))
            model.aiReplyPressed()
            await waitForDialog(model)
            XCTAssertTrue(model.showAIReplyDialog, "stored \(stored) is not the thread's key")
            XCTAssertFalse(calls.contains("POST /api/nodes/31/llm"))
            model.showAIReplyDialog = false
        }
        typealias Go = ThreadModel.AIReplyGo
        func standing(_ stored: String?, _ key: String) -> Go? {
            ThreadModel.aiReplyStanding(stored: stored, key: key)
        }
        XCTAssertEqual(standing("private:k2", "k2"), Go(ack: "private:k2"))
        // A bare key an earlier version stored for the same list counts too.
        XCTAssertEqual(standing("k2", "k2"), Go(ack: "k2"))
        XCTAssertNil(standing("k1", "k2"))
        XCTAssertNil(standing("private:k1", "k2"))
        XCTAssertNil(standing("1", "k2"))
        XCTAssertNil(standing(nil, "k2"))
        // Without a key there is nothing to agree to, whatever is stored.
        XCTAssertEqual(standing(nil, ""), Go(ack: nil))
        XCTAssertEqual(standing("private:k1", ""), Go(ack: nil))
    }

    /// The user's own AI reply, kept to Only me, in a shared thread: no
    /// `audience`; `thread_ai_reads` when the server sends it.
    private func ownOnlyMeReply(key: String? = "k1") -> String {
        let reads = key.map { #","thread_ai_reads":{"entry_id":30,"ai_reads":["profile"],"ai_reads_key":"\#($0)"}"# } ?? ""
        return #"{"id":31,"node_type":"llm","content":"my own AI reply","privacy_level":"private","ai_usage":"chat","#
            + #""llm_model":"gpt-6-luna","user":{"id":9,"username":"gpt-6-luna"},"human_owner_username":"seowriter","#
            + #""parent_user_id":5,"llm_task_status":"completed","children":[],"ancestors":[]"# + reads + "}"
    }

    func testUnderOnesOwnOnlyMeReplyTheAgreementIsAskedTheSameWay() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        UserDefaults.standard.removeObject(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5))
        defer { UserDefaults.standard.removeObject(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)) }
        let model = await thread(ownOnlyMeReply())
        XCTAssertNil(model.audience)
        XCTAssertFalse(model.isCircleThread)
        XCTAssertEqual(model.threadReads?.aiReadsKey, "k1")
        model.aiReplyPressed()
        await waitForDialog(model)
        XCTAssertTrue(model.showAIReplyDialog, "the key is not sent before the user saw the list")
        XCTAssertFalse(calls.contains("POST /api/nodes/31/llm"))
        XCTAssertEqual(CircleReplyDialog.body(names: model.aiReplyNames, aiReply: true, aiReads: model.aiReplyReads),
                       "No other user will see it. Your AI reads your profile for this reply, as the prompt shared in this thread asks.")
        model.aiReplyConfirmed(dontAskAgain: true)
        await waitFor("POST /api/nodes/31/llm")
        XCTAssertEqual(body(of: "POST /api/nodes/31/llm")?["ai_reads_ack"] as? String, "private:k1")
        XCTAssertEqual(UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)),
                       "private:k1")
    }

    /// Counts the requests a stub has answered.
    private final class Count: @unchecked Sendable { var value = 0 }

    func testARefusedRequestIsRetriedOnceThenItsMessageIsShown() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        // The page knows of nothing to agree to; the server keeps refusing,
        // then (fourth time on) accepts: a page that kept retrying would
        // send more than two requests and never show the message.
        let parent = ownOnlyMeReply(key: nil)
        let refused = Count()
        StubURLProtocol.install { [self] request in
            if path(request) == "/api/nodes/31" { return .json(200, parent) }
            if path(request) == "/api/nodes/31/llm" {
                refused.value += 1
                if refused.value <= 4 {
                    return .json(409, #"{"code":"circle_ai_reads_changed","error":"The prompt asks for more.","ai_reads":["memory"],"ai_reads_key":"k\#(refused.value)"}"#)
                }
                return .json(202, #"{"node_id":77,"status":"pending"}"#)
            }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: 31, awaitLLM: nil, app: app)
        await model.load()
        model.aiReplyPressed()
        for _ in 0..<60 where app.toasts.toasts.isEmpty {
            try? await Task.sleep(nanoseconds: 50_000_000)
            if model.showAIReplyDialog { model.aiReplyConfirmed(dontAskAgain: false) }
        }
        XCTAssertFalse(app.toasts.toasts.isEmpty, "the refusal is shown")
        XCTAssertEqual(calls.filter { $0 == "POST /api/nodes/31/llm" }.count, 2)
        XCTAssertFalse(model.llmRequesting)
    }

    func testPlaceholdersOfSomeoneElsesPromptReadAsBeforeOutsideSharedThreads() async throws {
        // A public prompt of someone else's: "[… not available]", as on main.
        let model = await thread(#"{"id":31,"node_type":"user","content":"{user_profile}","privacy_level":"public","#
            + #""ai_usage":"chat","user":{"id":8,"username":"anna"},"children":[],"ancestors":[]}"#)
        XCTAssertFalse(model.isOwner)
        XCTAssertTrue(model.artifactsForOwner)
        // A prompt shared with the reader in a circle shows their own, else the placeholder.
        let shared = await thread(sharedParent)
        XCTAssertFalse(shared.isOwner)
        XCTAssertFalse(shared.artifactsForOwner)
    }

    func testAChangedListReopensTheDialogAndTheRetryCarriesTheNewKey() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        // The user ticked "Don't ask again" for k1; the server's list has changed since.
        UserDefaults.standard.set("private:k1", forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5))
        let parent = keyedParent("k1")
        StubURLProtocol.install { [self] request in
            if path(request) == "/api/nodes/31" { return .json(200, parent) }
            if path(request) == "/api/nodes/31/llm" {
                let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
                if (sent?["ai_reads_ack"] as? String) != "private:k2" {
                    return .json(409, """
                    {"code":"circle_ai_reads_changed","error":"What your AI reads for this reply has changed.",
                     "ai_reads":["profile","whole archive of writing"],"ai_reads_key":"k2"}
                    """)
                }
                return .json(202, #"{"node_id":77,"status":"pending"}"#)
            }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: 31, awaitLLM: nil, app: app)
        await model.load()
        model.aiReplyPressed()          // k1 is stored: no dialog, the request carries it
        await waitForDialog(model)      // 409: the dialog comes with the new list
        XCTAssertTrue(model.showAIReplyDialog)
        XCTAssertEqual(model.audience?.aiReads, ["profile", "whole archive of writing"])
        XCTAssertEqual(model.audience?.aiReadsKey, "k2")
        XCTAssertEqual(body(of: "POST /api/nodes/31/llm")?["ai_reads_ack"] as? String, "private:k1")
        XCTAssertEqual(calls.filter { $0 == "POST /api/nodes/31/llm" }.count, 1, "no retry before the user agrees")
        XCTAssertTrue(app.toasts.toasts.isEmpty, "this answer is not an error to show")
        XCTAssertEqual(CircleReplyDialog.body(names: model.aiReplyNames, aiReply: true, aiReads: model.aiReplyReads),
                       "No other user will see it. Your AI reads your profile and whole archive of writing for this reply, as the prompt shared in this thread asks.")
        model.aiReplyConfirmed(dontAskAgain: false)
        for _ in 0..<40 where calls.filter({ $0 == "POST /api/nodes/31/llm" }).count < 2 {
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        XCTAssertEqual(body(of: "POST /api/nodes/31/llm")?["ai_reads_ack"] as? String, "private:k2")
        XCTAssertFalse(model.llmRequesting)
        // Not ticked this time: the stored key stays the old one, so the next reply asks again.
        XCTAssertEqual(UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)),
                       "private:k1")
    }

    func testCancellingAfterAChangedListSendsNoSecondRequest() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        UserDefaults.standard.set("private:k1", forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5))
        let parent = keyedParent("k1")
        StubURLProtocol.install { [self] request in
            if path(request) == "/api/nodes/31" { return .json(200, parent) }
            if path(request) == "/api/nodes/31/llm" {
                return .json(409, #"{"code":"circle_ai_reads_changed","error":"changed","ai_reads":["memory"],"ai_reads_key":"k2"}"#)
            }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: 31, awaitLLM: nil, app: app)
        await model.load()
        model.aiReplyPressed()
        await waitForDialog(model)
        model.showAIReplyDialog = false
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(calls.filter { $0 == "POST /api/nodes/31/llm" }.count, 1)
        XCTAssertFalse(model.llmRequesting)
    }

    func testCancellingTheAIDialogSendsNothing() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        let model = await thread(keyedParent("k1"))
        model.aiReplyPressed()
        await waitForDialog(model)
        model.showAIReplyDialog = false   // Cancel, or the dialog closed any other way
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertFalse(calls.contains("POST /api/nodes/31/llm"))
        XCTAssertNil(UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: 30, userId: 5)))
    }

    func testAChoiceStoredByAnEarlierVersionChangesNothing() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        // "AI reply: Shared with this thread / Only me" is gone: every AI reply is private.
        UserDefaults.standard.set("shared", forKey: "loore_circle_ai_reply_privacy_5_30")
        let model = await thread(ownSharedReply)
        XCTAssertNil(model.llmRequestBody()["privacy_level"])
        model.aiReplyPressed()
        await waitFor("POST /api/nodes/31/llm")
        XCTAssertNil(body(of: "POST /api/nodes/31/llm")?["privacy_level"])
    }

    func testTheAIReplyControlIsOffWhenTheEntryIsNone() async {
        clearAIReplyMemory()
        let model = await thread(ownSharedReply.replacingOccurrences(of: #""entry_ai_usage": "chat""#,
                                                                    with: #""entry_ai_usage": "none""#))
        XCTAssertEqual(model.aiReplyOffReason, "@anna set this entry's AI usage to None, so no AI can read it.")
        XCTAssertTrue(model.showCraftBar(craftMode: false, autoGenerate: true), "the control stays, disabled, with the reason")
        model.aiReplyPressed()
        try? await Task.sleep(nanoseconds: 150_000_000)
        XCTAssertFalse(model.showAIReplyDialog)
        XCTAssertFalse(calls.contains("POST /api/nodes/31/llm"))
    }

    func testAnAIReplyBelongsToWhoeverAskedForIt() async throws {
        clearAIReplyMemory()
        let json = String(data: try fixture("node_shared_ai_reply.json"), encoding: .utf8) ?? "{}"
        let model = await thread(json)
        // ben's AI wrote the focal reply under anna's entry: not seowriter's, so no
        // LLM Response under it (the public rule, Peter 2026-11-12).
        XCTAssertFalse(model.isOwner)
        XCTAssertFalse(model.showCraftBar(craftMode: false, autoGenerate: true))
        // The reply seowriter's AI wrote under it is seowriter's, whatever parent_user_id says.
        XCTAssertTrue(model.ownedByMe(userId: 9, parentUserId: 12, nodeType: .llm, humanOwnerUsername: "seowriter"))
        XCTAssertFalse(model.ownedByMe(userId: 9, parentUserId: 5, nodeType: .llm, humanOwnerUsername: "ben"))
        // Without the name (a private thread): parent_user_id decides, as before.
        XCTAssertTrue(model.ownedByMe(userId: 9, parentUserId: 5, nodeType: .llm))
        // Its edit form is told it is an AI reply.
        let child = try XCTUnwrap(model.node?.children.first)
        XCTAssertTrue(model.target(child).isAIReply)
    }

    func testEditingAnAIReplyInASharedThreadOffersOnlyMeAndTheThread() async {
        StubURLProtocol.install { [self] request in
            if path(request) == "/api/nodes/40/audience" {
                return .json(200, """
                {"audience":null,"thread_audience":{"entry_id":31,"author":"anna","is_author":false,
                 "readers":["ben","seowriter"],"is_entry":false,"entry_ai_usage":"chat"}}
                """)
            }
            if path(request) == "/api/nodes/40" { return .json(200, #"{"node":{"id":40,"content":"x"},"descendants_updated":0}"#) }
            return .json(200, "{}")
        }
        // The owner shares the private AI reply with the thread once it is written.
        let (model, _) = form(NodeFormConfig(edit: .init(nodeId: 40, initialContent: "x", initialPrivacy: .private,
                                                           initialAIUsage: .chat, isAIReply: true)))
        await model.start()
        XCTAssertTrue(model.hidePublic)
        XCTAssertEqual(model.threadAudienceNames, ["anna", "ben"])
        XCTAssertFalse(model.sharesEntry, "Circles here is the thread's people: no picker, no other circle")
        model.choosePrivacy(.circles)
        await model.submit()
        let sent = body(of: "PUT /api/nodes/40")
        XCTAssertEqual(sent?["privacy_level"] as? String, "circles")
        XCTAssertNil(sent?["circle_ids"])
        // A typed reply in the same thread keeps its choices.
        let (typed, _) = form(NodeFormConfig(edit: .init(nodeId: 40, initialContent: "x", initialPrivacy: .circles,
                                                           initialAIUsage: .chat)))
        await typed.start()
        XCTAssertFalse(typed.hidePublic)
    }

    func testInHerOwnSharedThreadTheAuthorHasLLMResponseAndNoAutoGenerate() async {
        clearAIReplyMemory()
        defer { clearAIReplyMemory() }
        let own = """
        {"id":31,"content":"mine","node_type":"user","user":{"id":5,"username":"seowriter"},
         "privacy_level":"circles","ai_usage":"chat","child_count":0,"children":[],"ancestors":[],
         "audience":{"entry_id":31,"author":"seowriter","is_author":true,"readers":["ben"],"is_entry":true,
                     "entry_ai_usage":"chat","circle_ids":[3],"usernames":[]}}
        """
        let model = await thread(own)
        XCTAssertTrue(model.isCircleThread)
        XCTAssertTrue(model.isSharedThread)
        XCTAssertFalse(model.isForeignShared)
        // Auto-generate is off in circles, for the author too (Peter, 2026-11-12),
        // and LLM Response shows without Craft mode, as in a public thread.
        XCTAssertFalse(model.autoGenerateActive(true))
        XCTAssertTrue(model.showCraftBar(craftMode: false, autoGenerate: true))
        XCTAssertNil(model.aiReplyOffReason)
        // Her AI reply is hers alone until she shares it: nothing to name first.
        model.aiReplyPressed()
        await waitFor("POST /api/nodes/31/llm")
        XCTAssertFalse(model.showAIReplyDialog)
        XCTAssertNil(body(of: "POST /api/nodes/31/llm")?["privacy_level"])
        XCTAssertNil(UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: 31, userId: 5)))
        // A new entry under it: no automatic reply.
        var auto = true
        let binding = Binding(get: { auto }, set: { auto = $0 })
        let reply = try? await model.tryAutoGenerate(for: 31, chainAIUsages: [.chat], autoGenerate: binding,
                                                     entryPrivacy: .circles)
        XCTAssertNil(reply ?? nil)
        XCTAssertTrue(auto, "the stored preference is left as it was")
    }

    func testMyPrivateAIReplyUnderACircleEntryCarriesTheNote() async {
        clearAIReplyMemory()
        // ben's (here: seowriter's) own AI reply, private, under anna's circle entry.
        let json = #"{"id":31,"node_type":"llm","content":"my own AI reply","privacy_level":"private","ai_usage":"chat","#
            + #""llm_model":"gpt-6-luna","user":{"id":9,"username":"gpt-6-luna"},"human_owner_username":"seowriter","#
            + #""parent_user_id":8,"llm_task_status":"completed","children":[],"#
            + #""ancestors":[{"id":30,"node_type":"user","content":"anna's entry","user_id":8,"username":"anna","#
            + #""privacy_level":"circles","ai_usage":"chat"}]}"#
        let model = await thread(json)
        XCTAssertTrue(model.focalShowsPrivateReplyNote)
        XCTAssertEqual(SharedThread.privateReplyNote, "No other user sees this reply")
        // In the list of replies under anna's entry the reply is the viewer's by
        // its requester's name, though the node it answers is anna's.
        XCTAssertTrue(model.showsPrivateReplyNote(nodeType: .llm, llmModel: "gpt-6-luna", userId: 9, parentUserId: 8,
                                                  humanOwnerUsername: "seowriter", privacy: .private,
                                                  parentPrivacy: .circles))
        XCTAssertFalse(model.showsPrivateReplyNote(nodeType: .llm, llmModel: "gpt-6-luna", userId: 9, parentUserId: 8,
                                                   humanOwnerUsername: "ben", privacy: .private,
                                                   parentPrivacy: .circles))
        // Once shared with the thread, the note goes.
        let shared = await thread(json.replacingOccurrences(of: #""privacy_level":"private""#,
                                                             with: #""privacy_level":"circles""#))
        XCTAssertFalse(shared.focalShowsPrivateReplyNote)
    }

    func testAThreadThatIsNotSharedAsksNothing() async {
        let plain = """
        {"id":31,"content":"mine","node_type":"user","user":{"id":5,"username":"seowriter"},
         "privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}
        """
        let model = await thread(plain)
        XCTAssertFalse(model.isCircleThread)
        XCTAssertFalse(model.isSharedThread)
        model.aiReplyPressed()
        await waitFor("POST /api/nodes/31/llm")
        XCTAssertFalse(model.showAIReplyDialog)
        XCTAssertNil(body(of: "POST /api/nodes/31/llm")?["privacy_level"])
    }
}

/// The share step, the banner and "Shared with you" drawn in a window, light and
/// dark, into `TEST_RUNNER_LOORE_SNAPSHOT_DIR` (for a look; nothing is compared).
/// Skipped without it, as `PlusButtonRenderingTests`.
@MainActor
final class CirclesRenderingTests: StubbedAppTestCase {
    private var dir: URL!

    override func setUp() async throws {
        try await super.setUp()
        guard let path = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !path.isEmpty else {
            throw XCTSkip("set TEST_RUNNER_LOORE_SNAPSHOT_DIR to draw the Circles screens")
        }
        dir = URL(fileURLWithPath: path)
        let user = try decode(CurrentUser.self, CirclesFormTests.circlesUserJSON)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
        let circles = String(data: try fixture("circles.json"), encoding: .utf8) ?? "{}"
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/circles": return .json(200, circles)
            case "/api/circles/audience-preview": return .json(200, #"{"readers":["anna","ben"]}"#)
            case "/api/circles/line-on-home":
                return .json(200, #"{"line":{"entry_id":50,"node_id":77,"username":"matis"}}"#)
            case "/api/circles/shared-with-me": return .json(200, """
                {"people":[{"username":"anna","entries":[
                   {"id":5,"title":"@anna and @seowriter","preview":"What @anna read","created_at":"2025-10-28T09:00:00Z","by_loore":true},
                   {"id":6,"title":"Leaving in March","preview":"I told the team today.","created_at":"2025-10-27T09:00:00Z"}]},
                 {"username":null,"entries":[{"id":8,"title":"@seowriter and @dana","preview":"","created_at":"2025-10-20T09:00:00Z","by_loore":true}]}],
                 "hidden":[]}
                """)
            default: return .json(404, #"{"error":"not found"}"#)
            }
        }
    }

    private func draw(_ name: String, _ page: AnyView, typeSize: DynamicTypeSize = .large) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        for scheme in [ColorScheme.light, .dark] {
            let window = UIWindow(windowScene: scene)
            window.frame = scene.screen.bounds
            window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
            window.rootViewController = UIHostingController(
                rootView: page.environment(app).environment(\.dynamicTypeSize, typeSize))
            window.makeKeyAndVisible()
            RunLoop.main.run(until: Date().addingTimeInterval(1.5))
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            window.isHidden = true
            try image.pngData()?.write(to: dir.appendingPathComponent("\(name)-\(scheme == .dark ? "dark" : "light").png"))
        }
    }

    func testTheShareStepTheBannerAndTheList() throws {
        let share = CircleAudienceState(api: app.api)
        share.seed(circleIds: [3], usernames: [], readsOnlyThread: true)
        share.offerSharePath()
        func selector(_ audience: CircleAudienceState, privacy: PrivacyLevel, writtenWith: String? = nil) -> AnyView {
            AnyView(ScrollView {
                PrivacySelectorView(privacy: .constant(privacy), aiUsage: .constant(.chat), audience: audience,
                                    writtenWith: writtenWith)
                    .padding(20)
            }
            .loorePageBackground())
        }
        try draw("circles-share", selector(share, privacy: .circles))
        try draw("circles-share-ax3", selector(share, privacy: .circles), typeSize: .accessibility3)
        try draw("circles-written-with", selector(
            share, privacy: .public,
            writtenWith: "Loore wrote this with your profile and one of your private entries in view."))
        let opened = NodeAudience(entryId: 50, author: "", isAuthor: false, readers: ["anna", "seowriter"],
                                  readsOnlyThread: true, byLoore: true, other: "anna")
        try draw("circles-banner", AnyView(VStack(alignment: .leading, spacing: 16) {
            SharedEntryBanner(audience: opened, onLeave: {})
            NodeFooterView(username: "loore-introductions", createdAt: Date(timeIntervalSince1970: 1_794_000_000),
                           childCount: 1, byLoore: true) {
                CircleReadersButton(audience: opened, me: "seowriter")
            }
            Spacer()
        }
        .padding(20)
        .loorePageBackground()))
        try draw("circles-shared-with-you", AnyView(NavigationStack { SharedWithYouView() }))
    }

    func testTheLineOnHomeAndItsSwitch() throws {
        let home = AnyView(NavigationStack { HomeView() }.environment(\.scenePhase, .active))
        try draw("circles-home", home)
        try draw("circles-home-ax3", home, typeSize: .accessibility3)
        func banner(tells: Bool) -> SharedEntryBanner {
            SharedEntryBanner(audience: NodeAudience(entryId: 50, author: "", isAuthor: false,
                                                     readers: ["matis", "seowriter"], readsOnlyThread: true,
                                                     byLoore: true, other: "matis", tells: tells),
                              onLeave: {}, onTells: { _ in true })
        }
        let banners = AnyView(ScrollView {
            VStack(spacing: 16) {
                banner(tells: true)
                banner(tells: false)
            }
            .padding(24)
        }
        .loorePageBackground())
        try draw("circles-tells", banners)
        try draw("circles-tells-ax3", banners, typeSize: .accessibility3)
    }
}
