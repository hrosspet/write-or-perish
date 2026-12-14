import Foundation
import os

/// What a speaker icon plays: a node, a profile, or a saved reference (web `SpeakerIcon`).
enum ListenTarget: Hashable, Sendable {
    case node(Int)
    case profile(Int)
    case item(Int)

    var id: Int {
        switch self {
        case .node(let id), .profile(let id), .item(let id): return id
        }
    }

    var source: ChunkQueuePlayer.Source {
        switch self {
        case .node(let id): return .node(id)
        case .profile(let id): return .profile(id)
        case .item(let id): return .item(id)
        }
    }

    /// The web's per-entity base (`/nodes/<id>`, `/external/items/<id>`, `/profile/<id>`).
    var base: String {
        switch self {
        case .node(let id): return "/api/nodes/\(id)"
        case .item(let id): return "/api/external/items/\(id)"
        case .profile(let id): return "/api/profile/\(id)"
        }
    }

    var ttsStream: String {
        switch self {
        case .node(let id): return APIPath.sseNodeTTS(id)
        case .profile(let id): return APIPath.sseProfileTTS(id)
        case .item(let id): return APIPath.sseItemTTS(id)
        }
    }

    /// "Node 12" / "Reference 12" / "Profile 12" when the content has no heading.
    var fallbackTitle: String {
        switch self {
        case .node(let id): return "Node \(id)"
        case .item(let id): return "Reference \(id)"
        case .profile(let id): return "Profile \(id)"
        }
    }

    /// Web `extractMarkdownHeader`: the first line starting with `#`, without the hashes.
    static func title(from content: String?) -> String? {
        for line in (content ?? "").split(separator: "\n", omittingEmptySubsequences: false) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("#") {
                return trimmed.replacingOccurrences(of: "^#+\\s*", with: "", options: .regularExpression)
                    .trimmingCharacters(in: .whitespaces)
            }
        }
        return nil
    }
}

extension AudioCenter {
    /// Speaker-icon tap (web `SpeakerIcon.handleClick`): the original recording
    /// first (chunked recordings as a queue), else the TTS file with its
    /// chapters; nothing yet and voice mode on → `POST /tts`, then play the
    /// chunks as they stream in. Plays in the global player (the mini-player).
    /// `refusal`: why no new speech may be made for it (`ListenFailure.newSpeechRefusal`);
    /// then only what is stored plays, and the sentence is shown where nothing is.
    func listen(to target: ListenTarget, content: String?, refusal: String? = nil,
                onTtsGenerated: (() -> Void)? = nil) {
        guard let app = appState, loadingSource == nil else { return }
        let title = ListenTarget.title(from: content) ?? target.fallbackTitle
        let cacheKey = ListenCacheKey(target: target, content: content ?? "")
        if let cached = listenCache[cacheKey] {
            player.load(urls: cached.urls, durations: cached.durations, title: title, source: target.source,
                        chapters: cached.chapters)
            announceWaitingChanges(target, spoken: cached.tts)
            return
        }
        setLoading(target.source)
        pendingListenFailure = nil
        listenTask?.cancel()
        listenTask = Task { [weak self] in
            guard let self else { return }
            defer { if self.loadingSource == target.source && !self.player.generatingTTS { self.setLoading(nil) } }
            let api = app.api
            var urls: AudioURLs?
            if let (data, http) = try? await api.data(for: APIRequest(.get, "\(target.base)/audio")), http.statusCode == 200 {
                urls = try? api.decode(AudioURLs.self, from: data)
            }
            guard !Task.isCancelled else { return }

            if case .node = target, urls?.hasAudioChunks == true || (urls?.originalURL == nil && urls?.ttsURL == nil),
               let chunks: AudioChunksResponse = try? await api.get("\(target.base)/audio-chunks"),
               !chunks.chunks.isEmpty {
                if chunks.chunks.contains(where: { ListenFormats.isWebM($0.url) }) {
                    await self.playConvertedRecording(target, title: title, cacheKey: cacheKey)
                    return
                }
                let entry = ListenCacheEntry(urls: chunks.chunks.map(\.url), durations: chunks.chunks.map(\.duration), chapters: [])
                self.listenCache[cacheKey] = entry
                self.player.load(urls: entry.urls, durations: entry.durations, title: title, source: target.source)
                return
            }
            if let original = urls?.originalURL, ListenFormats.isWebM(original) {
                await self.playConvertedRecording(target, title: title, cacheKey: cacheKey)
                return
            }
            if let path = urls?.originalURL ?? urls?.ttsURL {
                // Chapters only for TTS audio (a recording has no sections, #145).
                let spoken = urls?.originalURL == nil
                let chapters = spoken ? await self.fetchChapters(target, singleFile: true) : []
                let entry = ListenCacheEntry(urls: [path], durations: [nil], chapters: chapters, tts: spoken)
                self.listenCache[cacheKey] = entry
                self.player.load(urls: [path], title: title, source: target.source, chapters: chapters)
                self.announceWaitingChanges(target, spoken: spoken)
                return
            }
            // Nothing exists: only voice-mode users may generate TTS.
            guard app.user?.voiceModeEnabled == true else { return }
            // No new speech here (the stored speech is gone, or only part of a run
            // was made): nothing is sent, and the server's reason is said (web
            // `SpeakerIcon`). Parts of an unfinished run are not played on their own.
            if let refusal {
                app.toasts.show(refusal, duration: 6)
                return
            }
            do {
                _ = try await api.data(for: .json(.post, "\(target.base)/tts", nil))
            } catch {
                // A refusal the app could not foresee (another person's account
                // set to None, a setting changed elsewhere): the server's words.
                if let words = ListenFailure.refusalWords(error) {
                    app.toasts.show(words, duration: 6)
                }
                return
            }
            await self.streamGeneratedTTS(target, title: title, cacheKey: cacheKey, onTtsGenerated: onTtsGenerated)
        }
    }

