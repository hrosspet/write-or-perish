import Foundation

// Async-task payloads: LLM replies, TTS, transcription (map B §2.2.4–2.2.5, §6).

/// `POST /api/nodes/<id>/llm` answer (202). `nodeId` is the NEW placeholder reply node.
struct LLMRequestResponse: Decodable, Sendable {
    var message: String?
    var taskId: String?
    var status: TaskStatus?
    var nodeId: Int

    enum CodingKeys: String, CodingKey {
        case message, status
        case taskId = "task_id"
        case nodeId = "node_id"
    }
}

/// `GET /api/nodes/<id>/llm-status`. The source of truth while a reply is generated.
struct LLMStatus: Decodable, Sendable {
    var nodeId: Int
    var status: TaskStatus?
    var progress: Int
    /// User-facing failure text (e.g. a provider's rate-limit message).
    var error: String?
    /// Why the server refused the reply, as a code the app acts on (owner
    /// only): `thread_too_long` (#648), the thread is too long for another reply.
    var errorCode: String?
    /// A completed reply: how close the thread it ends is to its limit (#648;
    /// owner only, absent on an interim step and on older servers).
    var threadLength: ThreadLength?
    /// At the limit, the server's words for why (`thread_length_message`).
    var threadLengthMessage: String?
    var taskInfo: JSONValue?
    /// The answer continues on another node (within-turn chain, #158): follow it.
    var continuationNodeId: Int?
    var ttsTaskStatus: TaskStatus?
    /// TTS is spoken while the reply is written (`tts_task_id == "voice-stream"`).
    var ttsStreaming: Bool
    /// Present when status is completed or cancelled.
    var content: String?
    /// The person spoke over the answer: beside `content`.
    var interrupted: InterruptedAnswer?
    var toolCallsMeta: [ToolCallMeta]?
    /// "batch" while a batch read waits at the provider.
    var stage: String?
    var batchSubmittedAt: Date?
    var feedPicksCount: Int?
    /// Of Loore's closing turn after a live conversation: whether it has words to say.
    /// `content` is there as soon as they are, also while its tools still run.
    var aloud: Bool?
    /// Always present; each distinct string is toasted once (8 s) on completion.
    var warnings: [String]
    var node: StatusNode?

    struct StatusNode: Decodable, Sendable {
        var id: Int
        var content: String?
        var nodeType: NodeType?
        var llmModel: String?
        var createdAt: Date?

        enum CodingKeys: String, CodingKey {
            case id, content
            case nodeType = "node_type"
            case llmModel = "llm_model"
            case createdAt = "created_at"
        }
    }

    enum CodingKeys: String, CodingKey {
        case status, progress, error, content, interrupted, stage, warnings, node, aloud
        case nodeId = "node_id"
        case errorCode = "error_code"
        case threadLength = "thread_length"
        case threadLengthMessage = "thread_length_message"
        case taskInfo = "task_info"
        case continuationNodeId = "continuation_node_id"
        case ttsTaskStatus = "tts_task_status"
        case ttsStreaming = "tts_streaming"
        case toolCallsMeta = "tool_calls_meta"
        case batchSubmittedAt = "batch_submitted_at"
        case feedPicksCount = "feed_picks_count"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        nodeId = c.tolerant(.nodeId, default: 0)
        status = c.tolerant(.status)
        progress = c.tolerant(.progress, default: 0)
        error = c.tolerant(.error)
        errorCode = c.tolerant(.errorCode)
        threadLength = ThreadLength(rawString: c.tolerant(.threadLength))
        threadLengthMessage = ThreadLength.message(c.tolerant(.threadLengthMessage))
        taskInfo = c.tolerant(.taskInfo)
        continuationNodeId = c.tolerant(.continuationNodeId)
        ttsTaskStatus = c.tolerant(.ttsTaskStatus)
        ttsStreaming = c.tolerant(.ttsStreaming, default: false)
        content = c.tolerant(.content)
        interrupted = c.tolerant(.interrupted)
        toolCallsMeta = c.tolerant(.toolCallsMeta)
        stage = c.tolerant(.stage)
        batchSubmittedAt = c.tolerant(.batchSubmittedAt)
        feedPicksCount = c.tolerant(.feedPicksCount)
        warnings = c.tolerant(.warnings, default: [])
        node = c.tolerant(.node)
        aloud = c.tolerant(.aloud)
    }
}

extension LLMStatus: PollableStatus {
    var pollStatus: TaskStatus? { status }
}

/// `POST /api/read/from-node/<id>` answer (202): a glean (#435). The gleaning's
/// pending node, or (the admin's auto-generate-off path) only the prompt node.
struct GleanStartResponse: Decodable, Equatable, Sendable {
    var llmNodeId: Int?
    var promptNodeId: Int?
    var taskId: String?

    enum CodingKeys: String, CodingKey {
        case llmNodeId = "llm_node_id"
        case promptNodeId = "prompt_node_id"
        case taskId = "task_id"
    }

    init(llmNodeId: Int?, promptNodeId: Int? = nil, taskId: String? = nil) {
        self.llmNodeId = llmNodeId
        self.promptNodeId = promptNodeId
        self.taskId = taskId
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        llmNodeId = c.flexibleInt(.llmNodeId)
        promptNodeId = c.flexibleInt(.promptNodeId)
        taskId = c.tolerant(.taskId)
    }

