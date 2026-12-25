import Foundation

// Circles: entries shared with people their author chose (`/api/circles`,
// `audience` on `GET /api/nodes/<id>`). People are named by their Loore
// username only; a circle's name and id reach nobody but its owner.

/// One of the user's own circles: a named list of people.
struct PeopleCircle: Decodable, Identifiable, Hashable, Sendable {
    var id: Int
    var name: String
    var members: [CircleMember]
    /// Entries now shared with the circle (the add dialog states it).
    var sharedCount: Int

    enum CodingKeys: String, CodingKey {
        case id, name, members
        case sharedCount = "shared_count"
    }

    init(id: Int, name: String, members: [CircleMember] = [], sharedCount: Int = 0) {
        self.id = id
        self.name = name
        self.members = members
        self.sharedCount = sharedCount
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        name = c.tolerant(.name, default: "")
        members = c.tolerant(.members, default: [])
        sharedCount = c.tolerant(.sharedCount, default: 0)
    }
}

struct CircleMember: Decodable, Hashable, Sendable {
    var username: String
    /// Added for new entries only (the default): reads what is shared with the circle from then on.
    var onlyNew: Bool

    enum CodingKeys: String, CodingKey {
        case username
        case onlyNew = "only_new"
    }

    init(username: String, onlyNew: Bool = false) {
        self.username = username
        self.onlyNew = onlyNew
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        username = c.tolerant(.username, default: "")
        onlyNew = c.tolerant(.onlyNew, default: false)
    }
}

/// `GET /api/circles`.
struct CirclesResponse: Decodable, Sendable {
    var circles: [PeopleCircle]

    enum CodingKeys: String, CodingKey { case circles }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        circles = c.tolerant(.circles, default: [])
    }
}

/// `{circle}`: the answer to creating or renaming a circle, adding or removing a person.
struct CircleEnvelope: Decodable, Sendable {
    var circle: PeopleCircle
}

/// `POST /api/circles/<id>/members/preview`: the name exists, and how many
/// entries are already shared with the circle.
struct CircleMemberPreview: Decodable, Hashable, Sendable {
    var username: String
    var circle: String
    var alreadyMember: Bool
    var sharedCount: Int

    enum CodingKeys: String, CodingKey {
        case username, circle
        case alreadyMember = "already_member"
        case sharedCount = "shared_count"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        username = c.tolerant(.username, default: "")
        circle = c.tolerant(.circle, default: "")
        alreadyMember = c.tolerant(.alreadyMember, default: false)
        sharedCount = c.tolerant(.sharedCount, default: 0)
    }
}

/// `POST /api/circles/audience-preview`: who would read an entry shared with
/// these circles and names.
struct AudiencePreview: Decodable, Sendable {
    var readers: [String]

    enum CodingKeys: String, CodingKey { case readers }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        readers = c.tolerant(.readers, default: [])
    }
}

/// `audience` on a shared node, for its author and its readers: the people
/// who read the entry and its replies.
struct NodeAudience: Decodable, Hashable, Sendable {
    /// The shared entry the thread's audience belongs to.
    var entryId: Int
    /// "" in a thread Loore opened for two people: it belongs to neither.
    var author: String
    var isAuthor: Bool
    var readers: [String]
    /// The node is the shared entry itself (not a reply in its thread).
    var isEntry: Bool
    /// The entry's own AI usage: with `none` nobody can generate an AI reply in its thread.
    var entryAIUsage: AIUsage
    /// What the entry is shared with: for its author, on the entry itself.
    var circleIds: [Int]?
    var usernames: [String]?
    /// The viewer's own artifacts an AI reply generated here would read, by
    /// their plain names ("profile", "memory", "to-do list"). Empty when the
    /// thread has no prompt that reads artifacts of the viewer's.
    var aiReads: [String]
    /// Identifies exactly the shared prompts (and their text) that fill in
    /// the viewer's data. "" when no prompt someone else shared does. The
    /// server takes a shared AI reply only with the current key as
    /// `ai_reads_ack`, so the agreement is to the list the user was shown.
    var aiReadsKey: String
    /// The prompt the key covers is an older version of Loore's own default:
    /// the dialog says so (Peter, 2026-11-12). False on an older server.
    var aiReadsOlderDefault: Bool
    /// "Loore reads only this thread": every AI reply in the thread is
    /// written from the thread alone, whoever asks for it.
    var readsOnlyThread: Bool
    /// Loore opened the thread for the viewer and one other person, `other`
    /// (nil once that account is deleted).
    var byLoore: Bool
    var other: String?
    /// In such a thread: whether Home has a line for the viewer when the
    /// other person writes there. nil everywhere else.
    var tells: Bool?

