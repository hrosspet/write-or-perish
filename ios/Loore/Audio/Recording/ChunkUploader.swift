import CryptoKit
import Foundation
import UIKit
import os

/// Persisted upload queue for recorded chunks (design doc §9.2, map C §2.3, §8.1).
///
/// - Each chunk's multipart body is written to Application Support first
///   (`completeUntilFirstUserAuthentication`, so it works while the phone is
///   locked). It is deleted only once the server has confirmed that it holds
///   this very audio (its answer names the chunk's digest, A.247), or that the
///   person discarded the recording on this phone (`session_discarded`). Every
///   other answer keeps it, whatever its status, and it is tried again: when
///   the server takes audio again, when the connection or the app is back,
///   with the next recording, at the next launch (`sendWaiting`,
///   `resumePending`).
/// - One worker per session uploads in index order, so chunk 0 (the init
///   segment) always lands first. Nothing overtakes it: while recording it is
///   retried every 16 s at most and never given up; once it is given up (after
///   Stop), later chunks wait behind it (a batch cannot be remuxed without it).
/// - Foreground `URLSession` with the web's retry schedule (4 retries, 2/4/8/16 s).
///   A chunk that still fails, and every pending chunk when the app goes to the
///   background, is also handed to a background `URLSession` (survives
///   suspension and termination; the server dedupes by digest).
/// - `settle` (Stop) makes one more foreground attempt for every chunk the
///   server does not have, up to the first that gets no answer at all: without
///   a connection Stop does not wait for each. A chunk still missing stays
///   queued on disk and is reported, so the caller does not finalize without it.
/// - The server says with each answer what the recording is for this phone
///   (`RecordingAnswer.State`): when it is full, the recorder stops and the
///   recording is finalized (`onLimit`); when another device goes on with it,
///   or it has ended, the recorder stops, what is left is sent, and nothing is
///   finalized (`onOver`). A chunk that has no place in it any more lies in a
///   recording of its own (`Manifest.movedTo`).
/// - A recording nobody on this phone records or finalizes is released once
///   the server has all of it, so that it is offered at once, and forgotten
///   here (`releaseIfSent`, `finish`).
/// - `init_parse_failed` on the recording's first chunk is fatal: the recorder
///   stops, and its audio waits for the next launch. Other 4xx answers are
///   given up without a retry.
/// - An older server refuses a chunk past what one recording may hold
///   (`chunk_index_out_of_range`; `recording_too_large` and `chunk_too_large`
///   come from any server; backend/utils/recording_limits). It and every later
///   chunk are `beyond`: they wait for the next launch. The chunks before are
///   on the server, so the caller finalizes with them (`onLimit`).
/// - Full storage: a chunk whose body cannot be written is kept in memory and
///   sent from there, its write tried again before each attempt; the recorder
///   stops, as at the recording's limit, and says so (`onLimit`). A folder
///   whose manifest is missing or unreadable but still holds bodies is made
///   whole from them when the account they name (`recorded_by`) signs in. When
///   they name none, or several, it stays as it is, unsent, until its recording
///   is continued here: the server lets only its own account do that.
/// - Each session belongs to the account it was recorded under, and uploads
///   only while that account is signed in (#763). A sign-out the person did
///   not ask for (the server refused the sign-in) stops the uploads and keeps
///   the queue (`hold()`); it goes on when that account signs in again. The
///   person's own Logout deletes their account's audio (`reset(account:)`).
/// - A deleted account's audio stays while the account can still be
///   restored and uploads if it is; it leaves the phone when the 30 days end
///   (`accountDeleted`, `removeEnded`; #777).
/// - A continued recording is numbered past every piece of it this phone
///   still holds, which go first; no queued file is written over (#754).
@MainActor
final class ChunkUploader: NSObject {
    static let shared = ChunkUploader()
    static let backgroundIdentifier = "org.loore.app.voice-uploads"
    static let retryDelays: [Double] = [2, 4, 8, 16]
    /// The server numbers what one device records after a start, or after one
    /// "Continue recording", from the next multiple of this (A.247). An older
    /// server counts on.
    static let stretch = 10_000

    /// `fatal` (the server could not read the recording's first chunk) and
    /// `beyond` (past what one recording may hold): no use in sending it again
    /// before the next launch.
    enum ChunkStatus: String, Codable { case pending, stored, failed, fatal, beyond }

    struct ChunkRecord: Codable, Equatable {
        var index: Int
        var status: ChunkStatus
        var contentType: String
        var attempts = 0
        var bytes = 0
        /// The digest (SHA-256, hex) of the chunk's audio, which its body names
        /// too. nil for a chunk an earlier build queued, until it is sent.
        var sha256: String?
        /// The recording that holds the chunk, when it is another one than it
        /// was recorded for (`Manifest.movedTo`).
        var storedIn: String?
    }

    struct Manifest: Codable {
        var sessionId: String
        /// Absolute `…/audio-chunk` URL (the environment at record time).
        var uploadURL: URL
        var chunks: [Int: ChunkRecord] = [:]
        /// Set when the recorder stopped: no more chunks will come.
        var closed = false
        /// The first chunk of this phone's latest recording into the session
        /// (its init segment). Chunks before it were on the server already (a
        /// resumed recording), or are still in this manifest.
        var firstIndex = 0
        /// The first chunk refused as past what one recording may hold (nil
        /// until then, and in manifests from earlier builds): no chunk from it
        /// on is sent before the next launch.
        var limitFrom: Int?
        /// The account the session was recorded under (#763): it uploads only
        /// while that account is signed in. nil in manifests from earlier
        /// builds: the first account that signs in takes them, as those
        /// builds did.
        var account: Int?
        /// The number the server named when this phone last opened the session
        /// (the claim's `next_chunk_index`, 0 for a new session). nil in
        /// manifests from earlier builds, where it was `firstIndex`.
        var serverHeld: Int?
        /// Taken by the first account that signed in from an earlier build,
        /// which recorded no account: whose recording it is, is not known, so
        /// its pieces don't say who recorded them (`recorded_by`).
        var adopted: Bool?
        /// When the account it was recorded under can no longer be restored
        /// (#777: its deletion's date; a past moment once the deletion has
        /// started): from then on the session leaves the phone
        /// (`removeEnded`). Cleared when that account signs in again (a
        /// restore). nil while the account is not known to be deleted, and in
        /// manifests from earlier builds.
        var accountDeletedOn: Date?
        /// What the server last said the recording is for this phone, once it
        /// is no longer open to it (A.247).
        var state: RecordingAnswer.State?
        /// Recordings of their own that hold pieces of this one: released once
        /// the server has all of it.
        var movedTo: [String]?
        /// The server's sentences about this recording that were said: each once.
        var said: [String]?
        /// No session yet: `sessionId` is a name of the phone's own, and nothing is sent
        /// until the server has opened one (`opened`). nil for all others.
        var unopened: Unopened?

        /// The server could not read the recording's first chunk (this phone's
        /// latest stretch of it): nothing of it can be sent before the next launch.
        var isDead: Bool { chunks.values.contains { $0.status == .fatal && $0.index >= firstIndex } }

        /// This phone's pieces in the recording itself, from the number its
        /// latest stretch began at.
        var end: Int {
            let held = chunks.values.filter { $0.status == .stored && $0.storedIn == nil && $0.index >= firstIndex }
            return (held.map(\.index).max() ?? (firstIndex - 1)) + 1
        }

        /// Whether Stop waits for the chunk: one of the phone's latest stretch.
        /// Those of a stretch before may come late, and take their places then.
        func isPart(_ index: Int) -> Bool { index / ChunkUploader.stretch == firstIndex / ChunkUploader.stretch }

        /// The recording had audio when this phone opened it.
        var isContinued: Bool { (serverHeld ?? firstIndex) > 0 }
    }

    /// What was said before the server had opened the recording, when the screen was left
    /// (`UnopenedRecordings`): how to open one for it.
    struct Unopened: Codable, Equatable {
        var parentId: Int?
        var aiUsage: String
        /// When Record was pressed, and how much was said.
        var pressedAt: Date?
        var seconds: Double?
        /// A try to open one has failed; the server's words when it was refused.
        var hasFailed: Bool?
        var refusal: String?
    }

