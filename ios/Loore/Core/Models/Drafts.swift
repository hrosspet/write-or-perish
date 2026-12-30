import Foundation

// Drafts, recording sessions, voice and text-mode starts (map B §2.3).

/// The privacy level and AI usage a person chose by hand for a draft (A.245), nil for one
/// they didn't. The server's answer is final: where the entry, the thread or the account
/// became stricter since, it holds the stricter one.
struct ChosenSettings: Equatable, Sendable {
    var privacy: PrivacyLevel?
    var aiUsage: AIUsage?

    /// These, and where nothing was chosen what was chosen before.
    func after(_ before: ChosenSettings?) -> ChosenSettings {
        ChosenSettings(privacy: privacy ?? before?.privacy, aiUsage: aiUsage ?? before?.aiUsage)
    }

    /// Those of these that `other` has none of.
    func whereMissing(in other: ChosenSettings) -> ChosenSettings {
        ChosenSettings(privacy: other.privacy == nil ? privacy : nil, aiUsage: other.aiUsage == nil ? aiUsage : nil)
    }

    /// Those of these that `other` has one of too.
    func whereGiven(in other: ChosenSettings) -> ChosenSettings {
        ChosenSettings(privacy: other.privacy == nil ? nil : privacy, aiUsage: other.aiUsage == nil ? nil : aiUsage)
    }

    /// Of each setting the stricter value of the two; where one has none, the other's.
    func strictest(with other: ChosenSettings?) -> ChosenSettings {
        func strictest<Level>(_ one: Level?, _ other: Level?, _ openness: (Level) -> Int) -> Level? {
            guard let one, let other else { return one ?? other }
            return openness(other) < openness(one) ? other : one
        }
        return ChosenSettings(privacy: strictest(privacy, other?.privacy, \.openness),
                              aiUsage: strictest(aiUsage, other?.aiUsage, \.openness))
    }

    /// Those of these that `other` hasn't, nil for the others.
    func without(_ other: ChosenSettings) -> ChosenSettings {
        ChosenSettings(privacy: privacy == other.privacy ? nil : privacy,
                       aiUsage: aiUsage == other.aiUsage ? nil : aiUsage)
    }

    /// Those of these that are stricter than what a text has, nil for the others.
    func stricter(than has: ChosenSettings) -> ChosenSettings {
        func kept<Level>(_ own: Level?, _ has: Level?, _ openness: (Level) -> Int) -> Level? {
            guard let own, let has else { return own }
            return openness(own) < openness(has) ? own : nil
        }
        return ChosenSettings(privacy: kept(privacy, has.privacy, \.openness),
                              aiUsage: kept(aiUsage, has.aiUsage, \.openness))
    }
}

extension ChosenSettings: Decodable {
    enum CodingKeys: String, CodingKey {
        case privacyLevel = "privacy_level"
        case aiUsage = "ai_usage"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(privacy: c.tolerant(.privacyLevel), aiUsage: c.tolerant(.aiUsage))
    }
}

/// `GET/POST /api/drafts/` (typed-text autosave).
struct Draft: Decodable, Identifiable, Sendable {
    var id: Int
    var content: String
    var nodeId: Int?
    var parentId: Int?
    var createdAt: Date?
    var updatedAt: Date?
    var parentDeleted: Bool
    var warning: String?
    /// The recording whose text this is: Send makes the entry of it, with its audio.
    var sessionId: String?
    /// Nobody has ended that recording: its text is still to come, and the form
    /// offers it (`recordingOnOffer`).
    var isUnfinishedRecording: Bool { recordingOnOffer?.sessionId == sessionId && sessionId != nil }
    /// A recording of this place that waits for the person: this one, else one beside
    /// this text (#1027), else one that another tab or device holds (A.247).
    var recordingOnOffer: InterruptedDraft?
    /// What the server says about the recording: a part that came late, for one.
    var note: String?
    /// Chosen for this text: of an older edit they belong to the offered text.
    var chosen: ChosenSettings
    /// The server's name for the draft as it is now: this text with these settings
    /// (docs/DRAFTS.md). nil: a server from before.
    var version: String?
    /// Both settings of the recording whose text this is, as they are now (A.247). nil: a typed text,
    /// or an older server.
    var recorded: ChosenSettings?
    /// An edit draft last saved before its entry changed (#761): not loaded in
    /// place of the entry's text.
    var olderThanEntry: Bool
    /// When the entry last changed (set with `olderThanEntry` or `olderDraft`).
    var entryUpdatedAt: Date?
    /// Another draft of the place, which lies under this one: an edit from before
    /// (#766), what was typed before the recording that this is (#1027), a text of
    /// another form (#1014).
    var olderDraft: OlderEdit?