    enum CodingKeys: String, CodingKey {
        case author, readers, usernames, other, tells
        case readsOnlyThread = "reads_only_thread"
        case byLoore = "by_loore"
        case aiReads = "ai_reads"
        case aiReadsKey = "ai_reads_key"
        case aiReadsOlderDefault = "ai_reads_older_default"
        case entryId = "entry_id"
        case isAuthor = "is_author"
        case isEntry = "is_entry"
        case entryAIUsage = "entry_ai_usage"
        case circleIds = "circle_ids"
    }

    init(entryId: Int, author: String, isAuthor: Bool, readers: [String], isEntry: Bool = true,
         entryAIUsage: AIUsage = .chat, circleIds: [Int]? = nil, usernames: [String]? = nil,
         aiReads: [String] = [], aiReadsKey: String = "", aiReadsOlderDefault: Bool = false,
         readsOnlyThread: Bool = false, byLoore: Bool = false, other: String? = nil, tells: Bool? = nil) {
        self.readsOnlyThread = readsOnlyThread
        self.byLoore = byLoore
        self.other = other
        self.tells = tells
        self.entryId = entryId
        self.author = author
        self.isAuthor = isAuthor
        self.readers = readers
        self.isEntry = isEntry
        self.entryAIUsage = entryAIUsage
        self.circleIds = circleIds
        self.usernames = usernames
        self.aiReads = aiReads
        self.aiReadsKey = aiReadsKey
        self.aiReadsOlderDefault = aiReadsOlderDefault
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entryId = try c.decode(Int.self, forKey: .entryId)
        author = c.tolerant(.author, default: "")
        isAuthor = c.tolerant(.isAuthor, default: false)
        readers = c.tolerant(.readers, default: [])
        isEntry = c.tolerant(.isEntry, default: false)
        entryAIUsage = c.tolerant(.entryAIUsage, default: .off)
        circleIds = c.tolerant(.circleIds)
        usernames = c.tolerant(.usernames)
        aiReads = c.tolerant(.aiReads, default: [])
        aiReadsKey = c.tolerant(.aiReadsKey, default: "")
        aiReadsOlderDefault = c.tolerant(.aiReadsOlderDefault, default: false)
        readsOnlyThread = c.tolerant(.readsOnlyThread, default: false)
        byLoore = c.tolerant(.byLoore, default: false)
        other = c.tolerant(.other)
        tells = c.tolerant(.tells)
    }
}

/// `GET /api/circles/line-on-home`: the newest entry the other person wrote in
/// a thread of two since the user last opened it, or null. No count.
struct LineOnHomeAnswer: Decodable, Sendable {
    struct Line: Decodable, Equatable, Sendable {
        var entryId: Int
        var nodeId: Int
        var username: String

        enum CodingKeys: String, CodingKey {
            case username
            case entryId = "entry_id"
            case nodeId = "node_id"
        }
    }

    var line: Line?

    enum CodingKeys: String, CodingKey { case line }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        line = c.tolerant(.line)
    }
}

/// `PUT /api/circles/threads/<entry_id>/tells`.
struct ThreadTellsAnswer: Decodable, Sendable {
    var tells: Bool
}