    /// What `settle` reports before finalize.
    struct Outcome: Equatable {
        var produced: Int
        var stored: Int
        /// Chunks of the latest stretch that the server does not have yet (given
        /// up, or held back behind a missing chunk 0). Non-empty = do not
        /// finalize. Chunks refused past the recording's limit are not among
        /// them (`beyond`).
        var failed: [Int]
        var fatalMessage: String?
        /// `total_chunks` for finalize: one past the last piece the server holds
        /// in this recording, or the number this phone's stretch began at when
        /// it holds none of it. Pieces that went to a recording of their own,
        /// or past the recording's limit, are not counted.
        var totalForFinalize = 0
        /// The recording had audio when this phone opened it ("Continue
        /// recording"), so an empty stretch is still a recording.
        var continued = false
        /// Chunks refused as past what one recording may hold: they wait here.
        var beyond = 0
        /// The server's words when it refused a chunk that is still missing
        /// (402, 429; `onRefused`): why Stop cannot finalize (#755).
        var refusal: String?
        /// Another device goes on with the recording, or it has ended
        /// elsewhere (A.247): nothing is to be finalized. The words say what
        /// became of it.
        var over: String?
        /// Its queue is gone (discarded on this phone, or signed out): nothing
        /// is to be finalized, and nothing discarded.
        var gone = false
        /// The server has ended the recording: with what a live conversation
        /// answered, or elsewhere.
        var isEnded = false
    }

    /// Sends one prepared upload; injectable for tests.
    var transport: (URLRequest, URL) async throws -> (Data, HTTPURLResponse) = { request, file in
        let (data, response) = try await ChunkUploader.foregroundSession.upload(for: request, fromFile: file)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        return (data, http)
    }
    /// The same for a body the storage could not take.
    var memoryTransport: (URLRequest, Data) async throws -> (Data, HTTPURLResponse) = { request, body in
        let (data, response) = try await ChunkUploader.foregroundSession.upload(for: request, from: body)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        return (data, http)
    }
    /// Writes a chunk's body or a manifest; tests let it fail as a full storage does.
    var writeFile: (Data, URL) throws -> Void = { data, file in
        try data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
    /// The time (tests set their own).
    var now: () -> Date = Date.init
    /// Seconds to wait before retry `n` (tests shorten it).
    var delay: (Int) -> Double = { ChunkUploader.retryDelays[min($0, ChunkUploader.retryDelays.count - 1)] }
    var cookieHeader: (URL) -> [String: String] = { url in
        HTTPCookie.requestHeaderFields(with: HTTPCookieStorage.shared.cookies(for: url) ?? [])
    }
    /// Tells the server that this phone no longer records the session, so that
    /// it is offered at once (`AudioCenter.connect`).
    /// - Returns: whether the server answered.
    var release: (String) async -> Bool = { _ in true }
    /// Where a session's chunks go, for a folder whose manifest is gone (`AudioCenter.connect`).
    var chunkURL: (String) -> URL? = { _ in nil }
    /// Whether a recorder on this phone records the session, or its Stop is
    /// under way (tests set their own).
    var isInHand: (String) -> Bool = { VoiceRecorder.hasInHand($0) }
    /// Tells the server that a recording is still this phone's while no audio
    /// of it comes.
    let signs = SignsOfLife()
    /// Called once when a session hits a fatal error.
    var onFatal: ((String, String) -> Void)?
    /// Called once per session when the server refuses its audio for the
    /// usage limit or the account's open recordings (402, 429; a recording
    /// that held no audio for too long, backend/utils/recording_limits),
    /// with the server's words. The audio stays on the phone and is sent
    /// again later.
    var onRefused: ((String, String) -> Void)?
    private var refusalsSaid: Set<String> = []
    /// Asked before `onRefused` (#755): a recorder that records the session, or
    /// is stopping it, returns true. It stops, and its `settle` reports the
    /// words (`Outcome.refusal`).
    var onRefusedRecording: ((String) -> Bool)?
    /// Each session's last refusal, until the server stores a chunk of it.
    private var refusals: [String: String] = [:]
    /// Called once per session when it takes no more audio (what one recording
    /// may hold), with the server's words (session id, message), and once when
    /// this phone's storage is full. Asked before `onMessage`: a recorder that
    /// records the session, or is stopping it, returns true and says the words.
    /// It stops, and finalizes with what is there.
    var onLimit: ((String, String) -> Bool)?
    private var limitsSaid: Set<String> = []
    /// The recording is not this phone's to finish any more (A.247): another
    /// device goes on with it, or it has ended. Asked before `onMessage`, with
    /// the server's words (nil when they were said, or there are none): a
    /// recorder that records the session, or is stopping it, returns true and
    /// says them. It stops, and finalizes nothing.
    var onOver: ((String, String?) -> Bool)?
    /// The server's sentence about a recording, each once: where a late piece
    /// of it went, or what became of it while nobody records it here.
    var onMessage: ((String, String) -> Void)?
    /// A chunk was answered 401: the person is signed out, or was a moment ago.
    /// The chunk is kept.
    var onUnauthorized: (() -> Void)?
    /// Sessions whose audio the storage had no room for (said once).
    private var storageFullSaid: Set<String> = []
    /// Called when a background relaunch finished its events.
    var backgroundCompletionHandler: (() -> Void)?
    /// The account signed in now (#763): only sessions recorded under it
    /// upload. nil while nobody is (and in tests, whose sessions have none).
    private(set) var account: Int?
    /// The app signed out without the person asking (`hold`): nothing
    /// uploads until an account signs in (`resumePending`).
    private(set) var isHeld = false
    /// Sessions in memory at `hold`: the next sign-in reads them again from
    /// disk, as a relaunch does.
    private var heldSessions: Set<String> = []

    private var manifests: [String: Manifest] = [:]
    /// Bodies the storage had no room for, by session and index.
    private var inMemory: [String: [Int: Data]] = [:]
    private var workers: [String: Task<Void, Never>] = [:]
    /// Sessions a `settle` is about: it reports before anything of them goes.
    private var settling: Set<String> = []
    /// Releases under way (`releaseIfSent`).
    private var releases: [String: Task<Void, Never>] = [:]
    private let root: URL
    private let fileManager = FileManager.default
    private let log = Logger(subsystem: "org.loore.app", category: "uploads")
    private lazy var backgroundSession: URLSession = {
        let config = URLSessionConfiguration.background(withIdentifier: Self.backgroundIdentifier)
        config.sessionSendsLaunchEvents = true
        config.isDiscretionary = false
        Self.dropCookieStorage(config)
        return URLSession(configuration: config, delegate: BackgroundDelegate(owner: self), delegateQueue: .main)
    }()
    /// Uploads carry the cookie header set by `cookieHeader` (the app's in-memory jar).
    /// Neither session may keep cookies of its own: `HTTPCookieStorage.shared` writes
    /// them, including a refreshed `session` cookie, to a file on disk (review M1).
    static let foregroundSession: URLSession = {
        let config = URLSessionConfiguration.default
        dropCookieStorage(config)
        config.urlCache = nil
        return URLSession(configuration: config)
    }()
    private static func dropCookieStorage(_ config: URLSessionConfiguration) {
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
    }
    private let useBackgroundSession: Bool

    /// Where the shared uploader keeps audio until it is sent.
    static var defaultRoot: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("VoiceUploads", isDirectory: true)
    }