    private func streamGeneratedTTS(_ target: ListenTarget, title: String, cacheKey: ListenCacheKey,
                                    onTtsGenerated: (() -> Void)?) async {
        guard let app = appState else { return }
        var received = Set<Int>()
        var first = true
        var lastSection: Int?
        player.generatingTTS = true
        defer {
            if player.source == target.source || first { player.generatingTTS = false }
            setLoading(nil)
        }
        do {
            for try await message in app.sse.subscribe(path: target.ttsStream) {
                guard !Task.isCancelled else { return }
                guard case .event(let event) = message else { continue }
                switch TTSStreamEvent(event) {
                case .chunkReady(let chunk):
                    guard received.insert(chunk.chunkIndex).inserted else { continue }
                    if first {
                        first = false
                        setLoading(nil)
                        lastSection = chunk.sectionIndex
                        player.load(urls: [chunk.audioURL], durations: [chunk.duration], title: title, source: target.source)
                        player.generatingTTS = true
                        Task { self.player.setChapters(await self.fetchChapters(target, singleFile: false)) }
                    } else if player.source == target.source {
                        player.append(url: chunk.audioURL, duration: chunk.duration)
                        if let section = chunk.sectionIndex, section != lastSection {
                            lastSection = section
                            Task { self.player.setChapters(await self.fetchChapters(target, singleFile: false)) }
                        }
                    }
                case .allComplete(let complete):
                    if player.source == target.source {
                        // The queue waits for the announcement before it may end.
                        if case .node(let id) = target { await appendApprovalAnnouncement(nodeId: id) }
                        player.generatingTTS = false
                        player.setChapters(await fetchChapters(target, singleFile: false))
                    }
                    if let url = complete.ttsURL {
                        listenCache[cacheKey] = ListenCacheEntry(urls: [url], durations: [nil],
                                                                 chapters: await fetchChapters(target, singleFile: true),
                                                                 tts: true)
                    }
                    onTtsGenerated?()
                    return
                case .error:
                    reportListenFailure(target, anythingArrived: !first)
                    return
                default:
                    continue
                }
            }
        } catch {
            log.info("listen-aloud stream ended with an error")
            guard !Task.isCancelled else { return }
            reportListenFailure(target, anythingArrived: !first)
        }
    }

    /// Web `SpeakerIcon` (#519): nothing arrived → the error sound and a toast now;
    /// part arrived → after that audio has played (`finishedQueue`), and only if it
    /// is still this entry's audio.
    private func reportListenFailure(_ target: ListenTarget, anythingArrived: Bool) {
        if anythingArrived {
            if player.source == target.source { pendingListenFailure = target.source }
        } else {
            announceListenFailure(ListenFailure.nothingArrivedMessage)
        }
    }