    /// A draft that is offered beside the form's text.
    struct OlderEdit: Decodable, Equatable, Sendable {
        var id: Int
        var content: String
        var updatedAt: Date?
        var chosen: ChosenSettings
        var recorded: ChosenSettings?
        /// The finished recording whose text this is, and what the server says about it.
        var sessionId: String?
        var note: String?
        var version: String?
        /// An edit written before the entry last changed.
        var olderThanEntry: Bool

        enum CodingKeys: String, CodingKey {
            case id, content, version, note, recorded
            case updatedAt = "updated_at"
            case sessionId = "session_id"
            case privacyLevel = "privacy_level"
            case aiUsage = "ai_usage"
            case olderThanEntry = "older_than_entry"
        }

        init(_ draft: Draft) {
            id = draft.id
            content = draft.content
            updatedAt = draft.updatedAt
            chosen = draft.chosen
            recorded = draft.recorded
            sessionId = draft.sessionId
            note = draft.note
            version = draft.version
            olderThanEntry = draft.olderThanEntry
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(Int.self, forKey: .id)
            content = c.tolerant(.content, default: "")
            updatedAt = c.tolerant(.updatedAt)
            chosen = ChosenSettings(privacy: c.tolerant(.privacyLevel), aiUsage: c.tolerant(.aiUsage))
            recorded = c.tolerant(.recorded)
            sessionId = c.tolerant(.sessionId)
            note = c.tolerant(.note)
            version = c.tolerant(.version)
            // A server from before offers no other edits.
            olderThanEntry = c.tolerant(.olderThanEntry, default: version == nil)
        }
    }

    enum CodingKeys: String, CodingKey {
        case id, content, warning, note, interrupted, version, recorded
        case nodeId = "node_id"
        case parentId = "parent_id"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case parentDeleted = "parent_deleted"
        case sessionId = "session_id"
        case hasStoredChunks = "has_stored_chunks"
        case privacyLevel = "privacy_level"
        case aiUsage = "ai_usage"
        case olderThanEntry = "older_than_entry"
        case entryUpdatedAt = "entry_updated_at"
        case olderDraft = "older_draft"
        case liveElsewhere = "live_elsewhere"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        content = c.tolerant(.content, default: "")
        nodeId = c.tolerant(.nodeId)
        parentId = c.tolerant(.parentId)
        createdAt = c.tolerant(.createdAt)
        updatedAt = c.tolerant(.updatedAt)
        parentDeleted = c.tolerant(.parentDeleted, default: false)
        warning = c.tolerant(.warning)
        sessionId = c.tolerant(.sessionId)
        recordingOnOffer = sessionId != nil && c.tolerant(.hasStoredChunks, default: false)
            ? try InterruptedDraft(from: decoder)
            : c.tolerant(.interrupted) ?? InterruptedDraft(heldElsewhere: c.tolerant(.liveElsewhere))
        note = c.tolerant(.note)
        chosen = ChosenSettings(privacy: c.tolerant(.privacyLevel), aiUsage: c.tolerant(.aiUsage))
        version = c.tolerant(.version)
        recorded = c.tolerant(.recorded)
        olderThanEntry = c.tolerant(.olderThanEntry, default: false)
        entryUpdatedAt = c.tolerant(.entryUpdatedAt)
        olderDraft = c.tolerant(.olderDraft)
    }

    /// What was typed before a recording, as the draft of its place.
    init(typed: OlderEdit) {
        id = typed.id
        content = typed.content
        updatedAt = typed.updatedAt
        parentDeleted = false
        sessionId = typed.sessionId
        note = typed.note
        chosen = typed.chosen
        version = typed.version
        recorded = typed.recorded
        olderThanEntry = false
    }
}

