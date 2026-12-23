import Foundation
import Observation
import UIKit

/// What this phone knows of errands and the server doesn't (yet): words typed on an
/// errand's page that could not be saved, kept until the page is opened again, and
/// the errands deleted here, so that a link to one goes where no request is made
/// for it (the Voice screen under the errand's page). Gone at sign-out.
@MainActor
@Observable
final class ErrandDesk {
    struct Note: Equatable {
        /// The text the person began to change, and what they made of it.
        var base: String
        var text: String
    }

    @ObservationIgnored var notes: [Int: Note] = [:]
    @ObservationIgnored var answers: [Int: [String]] = [:]
    private(set) var deleted: Set<Int> = []

    func forget(_ id: Int) {
        notes[id] = nil
        answers[id] = nil
    }

    func wasDeleted(_ id: Int) {
        forget(id)
        deleted.insert(id)
    }

    func reset() {
        notes = [:]
        answers = [:]
        deleted = []
    }
}

/// A press and its answer (web `usePress`): until the answer is there a second press
/// does nothing, and when it did not work `problem` says so.
@MainActor
@Observable
final class ErrandPress {
    private(set) var busy = false
    var problem: String?

    /// Runs `work` unless a press still waits. True when it went through.
    @discardableResult
    func run(_ work: () async throws -> Void) async -> Bool {
        guard !busy else { return false }
        busy = true
        problem = nil
        defer { busy = false }
        do {
            try await work()
            return true
        } catch {
            problem = ErrandText.problem(error)
            UIAccessibility.post(notification: .announcement, argument: problem)
            return false
        }
    }
}

/// One errand's page (web `ErrandPage`): Loore's questions, the note, the way and how
/// it ended. Only `send()` lets anything out, and it sends what stands on the sheet at
/// that moment, whether or not it was saved before.
@MainActor
@Observable
final class ErrandModel {
    let id: Int
    private(set) var errand: Errand?
    /// Deleted, somebody else's, or errands are off for the person.
    private(set) var gone = false
    /// The first answer did not come (no connection).
    private(set) var loadProblem: String?
    let press = ErrandPress()

    /// The text on the sheet.
    private(set) var text = ""
    /// "Saved.", or that it isn't yet.
    private(set) var savedLine = ""
    /// What the person struck of "What stays yours", to put it back.
    private(set) var struck = ""
    /// The sheet leaves the desk: it was sent.
    private(set) var leaving = false
    var answers: [String] = [] { didSet { keepAnswers() } }

    static let unsaved = "Your changes are not saved yet."
    static let saved = "Saved."

    struct Times {
        var poll: TimeInterval = 3
        var save: TimeInterval = 0.9
        /// A save that failed is tried again after this long (the web waits for the
        /// next change; a phone loses its connection more often).
        var saveAgain: TimeInterval = 5
        var leave: TimeInterval = 0.42
    }

    @ObservationIgnored private let api: APIClient
    @ObservationIgnored private let desk: ErrandDesk
    @ObservationIgnored private let times: Times
    /// The text the server has.
    @ObservationIgnored private var base = ""
    @ObservationIgnored private var timer: Task<Void, Never>?
    @ObservationIgnored private var inFlight: Task<Void, Never>?
    @ObservationIgnored private var sending = false
    /// Counts the presses that changed the errand: an answer to a question asked
    /// before one is an old one.
    @ObservationIgnored private var turn = 0
    @ObservationIgnored private var lookedAt = Date.distantPast
    @ObservationIgnored private var deleted = false

    init(id: Int, api: APIClient, desk: ErrandDesk, times: Times = Times()) {
        self.id = id
        self.api = api
        self.desk = desk
        self.times = times
    }

    // MARK: Reading it