/// `thread_ai_reads` of a node (Circles): the viewer's own Only-me node in a
/// shared thread. An AI reply under it is an Only-me reply in that thread;
/// what it reads of the viewer's data, and the key the request must carry.
struct ThreadAIReads: Decodable, Equatable, Hashable, Sendable {
    var entryId: Int
    var aiReads: [String]
    var aiReadsKey: String
    /// As `NodeAudience.aiReadsOlderDefault`.
    var aiReadsOlderDefault: Bool

    enum CodingKeys: String, CodingKey {
        case entryId = "entry_id"
        case aiReads = "ai_reads"
        case aiReadsKey = "ai_reads_key"
        case aiReadsOlderDefault = "ai_reads_older_default"
    }

    init(entryId: Int, aiReads: [String] = [], aiReadsKey: String = "", aiReadsOlderDefault: Bool = false) {
        self.entryId = entryId
        self.aiReads = aiReads
        self.aiReadsKey = aiReadsKey
        self.aiReadsOlderDefault = aiReadsOlderDefault
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entryId = try c.decode(Int.self, forKey: .entryId)
        aiReads = c.tolerant(.aiReads, default: [])
        aiReadsKey = c.tolerant(.aiReadsKey, default: "")
        aiReadsOlderDefault = c.tolerant(.aiReadsOlderDefault, default: false)
    }
}

/// `GET /api/nodes/<id>/audience`: for the edit form.
struct NodeAudienceAnswer: Decodable, Sendable {
    var audience: NodeAudience?
    /// The node sits under a shared node: these people would read it as "circles".
    var threadAudience: NodeAudience?
    /// For the node's author: the discussion above the node, from the start
    /// of the thread. `count` is the number of the author's entries on that
    /// path; `shared` says the path is shared with the node's audience now.
    /// nil when the node has nothing above it.
    var threadPath: ThreadPath?
    /// For the node's owner: the node has an original recording. Its readers
    /// can play it, also after the text is edited, and the share step says so
    /// (Peter, 2026-11-23: "keep & say so").
    var hasRecording: Bool
    /// For the owner of an AI reply: what Loore wrote it with that the people
    /// it is shared with cannot read, in one sentence. nil for any other node.
    var writtenWith: String?

    struct ThreadPath: Decodable, Hashable, Sendable {
        var count: Int
        var shared: Bool

        enum CodingKeys: String, CodingKey { case count, shared }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            count = c.tolerant(.count, default: 0)
            shared = c.tolerant(.shared, default: false)
        }
    }

    enum CodingKeys: String, CodingKey {
        case audience
        case threadAudience = "thread_audience"
        case threadPath = "thread_path"
        case hasRecording = "has_recording"
        case writtenWith = "written_with"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        audience = c.tolerant(.audience)
        threadAudience = c.tolerant(.threadAudience)
        threadPath = c.tolerant(.threadPath)
        hasRecording = c.tolerant(.hasRecording, default: false)
        writtenWith = c.tolerant(.writtenWith)
    }
}

/// `GET /api/circles/shared-with-me`: entries shared with the user, newest
/// first, grouped by person. Nothing in it counts or tracks reading.
struct SharedWithMe: Decodable, Sendable {
    struct Person: Decodable, Identifiable, Hashable, Sendable {
        /// "" for a thread Loore opened with somebody whose account is gone.
        var username: String
        var entries: [Entry]
        var id: String { username }
        /// The name over the entries.
        var heading: String { username.isEmpty ? "Loore" : CirclesWording.at(username) }
        /// "Stop showing …": a thread Loore opened for the two is left in the
        /// thread, so there has to be an entry of the person's own.
        var canStopShowing: Bool { entries.contains { !$0.byLoore } }

        enum CodingKeys: String, CodingKey { case username, entries }

        init(username: String, entries: [Entry]) {
            self.username = username
            self.entries = entries
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            username = c.tolerant(.username, default: "")
            entries = c.tolerant(.entries, default: [])
        }
    }

    struct Entry: Decodable, Identifiable, Hashable, Sendable {
        var id: Int
        var title: String
        var preview: String
        var createdAt: Date?
        var lastReplyBy: String?
        var lastReplyByMe: Bool
        /// Loore opened the thread for the viewer and the person it stands under.
        var byLoore: Bool