/// A recording that waits for the person: an element of `GET /api/drafts/interrupted`
/// (newest first), and the one of a writing form's place (`Draft.recordingOnOffer`).
/// The claim names the number a continuation starts at, not `chunkCount`.
struct InterruptedDraft: Decodable, Identifiable, Sendable {
    var id: Int
    var sessionId: String
    var parentId: Int?
    var label: String?
    var content: String
    var chunkCount: Int
    /// How long the recording is; its clock goes on from there (A.249). An
    /// older server doesn't say: 15 s a chunk.
    var recordedSeconds: Double
    var hasStoredChunks: Bool
    /// "audio/webm" | "audio/mp4" | nil
    var streamingMimeType: String?
    var createdAt: Date?
    var updatedAt: Date?
    var parentDeleted: Bool
    var warning: String?
    /// Pieces of a recording that had no place in it any more (they came after
    /// its end, for one), and why, for the person (A.247).
    var note: String?
    /// Another device still holds it, paused or without a connection. Taken up
    /// here, it stops there.
    var liveElsewhere: Bool
    /// What it was spoken under, or what was chosen for it since. An older server names only what is
    /// stricter than what a form starts with (A.245).
    var chosen: ChosenSettings

    enum CodingKeys: String, CodingKey {
        case id, label, content, warning, note, recorded
        case sessionId = "session_id"
        case parentId = "parent_id"
        case chunkCount = "chunk_count"
        case recordedSeconds = "recorded_seconds"
        case hasStoredChunks = "has_stored_chunks"
        case streamingMimeType = "streaming_mime_type"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case parentDeleted = "parent_deleted"
        case liveElsewhere = "live_elsewhere"
        case privacyLevel = "privacy_level"
        case aiUsage = "ai_usage"
    }

    /// Whether this phone can go on recording it: a browser's WebM can't be
    /// joined with what the phone records.
    var canContinueHere: Bool { streamingMimeType == nil || streamingMimeType == "audio/mp4" }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        sessionId = try c.decode(String.self, forKey: .sessionId)
        parentId = c.tolerant(.parentId)
        label = c.tolerant(.label)
        content = c.tolerant(.content, default: "")
        chunkCount = c.tolerant(.chunkCount, default: 0)
        recordedSeconds = c.tolerant(.recordedSeconds, default: Double(chunkCount) * 15)
        hasStoredChunks = c.tolerant(.hasStoredChunks, default: false)
        streamingMimeType = c.tolerant(.streamingMimeType)
        createdAt = c.tolerant(.createdAt)
        updatedAt = c.tolerant(.updatedAt)
        parentDeleted = c.tolerant(.parentDeleted, default: false)
        warning = c.tolerant(.warning)
        note = c.tolerant(.note)
        liveElsewhere = c.tolerant(.liveElsewhere, default: false)
        chosen = c.tolerant(.recorded) ?? ChosenSettings(privacy: c.tolerant(.privacyLevel), aiUsage: c.tolerant(.aiUsage))
    }

    /// `live_elsewhere` in the answer about a writing form's place, also beside "No draft
    /// found" (404): the recording itself, where the list above only marks it.
    init?(heldElsewhere recording: JSONValue?) {
        guard let recording, let data = try? JSONEncoder().encode(recording),
              let held = try? APIClient.makeDecoder().decode(Self.self, from: data) else { return nil }
        self = held
        liveElsewhere = true
    }
}

/// `POST /api/drafts/streaming/init` (201).
struct StreamingInitResponse: Decodable, Sendable {
    var sessionId: String
    var draftId: Int?
    /// "/api/sse/drafts/<session_id>/transcription-stream"
    var sseURL: String?

    enum CodingKeys: String, CodingKey {
        case sessionId = "session_id"
        case draftId = "draft_id"
        case sseURL = "sse_url"
    }
}

/// `POST /api/drafts/streaming/<sid>/claim` (200): this phone continues an
/// interrupted recording and is its writer from now on (#388).
struct StreamingClaimResponse: Decodable, Sendable {
    /// The first number of what is recorded from now on (A.247: 10,000 apart for each device
    /// that goes on, so that no two share one; before that one past the highest it has).
    var nextChunkIndex: Int?

    enum CodingKeys: String, CodingKey {
        case nextChunkIndex = "next_chunk_index"
    }
}