    func load() async {
        let asked = turn
        do {
            let fresh: Errand = try await api.get(APIPath.errand(id), poll: true)
            guard asked == turn else { return }
            lookedAt = Date()
            loadProblem = nil
            take(fresh)
        } catch let error as APIError where error.isNotFound {
            if asked == turn { gone = true }
        } catch {
            // The next look, or the person's press, tells more.
            if errand == nil, (error as? APIError)?.isCancelled != true { loadProblem = ErrandText.noAnswer }
        }
    }

    var works: Bool { errand?.works == true }

    /// Reads it when the page comes up (or the app comes back), unless that was just done.
    func look() async {
        if Date().timeIntervalSince(lookedAt) > 1 { await load() }
    }

    /// `look()`, and again and again while Loore is at it. The page runs this as long as
    /// it is up, anew when `works` changes; it looks at once when the app comes back.
    func watch() async {
        await look()
        while !Task.isCancelled, !gone, works {
            await Poller.sleep(times.poll, wake: .foreground)
            guard !Task.isCancelled else { return }
            if UIApplication.shared.applicationState != .background { await load() }
        }
    }

    private func take(_ fresh: Errand) {
        let before = errand?.state
        errand = fresh
        switch fresh.state {
        case .note:
            guard before != .note || text == base else { return } // the person is writing
            let kept = desk.notes[id]
            base = fresh.text
            text = fresh.text
            if let kept, kept.base == fresh.text, kept.text != fresh.text {
                text = kept.text
                savedLine = Self.unsaved
                saveSoon(0)
            }
        case .questions:
            if answers.count != fresh.questions.count {
                let kept = desk.answers[id] ?? []
                answers = fresh.questions.indices.map { kept.indices.contains($0) ? kept[$0] : "" }
            }
        default:
            timer?.cancel()
            timer = nil
            desk.forget(id)
        }
    }

    // MARK: Presses

    /// One press on the server; its answer is the errand as it is then.
    private func act(_ action: String, _ body: [String: JSONValue] = [:]) async -> Bool {
        let worked = await press.run {
            let fresh: Errand = try await api.post(APIPath.errand(id, action), json: .object(body))
            changed(fresh)
        }
        if !worked { await lookAgain() }
        return worked
    }

    private func changed(_ fresh: Errand) {
        turn += 1
        take(fresh)
    }

    /// After a press that did not work: the errand may have moved on meanwhile (sent
    /// from another device), or the answer got lost on the way back.
    private func lookAgain() async {
        let before = errand?.state
        let said = press.problem
        await load()
        if errand?.state != before, said == ErrandText.noAnswer { press.problem = nil }
    }

    func answerQuestions() async {
        let given = answers.map { JSONValue.string($0) }
        _ = await act("answers", ["answers": .array(given)])
    }

    /// "Try again" after the note could not be written.
    func writeAgain() async { _ = await act("retry") }

    /// "Stop". True when nothing more is there: its note was still being written.
    func stop() async -> Bool {
        var dropped = false
        let worked = await press.run {
            let answer: ErrandStopAnswer = try await api.post(APIPath.errand(id, "stop"), json: .object([:]))
            if let fresh = answer.errand { changed(fresh) } else { dropped = true }
        }
        if dropped { desk.wasDeleted(id) }
        if !worked { await lookAgain() }
        return dropped
    }

    /// True when it is deleted.
    func delete() async -> Bool {
        timer?.cancel()
        timer = nil
        let worked = await press.run {
            _ = try await api.delete(APIPath.errand(id), as: EmptyResponse.self)
        }
        if worked {
            turn += 1
            deleted = true
            desk.wasDeleted(id)
        } else {
            await lookAgain()
        }
        return worked
    }

    /// The judgement's answer.
    func judged(_ fresh: Errand) { changed(fresh) }

    // MARK: The note

    var canSend: Bool { errand?.state == .note && !text.jsTrimmed.isEmpty && !press.busy }