    init(root: URL? = nil, useBackgroundSession: Bool = true) {
        let base = root ?? Self.defaultRoot
        self.root = base
        self.useBackgroundSession = useBackgroundSession
        super.init()
        signs.audioWaits = { [weak self] in self?.waits($0) ?? false }
        signs.heard = { [weak self] sessionId, answer in
            self?.heard(sessionId, answer)
            // The server answers, so it may take what waits too.
            self?.tryAgain(sessionId)
        }
        try? fileManager.createDirectory(at: base, withIntermediateDirectories: true,
                                         attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        // At every start, so for a folder that an earlier version of the app made too.
        PrivateFiles.keepOutOfBackups(base)
        if useBackgroundSession {
            NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification,
                                                   object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    self?.handOffPendingToBackground()
                    self?.fallAsleep()
                }
            }
        }
    }

    // MARK: Public API

    /// Starts tracking a session (before its first chunk), for the account
    /// signed in now. What other recordings left here is tried again.
    /// - Returns: the index the recording's first chunk takes: `firstIndex`
    ///   (the server's next index), or one past the highest chunk this phone
    ///   still holds of the session, whichever is higher (#754). Those chunks
    ///   (a Stop that could not send them) stay and are sent first; the new
    ///   ones never take their numbers or files.
    @discardableResult
    func open(sessionId: String, uploadURL: URL, firstIndex: Int = 0) -> Int {
        // On disk only: read it, so its queued chunks are neither lost nor
        // written over.
        if manifests[sessionId] == nil,
           let saved = loadManifest(sessionId) ?? rebuiltManifest(in: directory(for: sessionId), uploadURL: uploadURL) {
            manifests[sessionId] = saved
        }
        heldSessions.remove(sessionId)
        defer {
            signs.hold(sessionId)
            sendWaiting(except: sessionId)
        }
        guard var manifest = manifests[sessionId] else {
            var manifest = Manifest(sessionId: sessionId, uploadURL: uploadURL)
            manifest.firstIndex = firstIndex
            manifest.serverHeld = firstIndex
            manifest.account = account
            manifests[sessionId] = manifest
            persist(sessionId)
            return firstIndex
        }
        // Kept, also while it holds no chunk yet: a chunk of the recording
        // before may still reach the queue (a left recording's last piece, #753).
        let first = max(firstIndex, (manifest.chunks.keys.max() ?? -1) + 1)
        manifest.serverHeld = max(manifest.serverHeld ?? manifest.firstIndex, firstIndex)
        manifest.firstIndex = first
        manifest.uploadURL = uploadURL
        // The server let this account claim or start it: its recording, and
        // the account is not deleted. It is this phone's again, whatever an
        // answer said of it before.
        manifest.account = account
        manifest.adopted = nil
        manifest.accountDeletedOn = nil
        manifest.state = nil
        manifest.said = nil
        manifest.limitFrom = nil
        manifest.closed = false
        limitsSaid.remove(sessionId)
        storageFullSaid.remove(sessionId)
        overMessages[sessionId] = nil
        fatalMessages[sessionId] = nil
        manifests[sessionId] = manifest
        // Given-up chunks whose body is still here get another chance, as at a relaunch.
        requeue(sessionId)
        persist(sessionId)
        if !manifest.chunks.isEmpty {
            log.info("continuing a session with chunks still on this phone; new chunks from \(first)")
        }
        startWorker(sessionId)
        return first
    }

    /// Writes the chunk to disk and schedules its upload.
    /// - Parameter storeOnly: a live conversation goes on, and has the words: the
    ///   server keeps the sound and doesn't turn it into text (docs/LIVE-CALL.md,
    ///   "The recording that runs along").
    func enqueue(sessionId: String, chunk: RecordedChunk, storeOnly: Bool = false) {
        guard var manifest = manifests[sessionId] else {
            log.error("enqueue for an unknown session")
            return
        }
        // A number this phone already used in the session is never written
        // again (#754): its audio is queued here, or the server has it.
        if manifest.chunks[chunk.index] != nil {
            log.fault("chunk \(chunk.index) is already queued for this session; not written over")
            return
        }
        let digest = Self.digest(of: chunk.data)
        var form = MultipartFormData()
        form.addFile("chunk", filename: "chunk_\(chunk.index).mp4", mimeType: "audio/mp4", data: chunk.data)
        form.addField("chunk_index", String(chunk.index))
        form.addField("mime_type", "audio/mp4")
        form.addField("device_key", RecordingDevice.key)
        for (name, value) in Self.identity(digest, of: manifest) { form.addField(name, value) }
        if storeOnly { form.addField("store_only", "1") }
        let body = form.finalized()
        do {
            try directory(for: sessionId).createIfNeeded(fileManager)
            try writeFile(body, bodyFile(sessionId, chunk.index))
        } catch {
            log.error("could not write chunk \(chunk.index) to disk; it is kept in memory")
            inMemory[sessionId, default: [:]][chunk.index] = body
        }
        // Past the recording's limit, where the server takes no more: it waits.
        let isBeyond = manifest.limitFrom.map { chunk.index >= $0 } ?? false
        manifest.chunks[chunk.index] = ChunkRecord(index: chunk.index, status: isBeyond ? .beyond : .pending,
                                                   contentType: form.contentType, bytes: chunk.data.count,
                                                   sha256: digest)
        manifests[sessionId] = manifest
        persist(sessionId)
        startWorker(sessionId)
        if inMemory[sessionId]?[chunk.index] != nil, storageFullSaid.insert(sessionId).inserted {
            stop(sessionId, Self.storageFullMessage)
        }
    }

    /// The recorder paused the recording, or resumed it.
    /// - Parameter asleep: the microphone is off and the app in the background,
    ///   so iOS suspends it soon.
    func paused(sessionId: String, asleep: Bool) { signs.paused(sessionId, asleep: asleep) }
    func resumed(sessionId: String) { signs.resumed(sessionId) }

    /// A recording the server hasn't opened yet: its chunks are kept like all others, under
    /// the account that pressed Record, and wait. The name it has until then.
    func openLater(_ unopened: Unopened, account: Int?) -> String {
        // Not `open`: the server knows nothing of it yet, so it gets no signs of life.
        var manifest = Manifest(sessionId: "unopened-\(UUID().uuidString)", uploadURL: URL(string: "about:blank")!)
        manifest.account = account
        manifest.unopened = unopened
        manifests[manifest.sessionId] = manifest
        persist(manifest.sessionId)
        return manifest.sessionId
    }

    /// Those of the account signed in now that are complete.
    func unopened() -> [(name: String, about: Unopened)] {
        guard !isHeld else { return [] }
        return manifests.values.filter { $0.closed && $0.account == account }
            .compactMap { manifest in manifest.unopened.map { (manifest.sessionId, $0) } }
            .sorted { $0.0 < $1.0 }
    }

    /// Whether something waits that the signed-in account said, also while it is still written.
    var holdsUnopened: Bool {
        manifests.values.contains { $0.unopened != nil && $0.account == account }
    }

    /// The server has opened no session for it. It stays. False when it isn't the signed-in
    /// account's (any more): nothing is to be said of it then.
    func notOpened(_ name: String, refusal: String?) -> Bool {
        guard unopened().contains(where: { $0.name == name }) else { return false }
        manifests[name]?.unopened?.hasFailed = true
        manifests[name]?.unopened?.refusal = refusal
        persist(name)
        return true
    }

    /// The server has opened a session for it: it is one like all others now. False when it
    /// isn't there any more (signed out, discarded).
    func opened(_ name: String, as sessionId: String, uploadURL: URL) -> Bool {
        guard !isHeld, var manifest = manifests[name], manifest.unopened != nil, manifest.account == account,
              // What the storage has no room for is only in memory.
              (try? fileManager.moveItem(at: directory(for: name), to: directory(for: sessionId))) != nil
                || inMemory[name]?.isEmpty == false
        else { return false }
        manifests[name] = nil
        inMemory[sessionId] = inMemory.removeValue(forKey: name)
        (manifest.sessionId, manifest.uploadURL, manifest.unopened) = (sessionId, uploadURL, nil)
        manifests[sessionId] = manifest
        persist(sessionId)
        startWorker(sessionId)
        return true
    }

    /// No more chunks for this session.
    func close(sessionId: String) {
        manifests[sessionId]?.closed = true
        signs.stopped(sessionId)
        persist(sessionId)
    }

    /// Waits until every chunk of a closed session is stored, given up, or fatal,
    /// then gives the missing chunks one more foreground attempt (the thinking
    /// cue keeps the app running here), up to the first that gets no answer.
    /// Missing chunks stay queued on disk.
    func settle(sessionId: String) async -> Outcome {
        close(sessionId: sessionId)
        settling.insert(sessionId)
        defer { settling.remove(sessionId) }
        while let worker = workers[sessionId] {
            await worker.value
            if workers[sessionId] == worker { workers[sessionId] = nil }
        }
        await finalPass(sessionId)
        let result = outcome(sessionId)
        requeue(sessionId)
        persist(sessionId)
        if !waits(sessionId) { releaseMoved(sessionId) }
        return result
    }

    /// Waits until every chunk queued so far is on the server or was given up for
    /// now; the session goes on. Whether the server has them all.
    func sent(sessionId: String) async -> Bool {
        while let worker = workers[sessionId] {
            await worker.value
            if workers[sessionId] == worker { workers[sessionId] = nil }
        }
        let outcome = outcome(sessionId)
        return outcome.failed.isEmpty && !outcome.gone && outcome.beyond == 0
    }

    func outcome(_ sessionId: String) -> Outcome {
        guard let manifest = manifests[sessionId] else {
            return Outcome(produced: 0, stored: 0, failed: [], fatalMessage: nil, gone: true)
        }
        let chunks = Array(manifest.chunks.values)
        let failed = chunks.filter { ($0.status == .pending || $0.status == .failed) && manifest.isPart($0.index) }
            .map(\.index).sorted()
        return Outcome(produced: chunks.count,
                       stored: chunks.filter { $0.status == .stored }.count,
                       failed: failed,
                       fatalMessage: manifest.isDead ? fatalMessages[sessionId] : nil,
                       totalForFinalize: manifest.end,
                       continued: manifest.isContinued,
                       beyond: chunks.filter { $0.status == .beyond }.count,
                       refusal: failed.isEmpty ? nil : refusals[sessionId],
                       over: manifest.state?.isOver == true
                           ? overMessages[sessionId] ?? RecordingDevice.endedMessage : nil,
                       isEnded: manifest.state == .ended || ended.contains(sessionId))
    }

    /// The person logs out, so there is no later (#768): retry pauses under
    /// way end now, and every recording of this account that waits here, given
    /// up or refused before, gets another attempt. A recording still being
    /// written is left to its recorder.
    /// - Returns: one task per waiting recording, done when it was tried.
    func sendNow() -> [Task<Void, Never>] {
        pauses.values.forEach { $0.cancel() }
        let waiting = manifests.values.filter { $0.closed && mayUpload($0.sessionId) && waits($0.sessionId) }
        return waiting.map { manifest in
            Task {
                _ = await settle(sessionId: manifest.sessionId)
                releaseIfSent(manifest.sessionId)
            }
        }
    }

    /// What waits here is tried again: the connection or the app is back,
    /// another recording starts, or the server answered a sign of life.
    /// Recordings the server has all of by now are released.
    func sendWaiting(except current: String? = nil) {
        for sessionId in Array(manifests.keys) where sessionId != current { tryAgain(sessionId) }
        signs.wake()
    }

    private func tryAgain(_ sessionId: String) {
        guard mayUpload(sessionId), workers[sessionId] == nil, !settling.contains(sessionId) else { return }
        requeue(sessionId)
        if waits(sessionId) { startWorker(sessionId) } else { releaseIfSent(sessionId) }
    }

    /// Nobody on this phone finishes the recording any more (its Stop failed,
    /// or it is not this phone's to finish): it is released once the server has
    /// all of it, now or after a later try.
    func letGo(sessionId: String) { releaseIfSent(sessionId) }

    /// Whether the recording is not this phone's to finish any more.
    func isOver(_ sessionId: String) -> Bool { manifests[sessionId]?.state?.isOver == true }

    /// Sends what this phone still has of a recording nobody records or
    /// finishes here, so that whoever asks for its text gets all of it.
    /// - Returns: whether nothing of it waits here any more.
    func sendRest(of sessionId: String) async -> Bool {
        guard let manifest = manifests[sessionId] else { return true }
        guard manifest.closed, !isInHand(sessionId) else { return false }
        if waits(sessionId), !settling.contains(sessionId) { _ = await settle(sessionId: sessionId) }
        releaseIfSent(sessionId)
        await released(sessionId)
        return !waits(sessionId)
    }

    /// Returns when a release of the session on its way is done: a claim sent
    /// after it is not undone by it.
    func released(_ sessionId: String) async {
        await releases[sessionId]?.value
    }

    /// The recording is finished (finalized, or released): forgotten here, with
    /// its files. Audio the server did not take stays for the next launch.
    func finish(sessionId: String) {
        guard let manifest = manifests[sessionId], manifest.chunks.keys.contains(where: { hasBody(sessionId, $0) })
        else { return forget(sessionId: sessionId) }
        workers[sessionId]?.cancel()
        workers[sessionId] = nil
        signs.end(sessionId)
        // What the storage has no room for is only in memory, and stays there.
        if inMemory[sessionId]?.isEmpty ?? true { dropFromMemory(sessionId) }
    }

    /// Forgets a session and deletes its files (discarded).
    func forget(sessionId: String) {
        workers[sessionId]?.cancel()
        workers[sessionId] = nil
        dropFromMemory(sessionId)
        inMemory[sessionId] = nil
        try? fileManager.removeItem(at: directory(for: sessionId))
    }

    /// Forgets a session's state in memory; its files stay.
    private func dropFromMemory(_ sessionId: String) {
        manifests[sessionId] = nil
        fatalMessages[sessionId] = nil
        refusals[sessionId] = nil
        overMessages[sessionId] = nil
        degraded.remove(sessionId)
        halted.remove(sessionId)
        unheard[sessionId] = nil
        ended.remove(sessionId)
        limitsSaid.remove(sessionId)
        storageFullSaid.remove(sessionId)
        heldSessions.remove(sessionId)
        signs.end(sessionId)
    }

    /// An account signed in (at launch, or again after a sign-out): upload
    /// whatever a killed app, or a sign-out the person did not ask for (`hold`),
    /// left of this account's recordings. Sessions recorded under another
    /// account stay on the phone, unsent, until that account signs in (#763).
    /// Each recording is released once the server has all of it, however long
    /// ago its last sign of life was: a session another device continued since
    /// stays that device's (the server compares `device_key`).
    /// - Parameter account: the account signed in (nil only in tests).
    /// - Returns: done when each is sent and released, so that it is offered at
    ///   once (#423 walk test), or can't be for now.
    @discardableResult
    func resumePending(account: Int? = nil) -> Task<Void, Never> {
        self.account = account
        isHeld = false
        // Held at a sign-out: read again from disk below, as after a relaunch.
        // What the storage has no room for is only in memory, and stays there.
        for sessionId in heldSessions where inMemory[sessionId]?.isEmpty ?? true { dropFromMemory(sessionId) }
        heldSessions = []
        // Deleted accounts whose 30 days have ended meanwhile (#777).
        removeEnded()
        // The account signed in, so it is not deleted (a restore): its audio
        // stays until it is sent, as after any sign-in.
        for (sessionId, manifest) in manifests where manifest.account == account && manifest.accountDeletedOn != nil {
            manifests[sessionId]?.accountDeletedOn = nil
            persist(sessionId)
        }
        for dir in sessionDirectories() where manifests[dir.lastPathComponent] == nil {
            let saved = savedManifest(in: dir)
            guard var resumed = saved ?? rebuiltManifest(in: dir), saved != nil || resumed.account != nil else {
                // Unreadable. Without audio there is nothing to resume; audio
                // that does not say whose it is stays as it is.
                if !holdsBodies(dir) { try? fileManager.removeItem(at: dir) }
                continue
            }
            // Another account's recording: it stays for that account, and is
            // never sent with this one's sign-in (#763).
            if let owner = resumed.account, owner != account { continue }
            // The app ended between the two steps of `opened`: back to the first.
            var dir = dir
            if resumed.unopened != nil, dir.lastPathComponent != resumed.sessionId {
                try? fileManager.moveItem(at: dir, to: directory(for: resumed.sessionId))
                dir = directory(for: resumed.sessionId)
            }
            // From an earlier build: this account takes it, as that build did.
            if resumed.account == nil && account != nil { resumed.adopted = true }
            resumed.account = account
            resumed.accountDeletedOn = nil
            // No recorder adds to a session left by an earlier launch.
            resumed.closed = true
            // What the server would not take then gets another try.
            resumed.limitFrom = nil
            for index in resumed.chunks.keys where hasBody(resumed.sessionId, index) {
                resumed.chunks[index]?.status = .pending
            }
            // A session an earlier build gave up for good, and deleted the audio of.
            if resumed.isDead {
                if !holdsBodies(dir) { try? fileManager.removeItem(at: dir) }
                continue
            }
            manifests[resumed.sessionId] = resumed
            persist(resumed.sessionId)
        }
        // Given-up chunks whose body is still here get another chance (B1).
        sendWaiting()
        let left = Array(manifests.keys)
        return Task {
            for sessionId in left {
                await workers[sessionId]?.value
                await released(sessionId)
            }
        }
    }

    /// The app signed out without the person asking: the server no longer
    /// takes this sign-in (a 401), or the person left the restore question
    /// (#763). Every upload stops (each carries that sign-in's cookie), and
    /// the queue stays on the phone with the account each session was
    /// recorded under. A chunk the recorder still hands over is kept the same
    /// way. When that account signs in again, its sessions upload
    /// (`resumePending`); under another account they are never sent. When
    /// the account is deleted, `accountDeleted` follows and sets when its
    /// sessions leave the phone (#777).
    func hold() {
        isHeld = true
        account = nil
        stopEveryUpload()
        heldSessions.formUnion(manifests.keys)
    }

    /// The person signed out (Logout, M2): stop every upload (foreground and
    /// background, which carry this sign-in's cookie) and delete the audio
    /// recorded under `account`, so none of it stays on disk
    /// (`holdsUnsentAudio` lets the screen say so first, #763). Deleting the
    /// account does not come here: its audio is held (`accountDeleted`). Audio
    /// another account recorded on this phone stays for that account; it is
    /// never sent with another account's cookies.
    /// - Parameter owner: the account signing out; nil (it could not be
    ///   loaded) deletes every session's audio.
    func reset(account owner: Int?) {
        // Asked before the manifests in memory go.
        let going = sessionDirectories().filter { belongs($0, to: owner) }
        stopEveryUpload()
        // Another account's audio that only fits in memory stays there.
        let others = manifests.filter { sessionId, manifest in
            owner != nil && manifest.account != nil && manifest.account != owner && inMemory[sessionId]?.isEmpty == false
        }
        manifests = others
        inMemory = inMemory.filter { others[$0.key] != nil }
        fatalMessages = [:]
        overMessages = [:]
        refusalsSaid = []
        refusals = [:]
        limitsSaid = []
        storageFullSaid = []
        degraded = []
        halted = []
        unheard = [:]
        heldSessions = Set(others.keys)
        account = nil
        isHeld = false
        for dir in going { try? fileManager.removeItem(at: dir) }
    }

    /// Whether this phone holds audio recorded under `owner` (under any
    /// account when nil) that has not reached the server: what `reset`
    /// deletes. A chunk's file is deleted once the server has it.
    func holdsUnsentAudio(account owner: Int?) -> Bool {
        for (sessionId, bodies) in inMemory where !bodies.isEmpty {
            if owner == nil || manifests[sessionId]?.account == nil || manifests[sessionId]?.account == owner { return true }
        }
        return sessionDirectories().contains { holdsBodies($0) && belongs($0, to: owner) }
    }

    /// Whether a folder goes with `owner`'s Logout: its session was recorded
    /// under that account, or by an earlier build, which wrote none down. When
    /// its manifest can't be read, its pieces say whose it is; when they don't,
    /// it is not known, and the folder stays.
    private func belongs(_ dir: URL, to owner: Int?) -> Bool {
        guard let owner else { return true }
        if let manifest = manifests[dir.lastPathComponent] ?? savedManifest(in: dir) {
            return manifest.account == nil || manifest.account == owner
        }
        return !holdsBodies(dir) || accountNamed(in: dir) == owner
    }

    /// The phone learned that `deleted.account` is deleted (#777): the
    /// person deleted it here, the server refused its sign-in and said so,
    /// or a sign-in reached its restore question. Its sessions stay on the
    /// phone while the account can still be restored: a restore and
    /// sign-in sends them (`resumePending`). They leave the phone when that
    /// ends (`DeletedAccount.audioRemovedAt`: on the deletion's date, or at
    /// once when it has started or the account is gone; `removeEnded`).
    /// With no date known they are kept, as after any sign-out. An answer
    /// about the account signed in now changes nothing: it arrived after a
    /// sign-in, which shows the account is back.
    func accountDeleted(_ deleted: DeletedAccount) {
        guard let removeAt = deleted.audioRemovedAt, deleted.account != account else { return }
        for dir in sessionDirectories() {
            let sessionId = dir.lastPathComponent
            if manifests[sessionId]?.account == deleted.account {
                manifests[sessionId]?.accountDeletedOn = removeAt
                persist(sessionId)
            } else if manifests[sessionId] == nil, var saved = savedManifest(in: dir) ?? rebuiltManifest(in: dir),
                      saved.account == deleted.account {
                saved.accountDeletedOn = removeAt
                write(saved)
            }
        }
        removeEnded()
    }

    /// Removes the sessions of deleted accounts whose date has passed
    /// (#777): the account can no longer be restored, so their audio can
    /// never be sent. Runs at launch, when the app comes back to the
    /// foreground, at every sign-in and when the phone learns of a
    /// deletion. Never the signed-in account's.
    func removeEnded() {
        let current = now()
        for dir in sessionDirectories() {
            let sessionId = dir.lastPathComponent
            guard let manifest = manifests[sessionId] ?? savedManifest(in: dir),
                  let end = manifest.accountDeletedOn, end <= current,
                  manifest.account != account else { continue }
            forget(sessionId: sessionId)
            log.info("removed a deleted account's recording that had not reached the server")
        }
    }

    private func sessionDirectories() -> [URL] {
        (try? fileManager.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? []
    }

    private func stopEveryUpload() {
        workers.values.forEach { $0.cancel() }
        workers = [:]
        releases.values.forEach { $0.cancel() }
        signs.endAll()
        if useBackgroundSession {
            backgroundSession.getAllTasks { tasks in tasks.forEach { $0.cancel() } }
        }
    }

    /// Only the signed-in account's sessions upload, and nothing while held (#763).
    private func mayUpload(_ sessionId: String) -> Bool {
        guard !isHeld, let manifest = manifests[sessionId], manifest.unopened == nil else { return false }
        return manifest.account == account
    }

    /// Whether audio of the session is still on this phone, to be sent.
    func waits(_ sessionId: String) -> Bool {
        guard let manifest = manifests[sessionId], !manifest.isDead else { return false }
        return manifest.chunks.values.contains {
            ($0.status == .pending || $0.status == .failed) && hasBody(sessionId, $0.index)
        }
    }

    /// Given-up chunks whose audio is still here are pending again.
    private func requeue(_ sessionId: String) {
        guard let manifest = manifests[sessionId], !manifest.isDead else { return }
        for record in manifest.chunks.values where record.status == .failed && hasBody(sessionId, record.index) {
            manifests[sessionId]?.chunks[record.index]?.status = .pending
        }
        unheard[sessionId] = nil
    }

    // MARK: Worker

    private var fatalMessages: [String: String] = [:]
    /// What the server said when the recording was no longer this phone's to
    /// finish (`Outcome.over`).
    private var overMessages: [String: String] = [:]
    /// Sessions where a chunk already used up its retries (the network is
    /// down): later chunks get one attempt each, then go to the background
    /// session, so Stop does not wait 30 s per chunk.
    private var degraded: Set<String> = []
    /// Sessions the server has ended (`Outcome.isEnded`).
    private var ended: Set<String> = []
    /// Sessions whose pass over the queue ends here, since the other chunks
    /// would fare the same: the server does not answer and no more chunks come,
    /// or it refuses the recording's audio. The next pass begins anew.
    private var halted: Set<String> = []
    /// Whether an answer has named a digest: the server is one that keeps what
    /// it is sent (A.247).
    private var serverConfirms = false
    /// Chunks given up without any answer: tried again as soon as the server
    /// takes a chunk of the session.
    private var unheard: [String: Set<Int>] = [:]

    /// Pauses between two attempts, under way now (`sendNow` ends them).
    private var pauses: [String: Task<Void, Error>] = [:]

    /// Waits `seconds` before the next attempt.
    /// - Returns: whether `sendNow` ended the wait.
    private func pause(_ sessionId: String, _ seconds: Double) async -> Bool {
        let pause = Task { try await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)) }
        pauses[sessionId] = pause
        defer { if pauses[sessionId] == pause { pauses[sessionId] = nil } }
        return await withTaskCancellationHandler {
            (try? await pause.value) == nil
        } onCancel: {
            pause.cancel()
        }
    }

    private func startWorker(_ sessionId: String) {
        guard workers[sessionId] == nil, mayUpload(sessionId) else { return }
        halted.remove(sessionId)
        signs.hold(sessionId)
        workers[sessionId] = Task { [weak self] in
            guard let self else { return }
            await self.drain(sessionId)
            // Cancelled (held, forgotten): another worker may have its place.
            guard !Task.isCancelled else { return }
            // No suspension between drain's last check and this line (main actor),
            // so a chunk enqueued meanwhile starts a new worker.
            self.workers[sessionId] = nil
            self.releaseIfSent(sessionId)
        }
    }

    private func drain(_ sessionId: String) async {
        while !Task.isCancelled, !halted.contains(sessionId) {
            guard let manifest = manifests[sessionId], !manifest.isDead,
                  let next = manifest.chunks.values.filter({ $0.status == .pending }).min(by: { $0.index < $1.index })
            else { return }
            // Nothing overtakes a given-up init segment (B1).
            if manifest.chunks[manifest.firstIndex]?.status == .failed { return }
            await upload(sessionId, index: next.index)
        }
    }

    /// The session's first chunk (the init segment) is not on the server yet.
    private func initMissing(_ manifest: Manifest) -> Bool {
        guard let record = manifest.chunks[manifest.firstIndex] else { return false }
        return record.status != .stored
    }

    private enum AttemptResult {
        case stored(RecordingAnswer)
        /// Answered, but not now (5xx, a body that did not arrive whole).
        case retry
        /// No answer at all.
        case silent
        case fatal(String), limit(String)
        /// Refused for this chunk alone, or for all of the recording's.
        case giveUp, giveUpAll, refused(String)
        case signedOut
        /// An older server takes nothing more of this recording from this
        /// phone: another device continued it, or it is gone there.
        case over(RecordingAnswer.State, String)
        /// The person discarded the recording on this phone.
        case discarded
        /// An older server has ended the recording (400 `session_not_active`).
        case notActive
    }

    private func upload(_ sessionId: String, index: Int) async {
        var attempt = 0
        let isInit = manifests[sessionId]?.firstIndex == index
        while !Task.isCancelled {
            // A background copy may have landed while this one waited.
            guard let record = manifests[sessionId]?.chunks[index], record.status != .stored else { return }
            // Its retries were used up in an earlier pass: one attempt now.
            let again = record.attempts > Self.retryDelays.count
            let result = await attemptUpload(sessionId, index: index)
            let answered: Bool
            switch result {
            case .retry: answered = true
            case .silent: answered = false
            default:
                take(result, sessionId, index)
                return
            }
            if isInit && manifests[sessionId]?.closed == false {
                // Chunk 0 is never given up while recording: later chunks wait
                // behind it (B1). One background copy after the regular retries.
                if attempt == Self.retryDelays.count { startBackgroundUpload(sessionId, index: index) }
            } else if attempt >= Self.retryDelays.count || again || degraded.contains(sessionId) {
                log.error("chunk \(index) failed after \(attempt + 1) attempts; handing to the background session")
                degraded.insert(sessionId)
                mark(sessionId, index, .failed)
                startBackgroundUpload(sessionId, index: index)
                if !answered {
                    unheard[sessionId, default: []].insert(index)
                    // The rest is not tried piece by piece without a connection.
                    if manifests[sessionId]?.closed == true { halted.insert(sessionId) }
                }
                return
            }
            let hurried = await pause(sessionId, delay(attempt))
            attempt = hurried ? 0 : attempt + 1
        }
    }

    /// What an answer means for the chunk and its session. Not for one that
    /// says "not now" (`upload`, `finalPass`).
    private func take(_ result: AttemptResult, _ sessionId: String, _ index: Int) {
        switch result {
        case .stored(let answer):
            confirm(sessionId, index, answer)
        case .retry, .silent, .giveUp:
            mark(sessionId, index, .failed)
        case .giveUpAll:
            mark(sessionId, index, .failed)
            halted.insert(sessionId)
        case .signedOut:
            // Still pending: it goes when the account signs in again.
            halted.insert(sessionId)
            onUnauthorized?()
        case .fatal(let message):
            mark(sessionId, index, .fatal)
            // Of an earlier stretch: the recording that runs now goes on.
            guard manifests[sessionId]?.isDead == true else { return }
            fatalMessages[sessionId] = message
            signs.end(sessionId)
            onFatal?(sessionId, message)
        case .refused(let message):
            mark(sessionId, index, .failed)
            halted.insert(sessionId)
            sayRefusal(sessionId, message)
        case .limit(let message):
            reachedLimit(sessionId, from: index, message)
        case .over(let state, let message):
            mark(sessionId, index, .failed)
            halted.insert(sessionId)
            heard(sessionId, RecordingAnswer(state: state, message: message))
        case .notActive:
            ended.insert(sessionId)
            mark(sessionId, index, .failed)
            halted.insert(sessionId)
        case .discarded:
            log.info("the recording was discarded on this phone; what is left of it here goes")
            forget(sessionId: sessionId)
            _ = onOver?(sessionId, nil)
        }
    }

    /// The server holds this very audio: only now it leaves the phone.
    private func confirm(_ sessionId: String, _ index: Int, _ answer: RecordingAnswer) {
        guard manifests[sessionId]?.chunks[index] != nil else { return }
        if answer.sha256 != nil { serverConfirms = true }
        degraded.remove(sessionId)
        if let place = answer.sessionId, place != sessionId {
            manifests[sessionId]?.chunks[index]?.storedIn = place
            let others = manifests[sessionId]?.movedTo ?? []
            if !others.contains(place) { manifests[sessionId]?.movedTo = others + [place] }
            log.info("chunk \(index) lies in a recording of its own")
        }
        mark(sessionId, index, .stored)
        inMemory[sessionId]?[index] = nil
        try? fileManager.removeItem(at: bodyFile(sessionId, index))
        signs.confirmed(sessionId)
        // The server takes audio again: what got no answer goes now too.
        for waiting in unheard.removeValue(forKey: sessionId) ?? []
        where manifests[sessionId]?.chunks[waiting]?.status == .failed && hasBody(sessionId, waiting) {
            manifests[sessionId]?.chunks[waiting]?.status = .pending
        }
        heard(sessionId, answer)
    }

    /// The recording takes no more: its recorder stops, and says the words.
    /// - Parameter isNew: they were not said yet. Nobody records it, and they
    ///   were: nothing is said.
    private func stop(_ sessionId: String, _ words: String, isNew: Bool = true) {
        if onLimit?(sessionId, words) != true, isNew { onMessage?(sessionId, words) }
    }

    /// Each of the server's sentences once per recording, also after a relaunch.
    /// - Returns: the sentence, when it is still to be said.
    private func unsaid(_ sessionId: String, _ message: String?) -> String? {
        guard let message, let manifest = manifests[sessionId], manifest.said?.contains(message) != true else { return nil }
        manifests[sessionId]?.said = (manifest.said ?? []) + [message]
        return message
    }

    /// The dictation's transcription stream says that another device goes on
    /// with the recording. It brings no sentence.
    func takenOver(_ sessionId: String) {
        heard(sessionId, RecordingAnswer(state: .continuedElsewhere,
                                         message: serverConfirms ? RecordingDevice.takenOverMessage
                                             : Self.continuedKeptMessage))
    }

    /// What the server says the recording is for this phone, with a chunk's
    /// answer or a sign of life's.
    private func heard(_ sessionId: String, _ answer: RecordingAnswer) {
        guard let manifest = manifests[sessionId] else { return }
        let words = unsaid(sessionId, answer.message)
        // Its latest word counts, also that the recording is open for this phone after all.
        if let said = answer.state { manifests[sessionId]?.state = said == .open ? nil : said }
        if words != nil || manifests[sessionId]?.state != manifest.state { persist(sessionId) }
        switch answer.state ?? .open {
        case .full where limitsSaid.insert(sessionId).inserted:
            log.info("the recording takes no more audio")
            stop(sessionId, words ?? Self.longestRecordingMessage, isNew: words != nil)
        case .continuedElsewhere, .ended:
            if let words { overMessages[sessionId] = words }
            if onOver?(sessionId, words) != true, let words { onMessage?(sessionId, words) }
        case .open, .full:
            if let words { onMessage?(sessionId, words) }
        }
    }

    private func sayRefusal(_ sessionId: String, _ message: String) {
        refusals[sessionId] = message
        let recorderSays = onRefusedRecording?(sessionId) == true
        guard refusalsSaid.insert(sessionId).inserted, !recorderSays else { return }
        onRefused?(sessionId, message)
    }

    /// The server refused chunk `index` as past what one recording may hold: it
    /// and every later chunk not stored are `beyond`, and the caller hears it once.
    private func reachedLimit(_ sessionId: String, from index: Int, _ message: String) {
        guard let manifest = manifests[sessionId] else { return }
        for record in manifest.chunks.values where record.index >= index && record.status != .stored {
            manifests[sessionId]?.chunks[record.index]?.status = .beyond
        }
        manifests[sessionId]?.limitFrom = min(manifest.limitFrom ?? index, index)
        let isNew = unsaid(sessionId, message) != nil
        persist(sessionId)
        log.info("chunk \(index) is past the recording's limit; no later chunk is sent before the next launch")
        if limitsSaid.insert(sessionId).inserted { stop(sessionId, message, isNew: isNew) }
    }

    /// Stop: one more attempt for every chunk the server does not have, in
    /// index order, up to the first that gets no answer at all (A.247); if the
    /// init segment still fails, nothing after it is sent.
    private func finalPass(_ sessionId: String) async {
        guard let manifest = manifests[sessionId], !manifest.isDead else { return }
        halted.remove(sessionId)
        let missing = manifest.chunks.values.filter { $0.status == .pending || $0.status == .failed }
            .map(\.index).sorted()
        for index in missing {
            guard !Task.isCancelled, !halted.contains(sessionId), manifests[sessionId]?.isDead == false else { return }
            let status = manifests[sessionId]?.chunks[index]?.status
            guard status == .pending || status == .failed else { continue }
            let isInit = index == manifest.firstIndex
            guard hasBody(sessionId, index) else {
                if isInit { return }
                continue
            }
            let result = await attemptUpload(sessionId, index: index)
            take(result, sessionId, index)
            if case .silent = result { return }
            if isInit, manifests[sessionId]?.chunks[index]?.status == .failed { return }
        }
    }

    // MARK: Released, once all of it is sent

    /// Nobody on this phone records or finishes the session, and the server
    /// holds all of it: it is released, so that it is offered at once and not
    /// only after the server's live window, and forgotten here. So are the
    /// recordings that hold pieces of it. One that another device goes on with,
    /// or that has ended, is only forgotten. Without an answer it stays, for
    /// the next try.
    private func releaseIfSent(_ sessionId: String) {
        guard let manifest = manifests[sessionId], manifest.closed, !manifest.isDead, mayUpload(sessionId),
              workers[sessionId] == nil, releases[sessionId] == nil, !settling.contains(sessionId),
              !isInHand(sessionId), !waits(sessionId) else { return }
        let over = manifest.state?.isOver == true
        let ids = (manifest.movedTo ?? []) + (over ? [] : [sessionId])
        releases[sessionId] = Task { [weak self] in
            var answered = true
            for id in ids where await self?.release(id) != true { answered = false }
            guard let self else { return }
            self.releases[sessionId] = nil
            // Recorded into again meanwhile ("Continue recording"): it stays.
            guard answered, !Task.isCancelled, self.manifests[sessionId]?.closed == true,
                  !self.isInHand(sessionId), !self.waits(sessionId) else { return }
            self.finish(sessionId: sessionId)
        }
    }

    /// Pieces of a recording that lie in recordings of their own: those are
    /// offered at once, also when the recording itself is being finalized.
    private func releaseMoved(_ sessionId: String) {
        guard let moved = manifests[sessionId]?.movedTo, !moved.isEmpty else { return }
        manifests[sessionId]?.movedTo = nil
        persist(sessionId)
        Task { for id in moved { _ = await self.release(id) } }
    }

    private func fallAsleep() {
        signs.fallAsleep(left: manifests.values.filter {
            $0.closed && mayUpload($0.sessionId) && waits($0.sessionId)
        }.map(\.sessionId))
    }

    // MARK: One attempt

    private func attemptUpload(_ sessionId: String, index: Int) async -> AttemptResult {
        guard mayUpload(sessionId) else { return .giveUp }
        identify(sessionId, index)
        guard let manifest = manifests[sessionId], let record = manifest.chunks[index],
              hasBody(sessionId, index) else { return .giveUp }
        manifests[sessionId]?.chunks[index]?.attempts += 1
        let request = makeRequest(manifest.uploadURL, contentType: record.contentType)
        let began = now()
        do {
            let (data, http): (Data, HTTPURLResponse)
            if let body = unwritten(sessionId, index) {
                (data, http) = try await memoryTransport(request, body)
            } else {
                (data, http) = try await transport(request, bodyFile(sessionId, index))
            }
            RecordingLog.shared.note("chunk \(index): the server's answer \(http.statusCode) after "
                                     + "\(Int(now().timeIntervalSince(began) * 1000)) ms")
            return Self.classify(status: http.statusCode, body: data, sha256: record.sha256)
        } catch {
            log.info("chunk \(index) transport error")
            return .silent
        }
    }

    /// The codes for a chunk past what one recording may hold
    /// (backend/routes/drafts.py; web `utils/recordingLimits`): about four
    /// hours (an older server's), its bytes, or one chunk's size. Keyed on the
    /// code, never the words.
    static let limitCodes: Set<String> = ["chunk_index_out_of_range", "recording_too_large", "chunk_too_large"]
    /// The person discarded the recording on this phone.
    static let discardedCode = "session_discarded"
    /// An older server: the signed-in account has no such recording (any more).
    static let sessionNotFoundCode = "session_not_found"
    static let sessionNotActiveCode = "session_not_active"
    /// The server's words at the four-hour bound (backend `LONGEST_RECORDING_TEXT`),
    /// for an answer that carries none (web `LONGEST_RECORDING_MESSAGE`).
    static let longestRecordingMessage = "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved."
    /// For the other bounds' answers without words (web `RECORDING_LIMIT_MESSAGE`).
    static let limitMessage = "This recording is larger than Loore accepts. Everything before this part is saved."
    /// Full storage (the Android app's words).
    static let storageFullMessage = "This phone's storage is full, so recording stopped here. What you recorded so far is being sent to Loore; free up some space so nothing is lost if the app closes."

    /// After the server's words at a refusal, which name only its reason (#755).
    static let keptMessage = "What you recorded is kept on this phone, and Loore tries again later."
    /// Older servers take nothing more of a recording that another device
    /// continued, or that ended elsewhere: what they do not take stays here.
    static let continuedKeptMessage = "This recording was continued in another tab or on another device, so recording stopped here. " + keptMessage
    static let endedKeptMessage = "This recording was ended in another tab or on another device, so recording stopped here. " + keptMessage

    /// Maps an upload answer (map C §2.3; A.247).
    private static func classify(status: Int, body: Data, sha256: String?) -> AttemptResult {
        let answer = RecordingAnswer(body: body)
        switch status {
        case 200..<300:
            // The chunk leaves the phone only when the server names its digest.
            // An answer without one is an older server's, as before; one that is
            // no JSON object is not the server's.
            guard RecordingAnswer.isObject(body) else { return .retry }
            if let held = answer.sha256, let sha256, held.lowercased() != sha256 { return .retry }
            return .stored(answer)
        case 400, 413:
            if let code = answer.code, limitCodes.contains(code) {
                // Past what one recording may hold. Every chunk before it is on
                // the server; no later chunk is taken either.
                return .limit(answer.error
                              ?? (code == "chunk_index_out_of_range" ? longestRecordingMessage : limitMessage))
            }
            if answer.code == "digest_mismatch" { return .retry }
            if answer.code == sessionNotActiveCode { return .notActive }
            if answer.code == "init_parse_failed" {
                return .fatal("Your audio recording could not be processed. Please try recording again. "
                              + "(\(answer.detail ?? "unknown parse error")) " + keptMessage)
            }
            return .giveUp
        case 401:
            return .signedOut
        case 404:
            // Keyed on the code: a 404 without it (a proxy, a route moved) is
            // not the recording being gone.
            if answer.code == discardedCode { return .discarded }
            if answer.code == sessionNotFoundCode { return .over(.ended, endedKeptMessage) }
            return .giveUpAll
        case 409:
            if answer.code == RecordingDevice.takenOverCode { return .over(.continuedElsewhere, continuedKeptMessage) }
            return .retry
        case 403:
            return .giveUpAll
        case 422:
            return .giveUp
        case 402, 429:
            // A recording that held no audio for too long, refused as a new
            // start would be: the usage limit, or the account's open
            // recordings (backend/utils/recording_limits). Retrying now
            // cannot help; the chunk stays on the phone.
            return .refused((answer.message ?? answer.error ?? "Loore can't take this recording right now.")
                            + " " + keptMessage)
        default:
            return .retry
        }
    }

    private func makeRequest(_ url: URL, contentType: String) -> URLRequest {
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 120
        request.setValue(contentType, forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(TimeZone.current.identifier, forHTTPHeaderField: "X-Timezone")
        for (name, value) in cookieHeader(url) { request.setValue(value, forHTTPHeaderField: name) }
        return request
    }

    private func mark(_ sessionId: String, _ index: Int, _ status: ChunkStatus) {
        manifests[sessionId]?.chunks[index]?.status = status
        if status == .stored { refusals[sessionId] = nil }
        persist(sessionId)
    }

    // MARK: Background session

    /// Recreates the background session after a relaunch so its events arrive.
    func reconnectBackgroundSession() {
        guard useBackgroundSession else { return }
        _ = backgroundSession
    }

    /// The app is going to the background: every chunk not yet stored gets a
    /// background copy that finishes even if the app is suspended.
    func handOffPendingToBackground() {
        for (sessionId, manifest) in manifests where mayUpload(sessionId) {
            let holdBack = initMissing(manifest)
            for record in manifest.chunks.values where record.status == .pending {
                // Nothing overtakes the init segment (B1).
                if holdBack && record.index != manifest.firstIndex { continue }
                startBackgroundUpload(sessionId, index: record.index)
            }
        }
    }

    private func startBackgroundUpload(_ sessionId: String, index: Int) {
        guard useBackgroundSession, mayUpload(sessionId) else { return }
        identify(sessionId, index)
        guard let manifest = manifests[sessionId], let record = manifest.chunks[index],
              unwritten(sessionId, index) == nil else { return }
        let file = bodyFile(sessionId, index)
        guard fileManager.fileExists(atPath: file.path) else { return }
        let task = backgroundSession.uploadTask(with: makeRequest(manifest.uploadURL, contentType: record.contentType),
                                                fromFile: file)
        task.taskDescription = "\(sessionId)|\(index)"
        task.resume()
    }

    /// A background copy was answered. Only the server's confirmation counts,
    /// and that the recording was discarded here; any other answer leaves the
    /// chunk to the queue.
    func backgroundTaskFinished(description: String?, status: Int?, body: Data) {
        guard let parts = description?.split(separator: "|"), parts.count == 2,
              let index = Int(parts[1]), let status else { return }
        let sessionId = String(parts[0])
        let restored = manifests[sessionId] == nil
        if restored, let saved = loadManifest(sessionId) {
            manifests[sessionId] = saved
        }
        // Not this account's (or nobody signed in yet): the next sign-in of
        // its account reads it from disk (#763).
        defer { if restored && !mayUpload(sessionId) { dropFromMemory(sessionId) } }
        guard let record = manifests[sessionId]?.chunks[index], record.status != .stored else { return }
        switch Self.classify(status: status, body: body, sha256: record.sha256) {
        case .stored(let answer): confirm(sessionId, index, answer)
        case .discarded: take(.discarded, sessionId, index)
        default: return
        }
        // Chunks held back behind this one (the init segment) can go now.
        if waits(sessionId) { startWorker(sessionId) } else { releaseIfSent(sessionId) }
    }

    // MARK: Files

    private func directory(for sessionId: String) -> URL {
        root.appendingPathComponent(sessionId, isDirectory: true)
    }

    private func bodyFile(_ sessionId: String, _ index: Int) -> URL {
        directory(for: sessionId).appendingPathComponent("chunk_\(index).body")
    }

    /// The chunk's audio is still here, on disk or in memory.
    private func hasBody(_ sessionId: String, _ index: Int) -> Bool {
        inMemory[sessionId]?[index] != nil || fileManager.fileExists(atPath: bodyFile(sessionId, index).path)
    }

    private func holdsBodies(_ dir: URL) -> Bool {
        ((try? fileManager.contentsOfDirectory(atPath: dir.path)) ?? []).contains { $0.hasSuffix(".body") }
    }

    /// A body the storage had no room for: written now if it has, else as it is.
    private func unwritten(_ sessionId: String, _ index: Int) -> Data? {
        guard let body = inMemory[sessionId]?[index] else { return nil }
        do {
            try directory(for: sessionId).createIfNeeded(fileManager)
            try writeFile(body, bodyFile(sessionId, index))
        } catch {
            return body
        }
        inMemory[sessionId]?[index] = nil
        persist(sessionId)
        return nil
    }

    static func digest(of audio: Data) -> String {
        SHA256.hash(data: audio).map { String(format: "%02x", $0) }.joined()
    }

    /// The fields that name a chunk's audio and who recorded it (A.247).
    private static func identity(_ digest: String, of manifest: Manifest) -> [(String, String)] {
        var fields = [("sha256", digest)]
        if manifest.adopted != true, let account = manifest.account {
            fields.append(("recorded_by", String(account)))
        }
        return fields
    }

    /// A chunk an earlier build queued gets them before it is sent: without
    /// them the server has no place for a recording it has forgotten.
    private func identify(_ sessionId: String, _ index: Int) {
        guard let manifest = manifests[sessionId], let record = manifest.chunks[index], record.sha256 == nil,
              let boundary = record.contentType.components(separatedBy: "boundary=").dropFirst().last,
              let body = try? Data(contentsOf: bodyFile(sessionId, index)),
              let start = body.range(of: Data("\r\n\r\n".utf8))?.upperBound,
              let end = body.range(of: Data("\r\n--\(boundary)".utf8), in: start..<body.endIndex)?.lowerBound,
              let close = body.range(of: Data("--\(boundary)--".utf8), options: .backwards)?.lowerBound else { return }
        let digest = Self.digest(of: body[start..<end])
        var named = Data(body[..<close])
        for (name, value) in Self.identity(digest, of: manifest) {
            named.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\n\r\n\(value)\r\n".utf8))
        }
        named.append(Data("--\(boundary)--\r\n".utf8))
        do {
            try writeFile(named, bodyFile(sessionId, index))
        } catch {
            inMemory[sessionId, default: [:]][index] = named
        }
        manifests[sessionId]?.chunks[index]?.sha256 = digest
        persist(sessionId)
    }

    private func persist(_ sessionId: String) {
        guard let manifest = manifests[sessionId] else { return }
        write(manifest)
    }

    private func write(_ manifest: Manifest) {
        let sessionId = manifest.sessionId
        do {
            try directory(for: sessionId).createIfNeeded(fileManager)
            try writeFile(JSONEncoder().encode(manifest),
                          directory(for: sessionId).appendingPathComponent("manifest.json"))
        } catch {
            // The next write tries again.
            log.error("could not persist the upload manifest")
        }
    }

    private func loadManifest(_ sessionId: String) -> Manifest? {
        savedManifest(in: directory(for: sessionId))
    }

    private func savedManifest(in dir: URL) -> Manifest? {
        let file = dir.appendingPathComponent("manifest.json")
        guard let data = try? Data(contentsOf: file),
              var manifest = try? JSONDecoder().decode(Manifest.self, from: data) else { return nil }
        // Written with the storage's last room, and the manifest after it no more.
        for record in records(in: dir, except: Set(manifest.chunks.keys)) { manifest.chunks[record.index] = record }
        return manifest
    }

    /// A folder whose manifest is missing or unreadable (the storage was full
    /// when it was written) but which still holds chunk bodies: a manifest made
    /// from them, every chunk pending, the session closed, its account the one
    /// they name. nil when no body can be read.
    private func rebuiltManifest(in dir: URL, uploadURL: URL? = nil) -> Manifest? {
        guard let url = uploadURL ?? chunkURL(dir.lastPathComponent) else { return nil }
        var manifest = Manifest(sessionId: dir.lastPathComponent, uploadURL: url)
        for record in records(in: dir) { manifest.chunks[record.index] = record }
        guard let first = manifest.chunks.keys.min() else { return nil }
        manifest.firstIndex = first
        manifest.account = accountNamed(in: dir)
        manifest.closed = true
        return manifest
    }

    /// Records for a folder's chunk bodies, from the bodies themselves: each
    /// one's boundary is its first line.
    private func records(in dir: URL, except known: Set<Int> = []) -> [ChunkRecord] {
        bodies(in: dir, except: known).compactMap { index, body in
            guard let end = body.range(of: Data("\r\n".utf8))?.lowerBound else { return nil }
            let line = String(decoding: body[..<end], as: UTF8.self)
            guard line.hasPrefix("--LooreBoundary-") else { return nil }
            return ChunkRecord(index: index, status: .pending,
                               contentType: "multipart/form-data; boundary=\(line.dropFirst(2))",
                               bytes: body.count, sha256: Self.field("sha256", in: body))
        }
    }

    /// The account a folder's pieces were recorded under (`recorded_by`); nil
    /// when they name none, or several.
    private func accountNamed(in dir: URL) -> Int? {
        let named = Set(bodies(in: dir).compactMap { Self.field("recorded_by", in: $0.body) })
        return named.count == 1 ? named.first.flatMap { Int($0) } : nil
    }

    private func bodies(in dir: URL, except known: Set<Int> = []) -> [(index: Int, body: Data)] {
        ((try? fileManager.contentsOfDirectory(atPath: dir.path)) ?? []).compactMap { name in
            guard name.hasPrefix("chunk_"), name.hasSuffix(".body"), let index = Int(name.dropFirst(6).dropLast(5)),
                  !known.contains(index),
                  let body = try? Data(contentsOf: dir.appendingPathComponent(name), options: .mappedIfSafe)
            else { return nil }
            return (index, body)
        }
    }

    /// A field of a chunk's body. The audio is before the fields, so it is
    /// looked for from the end.
    private static func field(_ name: String, in body: Data) -> String? {
        guard let start = body.range(of: Data("name=\"\(name)\"\r\n\r\n".utf8), options: .backwards)?.upperBound,
              let end = body.range(of: Data("\r\n".utf8), in: start..<body.endIndex)?.lowerBound else { return nil }
        return String(decoding: body[start..<end], as: UTF8.self)
    }
}

/// Background `URLSession` delegate: collects each answer, and calls the
/// system's completion handler after a background relaunch.
private final class BackgroundDelegate: NSObject, URLSessionDataDelegate {
    weak var owner: ChunkUploader?
    /// On the main queue, like every call here.
    private var answers: [Int: Data] = [:]

    init(owner: ChunkUploader) {
        self.owner = owner
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        answers[dataTask.taskIdentifier, default: Data()].append(data)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let status = (task.response as? HTTPURLResponse)?.statusCode
        let description = task.taskDescription
        let body = answers.removeValue(forKey: task.taskIdentifier) ?? Data()
        MainActor.assumeIsolated {
            owner?.backgroundTaskFinished(description: description, status: error == nil ? status : nil, body: body)
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        MainActor.assumeIsolated {
            owner?.backgroundCompletionHandler?()
            owner?.backgroundCompletionHandler = nil
        }
    }
}

private extension URL {
    func createIfNeeded(_ fileManager: FileManager) throws {
        if !fileManager.fileExists(atPath: path) {
            try fileManager.createDirectory(at: self, withIntermediateDirectories: true,
                                            attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        }
    }
}
