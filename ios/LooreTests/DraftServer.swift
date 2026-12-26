import Foundation
@testable import Loore

/// The drafts' side of the server, answered as `routes/drafts.py` and `utils/draft_forms.py` do
/// (docs/DRAFTS.md): the drafts of each place with both settings, null where nothing was chosen by
/// hand, which form wrote them and how they are named; and the entry replied to (7) and the entry
/// edited (9), as they are now.
final class DraftServer: @unchecked Sendable {
    struct Row: Equatable {
        var content: String
        var privacy: String?
        var aiUsage: String?
    }

    private struct Stored {
        var id: Int
        var place: String
        var row: Row
        /// The form that wrote it last, and at which change of its text. nil: none that says so.
        var form: String?
        var revision: Int?
        var session: String?
        /// The entry's text an edit was written on.
        var base: String?
        var more: [String: Any] = [:]
        var isToCome: Bool { more["has_stored_chunks"] as? Bool == true }

        var version: String { "\(id)-\([row.content, row.privacy ?? "", row.aiUsage ?? ""].joined(separator: "|"))" }
    }

    private let lock = NSRecursiveLock()
    /// The one written last comes first.
    private var stored: [Stored] = []
    private var lastId = 4
    private var lastEntry = 19
    /// The texts of the entries made here.
    private var entries: [Int: String] = [:]
    /// The entry's text after the edits saved here. The entry that is read keeps the one it was given.
    private var edited = "An entry."
    private var answers: [String: StubResponse] = [:]
    private var delays: [String: TimeInterval] = [:]
    private var lost: [String: Bool] = [:]
    private var nodes: [Int: [String: Any]] = [
        7: ["id": 7, "content": "p", "node_type": "user", "user": ["id": 5, "username": "seowriter"],
            "privacy_level": "public", "ai_usage": "train"],
        9: ["id": 9, "content": "An entry.", "node_type": "user", "user": ["id": 5, "username": "seowriter"],
            "privacy_level": "public", "ai_usage": "chat", "child_count": 0, "children": [], "ancestors": []],
    ]
    private var _isFromBefore = false
    private var _isOffline = false
    private var _account = 5

    private func locked<T>(_ work: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return work()
    }

    /// One draft for each place, whichever form writes it, and no version of it.
    var isFromBefore: Bool {
        get { locked { _isFromBefore } }
        set { locked { _isFromBefore = newValue } }
    }

    /// Who is signed in.
    var account: Int {
        get { locked { _account } }
        set { locked { _account = newValue } }
    }

    /// The draft of a place that was written last: "" (a new entry), "parent_id=7", "node_id=9".
    /// Set, it is the only one, and another device's.
    subscript(place: String) -> Row? {
        get { locked { stored.first { $0.place == place }?.row } }
        set {
            locked {
                stored.removeAll { $0.place == place }
                if let newValue { put(newValue, at: place) }
            }
        }
    }

    /// All drafts of a place, the one written last first.
    func texts(_ place: String) -> [String] { locked { stored.filter { $0.place == place }.map(\.row.content) } }

    /// The place's newest draft is changed on another device.
    func change(_ content: String, at place: String) {
        locked {
            guard let at = stored.firstIndex(where: { $0.place == place }) else { return }
            (stored[at].row.content, stored[at].form, stored[at].revision) = (content, "other", 1)
        }
    }

    /// A further draft of the place, another device's.
    func put(_ row: Row, at place: String) {
        locked {
            lastId += 1
            stored.insert(Stored(id: lastId, place: place, row: row), at: 0)
        }
    }

    /// Further fields of a place's newest draft, as GET answers them until somebody writes in it.
    /// `has_stored_chunks`: a recording whose text is still to come.
    func add(_ fields: [String: Any], to place: String) {
        locked {
            guard let at = stored.firstIndex(where: { $0.place == place }) else { return }
            stored[at].more = fields
            stored[at].session = fields["session_id"] as? String
        }
    }