    private func announceListenFailure(_ message: String) {
        playErrorSound()
        _ = appState?.toasts.show(message, duration: 6)
    }

    /// The queue ended (`onFinished`). Returns true when it announced a failed read-aloud,
    /// so the caller keeps the audio session until the sound has played.
    func finishedQueue() -> Bool {
        defer { pendingListenFailure = nil }
        guard let pending = pendingListenFailure, pending == player.source else { return false }
        announceListenFailure(ListenFailure.partialMessage)
        return true
    }

    /// A WebM/Opus recording (desktop Chrome), which AVFoundation cannot decode:
    /// the server's merged MP3 (`audio-download?format=mp3`, design §9.3), fetched
    /// once to a temporary file (the endpoint runs ffmpeg per request). M14.
    private func playConvertedRecording(_ target: ListenTarget, title: String, cacheKey: ListenCacheKey) async {
        guard case .node(let id) = target, let api = appState?.api else { return }
        do {
            let file = try await AudioDownloader.fetch("\(APIPath.nodeAudioDownload(id))?format=mp3",
                                                       to: "node-\(id)-recording.mp3", api: api)
            guard !Task.isCancelled else { return }
            let entry = ListenCacheEntry(urls: [file.absoluteString], durations: [nil], chapters: [])
            listenCache[cacheKey] = entry
            player.load(urls: entry.urls, title: title, source: target.source)
        } catch {
            guard !Task.isCancelled else { return }
            log.error("no playable copy of a WebM recording")
            appState?.toasts.show(ListenFormats.convertedRecordingMessage(for: error), duration: 6)
        }
    }

    /// `GET …/tts-chapters` (nodes, saved references and profiles; empty unless > 1 section).
    private func fetchChapters(_ target: ListenTarget, singleFile: Bool) async -> [QueueChapter] {
        guard let api = appState?.api,
              let answer: TTSChaptersResponse = try? await api.get("\(target.base)/tts-chapters") else { return [] }
        return answer.chapters.map {
            QueueChapter(title: $0.title, chunkIndex: singleFile ? nil : $0.chunkIndex, startTime: $0.startTime)
        }
    }

    /// A reply's spoken audio was loaded: while one of its changes waits for
    /// approval, the announcement joins the end (2026-11-12). Not for a
    /// recording, and nothing at all for anything but a node.
    private func announceWaitingChanges(_ target: ListenTarget, spoken: Bool) {
        guard spoken, case .node(let id) = target else { return }
        Task { [weak self] in await self?.appendApprovalAnnouncement(nodeId: id) }
    }

    /// Whether a speaker icon for `target` shows as playing (accent colour).
    func isPlaying(_ target: ListenTarget) -> Bool {
        player.source == target.source && player.isPlaying
    }

    func isLoading(_ target: ListenTarget) -> Bool {
        loadingSource == target.source
    }
}

/// The failed read-aloud messages (same words as the web's `SpeakerIcon`).
enum ListenFailure {
    static let nothingArrivedMessage = "Loore couldn't read this aloud. Tap the speaker to try again."
    static let partialMessage = "Loore couldn't read the rest aloud. Tap the speaker to try again from the start."
    /// The server's refusal of new speech while the account's Default AI usage is
    /// None (`SPEECH_REFUSED_ACCOUNT_MESSAGE`, web `ACCOUNT_SPEECH_REFUSED_TEXT`).
    static let accountRefusedMessage = "Your Default AI usage is set to None, so no speech can be generated. "
        + "You can change it in Account settings."
    static let referenceRefusedMessage = accountRefusedMessage
    /// The refusal for an entry, a reply or a profile version whose own AI usage is
    /// None (`SPEECH_REFUSED_MESSAGE`, web `ROW_SPEECH_REFUSED_TEXT`).
    static let rowRefusedMessage = "AI usage is set to none here, so no speech can be generated."