/// `POST /api/drafts/streaming/<sid>/audio-chunk`: 202 stored, or 200 "Chunk already uploaded".
struct ChunkUploadResponse: Decodable, Sendable {
    var chunkIndex: Int?
    var status: String?
    var message: String?
    var taskId: String?
    var batchQueued: Bool

    enum CodingKeys: String, CodingKey {
        case status, message
        case chunkIndex = "chunk_index"
        case taskId = "task_id"
        case batchQueued = "batch_queued"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        chunkIndex = c.flexibleInt(.chunkIndex)
        status = c.tolerant(.status)
        message = c.tolerant(.message)
        taskId = c.tolerant(.taskId)
        batchQueued = c.tolerant(.batchQueued, default: false)
    }
}

/// `GET /api/drafts/streaming/<sid>/status`.
struct StreamingSessionStatus: Decodable, Sendable {
    struct Chunk: Decodable, Hashable, Sendable {
        var chunkIndex: Int
        /// "stored" | "processing" | "pending" | "completed" | "failed"
        var status: String
        var text: String?
        var error: String?

        enum CodingKeys: String, CodingKey {
            case status, text, error
            case chunkIndex = "chunk_index"
        }
    }

    var sessionId: String?
    var draftId: Int?
    var streamingStatus: StreamingStatus?
    var streamingMimeType: String?
    var totalChunks: Int?
    var completedChunks: Int
    var failedChunks: Int
    var chunks: [Chunk]
    var content: String
    /// The Voice chain created the reply.
    var llmNodeId: Int?
    /// The user's message node, which the reply hangs under (#514).
    var userNodeId: Int?
    /// The reply is Loore's closing turn after a live conversation (docs/LIVE-CALL.md);
    /// `aloud`: its words may be said.
    var closing: Bool
    var aloud: Bool
    /// The reply was skipped (spend cap, bad placeholder, …).
    var warning: String?
    /// The skipped reply's reason as a code the app acts on: `thread_too_long`
    /// (#648), which Voice mode says aloud.
    var warningCode: String?
    /// A device is recording it right now.
    var live: Bool
    /// Both of its settings as they are now (A.247). nil: an older server.
    var recorded: ChosenSettings?

    enum CodingKeys: String, CodingKey {
        case chunks, content, warning, live, recorded, closing, aloud
        case warningCode = "warning_code"
        case sessionId = "session_id"
        case draftId = "draft_id"
        case streamingStatus = "streaming_status"
        case streamingMimeType = "streaming_mime_type"
        case totalChunks = "total_chunks"
        case completedChunks = "completed_chunks"
        case failedChunks = "failed_chunks"
        case llmNodeId = "llm_node_id"
        case userNodeId = "user_node_id"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessionId = c.tolerant(.sessionId)
        draftId = c.tolerant(.draftId)
        streamingStatus = c.tolerant(.streamingStatus)
        streamingMimeType = c.tolerant(.streamingMimeType)
        totalChunks = c.tolerant(.totalChunks)
        completedChunks = c.tolerant(.completedChunks, default: 0)
        failedChunks = c.tolerant(.failedChunks, default: 0)
        chunks = c.tolerant(.chunks, default: [])
        content = c.tolerant(.content, default: "")
        llmNodeId = c.tolerant(.llmNodeId)
        userNodeId = c.tolerant(.userNodeId)
        closing = c.tolerant(.closing, default: false)
        aloud = c.tolerant(.aloud, default: false)
        warning = c.tolerant(.warning)
        warningCode = c.tolerant(.warningCode)
        live = c.tolerant(.live, default: false)
        recorded = c.tolerant(.recorded)
    }

    /// Next chunk index to use when resuming (map B R3).
    var nextChunkIndex: Int { (chunks.map(\.chunkIndex).max() ?? -1) + 1 }
}

/// `POST /api/drafts/streaming/<sid>/finalize` (202).
struct FinalizeResponse: Decodable, Sendable {
    var message: String?
    var taskId: String?
    var draftId: Int?
    var totalChunks: Int?

    enum CodingKeys: String, CodingKey {
        case message
        case taskId = "task_id"
        case draftId = "draft_id"
        case totalChunks = "total_chunks"
    }
}