    /// The node to open: the gleaning, else the prompt node.
    var openId: Int? { llmNodeId ?? promptNodeId }
}

/// A glean (#435) as the clients send it: `POST /api/read/from-node/<id>` with
/// `{}` (the server's default) or, after a pick in the picker beside the Glean
/// button, `{"model": "<id>", "model_picked": true}`. The flag tells the server the
/// person chose it: for an account that keeps to one provider, a model of the other
/// provider runs only then (second review of PR 960).
enum GleanRequest {
    static func body(model: String?) -> JSONValue {
        guard let model, !model.isEmpty else { return .object([:]) }
        return .object(["model": .string(model), "model_picked": .bool(true)])
    }
}

/// `POST /api/nodes/<id>/tts` answers: 200 with `ttsURL` (play it) or 202 (subscribe to the stream).
struct TTSRequestResponse: Decodable, Sendable {
    var message: String?
    var ttsURL: String?
    var taskId: String?
    var status: TaskStatus?
    var nodeId: Int?

    enum CodingKeys: String, CodingKey {
        case message, status
        case ttsURL = "tts_url"
        case taskId = "task_id"
        case nodeId = "node_id"
    }
}

/// `GET /api/nodes/<id>/tts-status`.
struct TTSStatus: Decodable, Sendable {
    var nodeId: Int?
    var status: TaskStatus?
    var progress: Int
    var taskInfo: JSONValue?
    var node: Node?

    struct Node: Decodable, Sendable {
        var id: Int
        var audioTTSURL: String?

        enum CodingKeys: String, CodingKey {
            case id
            case audioTTSURL = "audio_tts_url"
        }
    }

    enum CodingKeys: String, CodingKey {
        case status, progress, node
        case nodeId = "node_id"
        case taskInfo = "task_info"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        nodeId = c.tolerant(.nodeId)
        status = c.tolerant(.status)
        progress = c.tolerant(.progress, default: 0)
        taskInfo = c.tolerant(.taskInfo)
        node = c.tolerant(.node)
    }
}

extension TTSStatus: PollableStatus {
    var pollStatus: TaskStatus? { status }
}

/// `GET /api/nodes/<id>/audio` (200). A 202 answer means TTS is generating.
struct AudioURLs: Decodable, Sendable {
    var originalURL: String?
    var ttsURL: String?
    var hasAudioChunks: Bool
    /// Present on the 202 "generating" answer.
    var status: String?
    var progress: Int?

    enum CodingKeys: String, CodingKey {
        case status, progress
        case originalURL = "original_url"
        case ttsURL = "tts_url"
        case hasAudioChunks = "has_audio_chunks"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        originalURL = c.tolerant(.originalURL)
        ttsURL = c.tolerant(.ttsURL)
        hasAudioChunks = c.tolerant(.hasAudioChunks, default: false)
        status = c.tolerant(.status)
        progress = c.tolerant(.progress)
    }
}

/// `GET /api/nodes/<id>/audio-chunks`.
struct AudioChunksResponse: Decodable, Sendable {
    struct Chunk: Decodable, Hashable, Sendable {
        var url: String
        /// Seconds (ffprobe; 300.0 fallback on the server).
        var duration: Double
    }

    var chunks: [Chunk]
}

/// `GET /api/nodes/<id>/tts-chapters`.
struct TTSChaptersResponse: Decodable, Sendable {
    struct Chapter: Decodable, Hashable, Sendable {
        var sectionIndex: Int
        var title: String
        var chunkIndex: Int
        /// Cumulative seconds.
        var startTime: Double

        enum CodingKeys: String, CodingKey {
            case title
            case sectionIndex = "section_index"
            case chunkIndex = "chunk_index"
            case startTime = "start_time"
        }
    }

    var chapters: [Chapter]
}

/// `GET /api/nodes/<id>/transcription-status`. `tipId` (owner, once completed)
/// is the last part when a long transcript was split into a chain.
struct TranscriptionStatus: Decodable, Sendable {
    var nodeId: Int?
    var tipId: Int?
    var status: TaskStatus?
    var progress: Int
    var error: String?
    var content: String?
    /// An uploaded entry's automatic reply (#342), once the transcript exists;
    /// the owner's only.
    var llmNodeId: Int?
    /// Why that reply was skipped, in the server's words (the owner's only).
    var warnings: [String]

    enum CodingKeys: String, CodingKey {
        case status, progress, error, content, warnings
        case nodeId = "node_id"
        case tipId = "tip_id"
        case llmNodeId = "llm_node_id"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        nodeId = c.tolerant(.nodeId)
        tipId = c.tolerant(.tipId)
        status = c.tolerant(.status)
        progress = c.tolerant(.progress, default: 0)
        error = c.tolerant(.error)
        content = c.tolerant(.content)
        llmNodeId = c.tolerant(.llmNodeId)
        warnings = c.tolerant(.warnings, default: [])
    }
}

extension TranscriptionStatus: PollableStatus {
    var pollStatus: TaskStatus? { status }
}