    /// Why new speech for `target` is refused before it is asked for (the server's
    /// `speech_allowed`), or nil: the entry's, reply's or profile version's own AI
    /// usage is None (a saved reference has none of its own), or the account's
    /// Default AI usage is. Unknown values (nil) are left to the server.
    static func newSpeechRefusal(_ target: ListenTarget, aiUsage: AIUsage?, accountAIUsage: AIUsage?) -> String? {
        if case .item = target {
            // No AI usage of its own: only the account's decides.
        } else if let aiUsage, !aiUsage.allowsAI {
            return rowRefusedMessage
        }
        if let accountAIUsage, !accountAIUsage.allowsAI { return accountRefusedMessage }
        return nil
    }

    /// The server's words of a 403 to `POST …/tts`, or nil.
    static func refusalWords(_ error: Error) -> String? {
        guard let apiError = error as? APIError, case .server(403, _) = apiError else { return nil }
        return apiError.serverMessage
    }
}

/// Recordings made in desktop Chrome are WebM/Opus, which AVFoundation cannot
/// decode (map C §10.7).
enum ListenFormats {
    static let webMMessage = "This recording is in WebM/Opus, which the app can't play."

    /// The toast when the server's MP3 of a WebM recording could not be
    /// fetched: the server's words for a refusal that carries a code (429
    /// `download_busy`: another download is being prepared), else
    /// `webMMessage`.
    static func convertedRecordingMessage(for error: Error) -> String {
        if let apiError = error as? APIError, apiError.code != nil,
           let words = apiError.serverMessage {
            return words
        }
        return webMMessage
    }

    static func isWebM(_ url: String) -> Bool {
        let path = (url.split(separator: "?").first.map(String.init) ?? url).lowercased()
        return path.hasSuffix(".webm") || path.hasSuffix(".webm.enc")
    }
}

struct ListenCacheKey: Hashable {
    var target: ListenTarget
    var content: String
}

struct ListenCacheEntry {
    var urls: [String]
    var durations: [Double?]
    var chapters: [QueueChapter]
    /// Spoken (TTS) audio, which may get the approval announcement after it.
    var tts = false
}

/// Download a node's audio (web `DownloadAudioIcon`): the original recording,
/// else the merged recording as MP3 (`audio-download?format=mp3`), else the TTS.
/// Returns a temporary file named like the web's download, for the share sheet.
enum AudioDownloader {
    enum Failure: Error { case nothingToDownload }

    @MainActor
    static func download(nodeId: Int, api: APIClient) async throws -> URL {
        let (data, http) = try await api.data(for: APIRequest(.get, APIPath.nodeAudio(nodeId)))
        guard http.statusCode == 200 else { throw Failure.nothingToDownload }
        let urls = try api.decode(AudioURLs.self, from: data)
        if let original = urls.originalURL {
            let ext = fileExtension(original, fallback: "webm")
            return try await fetch(original, to: "node-\(nodeId)-recording.\(ext)", api: api)
        }
        if urls.hasAudioChunks,
           let file = try? await fetch("\(APIPath.nodeAudioDownload(nodeId))?format=mp3",
                                       to: "node-\(nodeId)-recording.mp3", api: api) {
            return file
        }
        if let tts = urls.ttsURL {
            return try await fetch(tts, to: "node-\(nodeId)-tts.mp3", api: api)
        }
        throw Failure.nothingToDownload
    }

    /// Web: `original_url.split('.').pop().replace(/\.enc$/, '')`.
    static func fileExtension(_ url: String, fallback: String) -> String {
        let path = url.split(separator: "?").first.map(String.init) ?? url
        let trimmed = path.hasSuffix(".enc") ? String(path.dropLast(4)) : path
        let ext = (trimmed as NSString).pathExtension
        return ext.isEmpty ? fallback : ext
    }

    /// Downloads to `tmp/<uuid>/<name>` (swept at launch and sign-out).
    @MainActor
    static func fetch(_ path: String, to name: String, api: APIClient) async throws -> URL {
        var relative = path
        if path.hasPrefix("http"), let url = URL(string: path) {
            relative = url.path + (url.query.map { "?" + $0 } ?? "")
        }
        var r = APIRequest(.get, relative)
        r.accept = "*/*"
        r.timeout = 300
        let (tmp, _) = try await api.download(r)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dest = dir.appendingPathComponent(name)
        try FileManager.default.moveItem(at: tmp, to: dest)
        return dest
    }
}