/// `POST /api/drafts/streaming/<sid>/save-as-node` (201). `spendCapped` is a 201,
/// not a 402: show the cap banner yourself.
struct SaveAsNodeResponse: Decodable, Sendable {
    var id: Int
    var userNodeId: Int?
    var tipId: Int?
    var content: String?
    var parentId: Int?
    var privacyLevel: PrivacyLevel?
    var aiUsage: AIUsage?
    var createdAt: Date?
    var conversationId: Int?
    var llmNodeId: Int?
    var taskId: String?
    var spendCapped: Bool
    /// The cap is one only the first payment lifts (#438: the trial's, the
    /// free month's), not the month's.
    var spendCapLiftsWithPayment: Bool
    /// The day the cap resets (`spend_cap_lifts_on`), when capped.
    var spendCapLiftsOn: Date?
    /// First letters: the free period's cap and the server's sentence for it.
    var spendCapLiftsWithFounder: Bool
    var spendCapMessage: String?
    var llmError: String?
    /// Payments on, no AI replies (#438): the entry is saved, the reply skipped.
    var subscriptionRequired: Bool
    var subscriptionMessage: String?
    /// Why the reply was skipped, as a code: `thread_too_long` (#648),
    /// `auto_generate_off`, `ai_usage_none`, `model_read_only`.
    var llmErrorCode: String?
    /// Who reads the entry is chosen already (Send pressed again): there is no second step.
    var audienceSet: Bool

    enum CodingKeys: String, CodingKey {
        case id, content
        case llmErrorCode = "llm_error_code"
        case audienceSet = "audience_set"
        case userNodeId = "user_node_id"
        case tipId = "tip_id"
        case parentId = "parent_id"
        case privacyLevel = "privacy_level"
        case aiUsage = "ai_usage"
        case createdAt = "created_at"
        case conversationId = "conversation_id"
        case llmNodeId = "llm_node_id"
        case taskId = "task_id"
        case spendCapped = "spend_capped"
        case spendCapLiftsWithPayment = "spend_cap_lifts_with_payment"
        case spendCapLiftsOn = "spend_cap_lifts_on"
        case spendCapLiftsWithFounder = "spend_cap_lifts_with_founder"
        case spendCapMessage = "spend_cap_message"
        case llmError = "llm_error"
        case subscriptionRequired = "subscription_required"
        case subscriptionMessage = "subscription_message"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        userNodeId = c.tolerant(.userNodeId)
        tipId = c.tolerant(.tipId)
        content = c.tolerant(.content)
        parentId = c.tolerant(.parentId)
        privacyLevel = c.tolerant(.privacyLevel)
        aiUsage = c.tolerant(.aiUsage)
        createdAt = c.tolerant(.createdAt)
        conversationId = c.tolerant(.conversationId)
        llmNodeId = c.tolerant(.llmNodeId)
        taskId = c.tolerant(.taskId)
        spendCapped = c.tolerant(.spendCapped, default: false)
        spendCapLiftsWithPayment = c.tolerant(.spendCapLiftsWithPayment, default: false)
        spendCapLiftsOn = c.tolerant(.spendCapLiftsOn)
        spendCapLiftsWithFounder = c.tolerant(.spendCapLiftsWithFounder, default: false)
        spendCapMessage = c.tolerant(.spendCapMessage)
        llmError = c.tolerant(.llmError)
        subscriptionRequired = c.tolerant(.subscriptionRequired, default: false)
        subscriptionMessage = c.tolerant(.subscriptionMessage)
        llmErrorCode = c.tolerant(.llmErrorCode)
        audienceSet = c.tolerant(.audienceSet, default: false)
    }
}

/// `POST /api/textmode/start` and `/api/textmode/from-node/<id>` (202).
struct TextmodeStartResponse: Decodable, Sendable {
    /// System node carrying the textmode prompt (thread root). Absent on from-node.
    var conversationId: Int?
    /// from-node only: textmode prompt inserted under the node, or nil inside an agentic thread.
    var promptNodeId: Int?
    var userNodeId: Int
    /// start only: the entry's last part when it was split into a chain (the reply sits under it).
    var tipId: Int?
    var llmNodeId: Int?
    var taskId: String?
    var spendCapped: Bool
    /// The cap is one only the first payment lifts (#438: the trial's, the
    /// free month's), not the month's.
    var spendCapLiftsWithPayment: Bool
    /// The day the cap resets (`spend_cap_lifts_on`), when capped.
    var spendCapLiftsOn: Date?
    /// First letters: the free period's cap and the server's sentence for it.
    var spendCapLiftsWithFounder: Bool
    var spendCapMessage: String?
    var llmError: String?
    /// Payments on, no AI replies (#438): the entry is saved, the reply skipped.
    var subscriptionRequired: Bool
    var subscriptionMessage: String?
    /// Why the reply was skipped, as a code: `thread_too_long` (#648),
    /// `auto_generate_off`.
    var llmErrorCode: String?
    /// As in `SaveAsNodeResponse`.
    var audienceSet: Bool