    /// "Send it": exactly the text on the sheet goes out, in the request itself, so an
    /// unsaved change goes too and a save that failed sends nothing old. `stood`: the
    /// text at the moment of the press, when the keyboard changed it on its way out.
    func send(_ stood: String? = nil, reduceMotion: Bool = false) async {
        guard canSend else { return }
        timer?.cancel()
        timer = nil
        let onTheSheet = stood ?? text
        sending = true
        let worked = await press.run {
            let fresh: Errand = try await api.post(APIPath.errand(id, "send"),
                                                   json: .object(["text": .string(onTheSheet)]))
            leaving = true
            if !reduceMotion { try? await Task.sleep(nanoseconds: UInt64(times.leave * 1_000_000_000)) }
            changed(fresh)
            leaving = false
        }
        sending = false
        guard !worked else { return }
        await lookAgain()
        if text != base { saveSoon(0) }
    }

    /// The person changed the sheet. It saves itself.
    func change(_ value: String) {
        guard value != text, !sending else { return }
        turn += 1
        text = value
        savedLine = ""
        press.problem = nil
        if text != base { desk.notes[id] = .init(base: base, text: text) }
        saveSoon(times.save)
    }

    private func saveSoon(_ delay: TimeInterval) {
        timer?.cancel()
        timer = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard !Task.isCancelled, let self else { return }
            self.timer = nil
            // Not in this task: a later change cancels it, and must not cut the
            // request off.
            Task { await self.save() }
        }
    }

    /// Saves what stands on the sheet, one request after the other.
    func save() async {
        while let running = inFlight { await running.value }
        guard errand?.state == .note, text != base, !sending, !deleted else { return }
        let request = Task {
            await self.put(self.text)
            self.inFlight = nil
        }
        inFlight = request
        await request.value
    }

    private func put(_ value: String) async {
        do {
            let fresh: Errand = try await api.put(APIPath.errand(id), json: .object(["text": .string(value)]))
            // An answer that comes after "Send it" is an old one.
            guard var now = errand, now.state == .note, !sending else { return }
            turn += 1
            now.text = fresh.text
            errand = now
            base = value
            if text == value {
                savedLine = Self.saved
                desk.notes[id] = nil
            } else {
                desk.notes[id] = .init(base: base, text: text)
            }
        } catch {
            guard errand?.state == .note, !sending else { return }
            savedLine = Self.unsaved
            guard let error = error as? APIError, let status = error.status, status < 500 else {
                saveSoon(times.saveAgain)
                return
            }
            // The server refused it: it says why, or shows what became of the note.
            if error.isNotFound || error.code == "not_now" { await load() } else {
                press.problem = ErrandText.problem(error)
            }
        }
    }

    /// "Strike it" / "Put it back" at what stays with the person.
    func strike() async {
        guard let hers = errand?.hers else { return }
        if !hers.isEmpty { struck = hers }
        let next = hers.isEmpty ? struck : ""
        press.problem = nil
        do {
            let fresh: Errand = try await api.put(APIPath.errand(id), json: .object(["hers": .string(next)]))
            guard errand?.state == .note else { return }
            turn += 1
            errand?.hers = fresh.hers
        } catch {
            press.problem = ErrandText.problem(error)
        }
    }

    // MARK: Leaving the page

    /// The page goes, or the app does: what was typed in the last second is saved.
    func leave() {
        guard errand?.state == .note, text != base, !sending, !deleted else { return }
        timer?.cancel()
        timer = nil
        let application = UIApplication.shared
        var token = UIBackgroundTaskIdentifier.invalid
        token = application.beginBackgroundTask(withName: "loore.errand-save") {
            application.endBackgroundTask(token)
            token = .invalid
        }
        Task {
            await save()
            if token != .invalid { application.endBackgroundTask(token) }
        }
    }

    private func keepAnswers() {
        guard errand?.state == .questions else { return }
        desk.answers[id] = answers.contains { !$0.isEmpty } ? answers : nil
    }
}