    func set(_ fields: [String: Any], of node: Int) { locked { nodes[node]?.merge(fields) { $1 } } }
    /// Answers `call` ("METHOD /path") in place of the stand-in; nil: the stand-in again.
    func answer(_ call: String, _ status: Int, _ body: String = #"{"error":"no"}"#) { locked { answers[call] = .json(status, body) } }
    func answersAgain(_ call: String) { locked { answers[call] = nil } }
    func delay(_ call: String, _ seconds: TimeInterval) { locked { delays[call] = seconds } }
    /// `call` gets no answer from now on. It is done all the same if it arrives.
    func loseAnswer(to call: String, arrives: Bool) { locked { lost[call] = arrives } }
    func losesNoAnswer() { locked { lost = [:] } }
    /// No connection, until it is there again.
    var isOffline: Bool {
        get { locked { _isOffline } }
        set { locked { _isOffline = newValue } }
    }

    func respond(_ request: URLRequest) -> StubResponse {
        if isOffline { return StubResponse(failWith: URLError(.notConnectedToInternet)) }
        let call = "\(request.httpMethod ?? "") \(request.url?.path(percentEncoded: true) ?? "")"
        if let arrives = locked({ lost[call] }) {
            if arrives { _ = standIn(call, request) }
            return StubResponse(failWith: URLError(.networkConnectionLost))
        }
        var stub = locked { answers[call] } ?? standIn(call, request)
        stub.chunkDelay = locked { delays[call] } ?? 0
        return stub
    }

    private func json(_ status: Int, _ body: [String: Any]) -> StubResponse {
        .json(status, String(data: try! JSONSerialization.data(withJSONObject: body), encoding: .utf8)!)
    }

    private func place(_ ids: [String: Any]) -> String {
        for key in ["node_id", "parent_id"] { if let id = ids[key], !(id is NSNull) { return "\(key)=\(id)" } }
        return ""
    }

    private func standIn(_ call: String, _ request: URLRequest) -> StubResponse {
        let query = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let sent = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        func named(_ name: String) -> String? { query.first { $0.name == name }?.value }
        let asked = place(Dictionary(query.map { ($0.name, $0.value ?? "") }) { first, _ in first })
        switch call {
        case "GET /api/drafts/": return locked { draft(at: asked, for: named("form_key")) }
        case "POST /api/drafts/": return locked { save(sent) }
        case "DELETE /api/drafts/":
            return locked {
                delete(at: asked, form: named("form_key"), upTo: named("revision").flatMap { Int($0) },
                       shown: query.filter { $0.name == "shown" }.compactMap(\.value), session: named("session_id"),
                       row: named("draft_id").flatMap { Int($0) }, entry: named("entry_id").flatMap { Int($0) })
            }
        case "DELETE /api/drafts/streaming/s1/discard":
            locked { stored.removeAll { $0.session == "s1" && $0.revision == nil } }
            return json(200, [:])
        case "GET /api/nodes/7": return json(200, locked { nodes[7]! })
        case "GET /api/nodes/9": return json(200, locked { nodes[9]! })
        case "PUT /api/nodes/9":
            return json(200, ["node": ["id": 9, "content": locked { () -> String in
                // A change of the spaces around the text isn't stored.
                if let text = sent["content"] as? String, text.jsTrimmed != edited.jsTrimmed { edited = text }
                return edited
            }], "descendants_updated": 0])
        case "POST /api/nodes/":
            return json(201, ["id": locked { () -> Int in
                lastEntry += 1
                entries[lastEntry] = sent["content"] as? String
                return lastEntry
            }])
        case "POST /api/textmode/start":
            locked { entries[2] = sent["content"] as? String }
            return json(202, ["conversation_id": 1, "user_node_id": 2, "llm_node_id": 3])
        default: return json(404, ["error": "unexpected \(call)"])
        }
    }

    private func fields(of draft: Stored) -> [String: Any] {
        var fields: [String: Any] = [
            "id": draft.id, "content": draft.row.content, "updated_at": "2026-12-24T10:00:00Z",
            "privacy_level": draft.row.privacy ?? NSNull(), "ai_usage": draft.row.aiUsage ?? NSNull(),
        ]
        if let session = draft.session { fields["session_id"] = session }
        if !_isFromBefore { fields["version"] = draft.version }
        if draft.place == "node_id=9", let base = draft.base, base != nodes[9]?["content"] as? String {
            fields["older_than_entry"] = true
            fields["entry_updated_at"] = "2026-12-24T11:00:00Z"
        }
        return fields
    }

    private func draft(at place: String, for form: String?) -> StubResponse {
        // What the form wrote itself isn't named.
        let rows = stored.filter { $0.place == place && ($0.form == nil || $0.form != form || _isFromBefore) }
        guard let draft = rows.first else { return json(404, ["error": "No draft found"]) }
        var body = fields(of: draft).merging(draft.more) { $1 }
        let others = rows.dropFirst()
        let older = others.first { other in
            let text = other.row.content
            return !text.isEmpty && !other.isToCome && (draft.isToCome || text != draft.row.content
                && (place.hasPrefix("node_id") || !draft.row.content.hasPrefix(text)))
        }
        if let older, !_isFromBefore { body["older_draft"] = fields(of: older).merging(older.more) { $1 } }
        if !draft.isToCome, let recording = others.first(where: \.isToCome) {
            body["interrupted"] = fields(of: recording).merging(recording.more) { $1 }
        }
        // Outside an edit only a form that names itself is told of it.
        if !place.hasPrefix("node_id"), form == nil { body["older_draft"] = nil }
        return json(200, body)
    }

    private func save(_ sent: [String: Any]) -> StubResponse {
        if let owner = sent["user_id"] as? Int, owner != _account { return json(403, ["error": "Another account"]) }
        let place = place(sent)
        let (form, revision) = (sent["form_key"] as? String, sent["revision"] as? Int)
        func first(_ isIt: (Stored) -> Bool) -> Stored? { stored.first { $0.place == place && isIt($0) } }
        let session = sent["session_id"] as? String, continued = sent["continues"] as? String
        let found = _isFromBefore ? first { _ in true }
            : first { session != nil && $0.session == session && ($0.form == nil || $0.form == form) }
                ?? first { $0.form == form } ?? first { $0.version == continued }
        if let found, !_isFromBefore, found.form == form, let own = found.revision, let revision, own > revision {
            return json(200, fields(of: found))
        }
        if found == nil { lastId += 1 }
        var draft = found ?? Stored(id: lastId, place: place, row: Row(content: ""))
        draft.row.content = sent["content"] as? String ?? ""
        if let level = sent["privacy_level"] { draft.row.privacy = level as? String }
        if let usage = sent["ai_usage"] { draft.row.aiUsage = usage as? String }
        (draft.form, draft.revision, draft.more, draft.base) = (form, revision, [:], sent["base_content"] as? String)
        // The form's text was in another one before.
        stored.removeAll {
            $0.id == draft.id || (!_isFromBefore && $0.place == place && $0.session == nil
                && ($0.form == form || $0.version == continued))
        }
        stored.insert(draft, at: 0)
        return json(200, fields(of: draft))
    }

    private func delete(at place: String, form: String?, upTo revision: Int?, shown: [String], session: String?,
                        row: Int?, entry: Int?) -> StubResponse {
        let gone: [Stored]
        if _isFromBefore {
            gone = stored.filter { $0.place == place && (row == nil || $0.id == row) }
        } else {
            gone = stored.filter { draft in
                guard draft.place == place else { return false }
                if draft.form == form, let own = draft.revision, let revision, own > revision { return false }
                return shown.contains(draft.version) || (revision != nil && (draft.form == form
                    || (session != nil && draft.session == session && draft.form == nil)))
            }
        }
        // An earlier state of what was sent goes too: all of it is in the entry.
        let sent = gone.isEmpty || _isFromBefore ? nil : entry.flatMap { entries[$0] }
        stored.removeAll { draft in
            gone.contains { $0.id == draft.id }
                || (draft.place == place && draft.session == nil && sent?.hasPrefix(draft.row.content) == true)
        }
        return gone.isEmpty ? json(404, ["error": "No draft found"]) : json(200, ["message": "Draft deleted"])
    }
}