    enum CodingKeys: String, CodingKey {
        case conversationId = "conversation_id"
        case llmErrorCode = "llm_error_code"
        case audienceSet = "audience_set"
        case promptNodeId = "prompt_node_id"
        case userNodeId = "user_node_id"
        case tipId = "tip_id"
        case llmNodeId = "llm_node_id"
        case taskId = "task_id"
        case spendCapped = "spend_capped"
        case spendCapLiftsWithPayment = "spend_cap_lifts_with_payment"
        case spendCapLiftsOn = "spend_cap_lifts_on"
        case spendCapLiftsWithFounder = "spend_cap_lifts_with_founder"
        case spendCapMessage = "spend_cap_message"
        case llmError = "llm_error"
        case subscriptionRequired = "subscription_required"
        case subscriptionMessage = "subscription_message"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        conversationId = c.tolerant(.conversationId)
        promptNodeId = c.tolerant(.promptNodeId)
        userNodeId = try c.decode(Int.self, forKey: .userNodeId)
        tipId = c.tolerant(.tipId)
        llmNodeId = c.tolerant(.llmNodeId)
        taskId = c.tolerant(.taskId)
        spendCapped = c.tolerant(.spendCapped, default: false)
        spendCapLiftsWithPayment = c.tolerant(.spendCapLiftsWithPayment, default: false)
        spendCapLiftsOn = c.tolerant(.spendCapLiftsOn)
        spendCapLiftsWithFounder = c.tolerant(.spendCapLiftsWithFounder, default: false)
        spendCapMessage = c.tolerant(.spendCapMessage)
        llmError = c.tolerant(.llmError)
        subscriptionRequired = c.tolerant(.subscriptionRequired, default: false)
        subscriptionMessage = c.tolerant(.subscriptionMessage)
        llmErrorCode = c.tolerant(.llmErrorCode)
        audienceSet = c.tolerant(.audienceSet, default: false)
    }
}

/// `POST /api/voice/` (fallback turn start, 202).
struct VoiceSessionResponse: Decodable, Sendable {
    var parentId: Int?
    var userNodeId: Int?
    var llmNodeId: Int
    var taskId: String?

    enum CodingKeys: String, CodingKey {
        case parentId = "parent_id"
        case userNodeId = "user_node_id"
        case llmNodeId = "llm_node_id"
        case taskId = "task_id"
    }
}

/// `POST /api/voice/from-node/<id>`: always `mode == "processing"`.
struct VoiceFromNodeResponse: Decodable, Sendable {
    var mode: String?
    var llmNodeId: Int
    var parentId: Int?
    /// A new reply is being generated (else: play the existing one).
    var fresh: Bool

    enum CodingKeys: String, CodingKey {
        case mode, fresh
        case llmNodeId = "llm_node_id"
        case parentId = "parent_id"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mode = c.tolerant(.mode)
        llmNodeId = try c.decode(Int.self, forKey: .llmNodeId)
        parentId = c.tolerant(.parentId)
        fresh = c.tolerant(.fresh, default: false)
    }
}

/// An answer that saved the entry and may have skipped its reply because the
/// account has no AI replies (#438): the message to show, or nil.
protocol SubscriptionSkippable {
    var subscriptionRequired: Bool { get }
    var subscriptionMessage: String? { get }
}

extension SubscriptionSkippable {
    var subscriptionNotice: String? {
        subscriptionRequired ? (subscriptionMessage ?? APIError.defaultSubscriptionMessage) : nil
    }
}

extension SaveAsNodeResponse: SubscriptionSkippable {}
extension TextmodeStartResponse: SubscriptionSkippable {}