        enum CodingKeys: String, CodingKey {
            case id, title, preview
            case createdAt = "created_at"
            case lastReplyBy = "last_reply_by"
            case lastReplyByMe = "last_reply_by_me"
            case byLoore = "by_loore"
        }

        init(id: Int, title: String, preview: String = "", createdAt: Date? = nil, lastReplyBy: String? = nil,
             lastReplyByMe: Bool = false, byLoore: Bool = false) {
            self.id = id
            self.title = title
            self.preview = preview
            self.createdAt = createdAt
            self.lastReplyBy = lastReplyBy
            self.lastReplyByMe = lastReplyByMe
            self.byLoore = byLoore
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(Int.self, forKey: .id)
            title = c.tolerant(.title, default: "")
            preview = c.tolerant(.preview, default: "")
            createdAt = c.tolerant(.createdAt)
            lastReplyBy = c.tolerant(.lastReplyBy)
            lastReplyByMe = c.tolerant(.lastReplyByMe, default: false)
            byLoore = c.tolerant(.byLoore, default: false)
        }
    }

    var people: [Person]
    /// The people whose entries the user chose not to see.
    var hidden: [String]
    /// Those of `hidden` whose circles or entries still hold the user: their
    /// entries cannot be opened to leave from, so the list offers leaving.
    var hiddenLeavable: [String]
    /// `?before=` for the next, older page; nil on the last one.
    var nextBefore: Int?

    enum CodingKeys: String, CodingKey {
        case people, hidden
        case hiddenLeavable = "hidden_leavable"
        case nextBefore = "next_before"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        people = c.tolerant(.people, default: [])
        hidden = c.tolerant(.hidden, default: [])
        hiddenLeavable = c.tolerant(.hiddenLeavable, default: [])
        nextBefore = c.tolerant(.nextBefore)
    }

    /// Older entries join their person's group, or open a new one (web `load(before)`).
    static func merge(_ current: [Person], older: [Person]) -> [Person] {
        var merged = current
        for person in older {
            if let index = merged.firstIndex(where: { $0.username == person.username }) {
                merged[index].entries.append(contentsOf: person.entries)
            } else {
                merged.append(person)
            }
        }
        return merged
    }
}

/// `POST /api/circles/leave/preview` and `/leave` (Peter, 2026-11-23): whose
/// audience the user leaves, and how many of that person's entries close to
/// them with it (the entry left included). How many circles that is stays the
/// author's: only she sees her circles.
struct CircleLeavePlan: Decodable, Equatable, Sendable {
    /// "" in a thread Loore opened for two people.
    var author: String
    var closes: Int
    /// Loore opened the thread for the viewer and `other` (nil once that
    /// account is deleted). `last`: nobody else reads it any more, so it is
    /// deleted when the viewer leaves.
    var byLoore: Bool
    var other: String?
    var last: Bool

    enum CodingKeys: String, CodingKey {
        case author, closes, other, last
        case byLoore = "by_loore"
    }

    init(author: String, closes: Int, byLoore: Bool = false, other: String? = nil, last: Bool = false) {
        self.author = author
        self.closes = closes
        self.byLoore = byLoore
        self.other = other
        self.last = last
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        author = c.tolerant(.author, default: "")
        closes = c.tolerant(.closes, default: 0)
        byLoore = c.tolerant(.byLoore, default: false)
        other = c.tolerant(.other)
        last = c.tolerant(.last, default: false)
    }
}

/// `PUT /api/nodes/<id>/audience`.
struct NodeAudienceSetAnswer: Decodable, Sendable {
    var id: Int
    var audience: NodeAudience?
    /// The answer to `if_unset`: the readers were chosen before, and nothing was changed.
    var alreadySet: Bool

    enum CodingKeys: String, CodingKey { case id, audience, alreadySet = "already_set" }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        audience = c.tolerant(.audience)
        alreadySet = c.tolerant(.alreadySet, default: false)
    }
}
