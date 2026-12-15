import Foundation
import Observation
import os

/// The artifact list behind the ArtifactsNav bubbles (web `ArtifactsNav`'s
/// module cache): shown at once on every visit, refreshed in the background
/// and after `artifactsChanged` (`loore_artifacts_changed`).
@MainActor
@Observable
final class ArtifactsStore {
    private(set) var artifacts: [ArtifactDoc] = []
    /// The user's deleted kinds that were not made again (#603).
    private(set) var deletedKinds: [String] = []
    /// True once a fetch succeeded (the Artifacts page waits for it).
    private(set) var loaded = false
    private var inFlight: Task<Void, Never>?
    /// Bumped by every delete, so a list fetched before it is not applied.
    private var deletes = 0

    static let deleteFailedMessage = "Could not delete the artifact."

    /// `GET /api/artifacts/`. Errors keep the cached list (Profile and Todo still show).
    func refresh(api: APIClient) async {
        if let inFlight { await inFlight.value; return }
        let task = Task {
            // A delete that lands while the list is on its way may still be in
            // it: fetch once more rather than bring the bubble back.
            for _ in 0..<2 {
                let deletesBefore = deletes
                let editsBefore = localEdits
                do {
                    let list: ArtifactList = try await api.get(APIPath.artifacts)
                    if deletes != deletesBefore { continue }
                    artifacts = keepingLocalEdits(list.artifacts, since: editsBefore)
                    deletedKinds = list.deletedKinds
                    loaded = true
                } catch {
                    Logger(subsystem: "org.loore.app", category: "artifacts").info("artifact list load failed")
                }
                return
            }
        }
        inFlight = task
        await task.value
        inFlight = nil
    }

    func artifact(_ kind: String) -> ArtifactDoc? {
        artifacts.first { $0.kind == kind }
    }

    /// The user deleted `kind` and has not made it again: a link to it says so.
    func isDeleted(_ kind: String) -> Bool {
        deletedKinds.contains(kind) && artifact(kind) == nil
    }

    enum DeleteResult: Equatable {
        case deleted
        /// Nothing was deleted; the text is for a toast.
        case failed(String)
    }

    /// `DELETE /api/artifacts/<kind>`. A 404 saying the kind was already deleted
    /// (from another device) counts as done. The list is left as it is: the
    /// caller removes the bubble with `markDeleted`, in the same update as the
    /// next selection.
    func delete(_ kind: String, api: APIClient) async -> DeleteResult {
        do {
            let _: EmptyResponse = try await api.delete(APIPath.artifact(kind))
            return .deleted
        } catch let error as APIError {
            if error.isNotFound, error.body?.extra["deleted"]?.boolValue == true { return .deleted }
            return .failed(error.userMessage(fallback: Self.deleteFailedMessage))
        } catch {
            return .failed(Self.deleteFailedMessage)
        }
    }

    /// Drops `kind` from the list and remembers it as deleted.
    func markDeleted(_ kind: String) {
        deletes += 1
        artifacts.removeAll { $0.kind == kind }
        if !deletedKinds.contains(kind) { deletedKinds.append(kind) }
    }

    func reset() {
        artifacts = []
        deletedKinds = []
        loaded = false
        checklistEdits = [:]
        localEdits = [:]
    }

    // MARK: Checklists

    /// What the page says when a tick or the row "+" was refused because the
    /// artifact changed elsewhere (#795: the AI wrote a version, another
    /// device ticked a box). The page fetches the list again when the artifact
    /// is opened again (web `NEWER_ARTIFACT_MESSAGE`, which says to reload).
    static let newerArtifactMessage =
        "There's a newer version of this artifact, so your change wasn't saved. Leave this artifact and open it again before continuing."

    /// Ticks and the row "+" per kind (web ArtifactsPage `useChecklistEdits`):
    /// shown at once, saved one after the other, each only over the text the
    /// page shows (#795).
    @ObservationIgnored private var checklistEdits: [String: ContentEditQueue] = [:]

    /// A tick on the line `line` names in artifact `kind`: which of the lines
    /// with that text was tapped, so equal lines are not ticked together.
    func toggleCheckbox(_ kind: String, _ line: MarkdownEdits.LineRef, checked: Bool,
                        api: APIClient, notify: @escaping (String) -> Void) {
        applyChecklistEdit(kind, { MarkdownEdits.toggleCheckbox($0, line, currentChecked: checked) },
                           api: api, notify: notify) { "Couldn't save change — reverted (\($0))" }
    }

    /// The row "+" in artifact `kind`: a new item below the line `line` names
    /// (and below that line's sub-items), as on an entry.
    func insertTask(_ kind: String, after line: MarkdownEdits.LineRef, _ newText: String,
                    api: APIClient, notify: @escaping (String) -> Void) {
        applyChecklistEdit(kind, {
            MarkdownEdits.insertItemAfter($0, afterItemText: line.key, newText: newText,
                                          occurrence: line.occurrence, count: line.count)
        }, api: api, notify: notify) { "Couldn't add task — reverted (\($0))" }
    }

    /// Resolves once every queued tick and "+" of `kind` was saved (tests).
    func checklistSettled(_ kind: String) async {
        await checklistEdits[kind]?.settled()
    }

    /// `PATCH /api/artifacts/<kind>` with the edited text and the text it was
    /// made on (`base_content`). The server edits the user's own latest
    /// version in place, or starts a new version when the AI (or a revert)
    /// wrote the latest one or a session pinned it. The answer's row (id,
    /// author, date) replaces the listed one; the text stays the one on the
    /// page, so a slow answer can't undo a later tap.
    private func applyChecklistEdit(_ kind: String, _ edit: @escaping (String) -> String,
                                    api: APIClient, notify: @escaping (String) -> Void,
                                    failure: @escaping (String) -> String) {
        let queue = checklistEdits[kind] ?? ContentEditQueue()
        checklistEdits[kind] = queue
        queue.apply(edit, to: ContentEditQueue.Target(
            onScreen: { [weak self] in self?.artifact(kind)?.content },
            show: { [weak self] in self?.setContent(kind, $0) },
            save: { [weak self] content, base in
                let answer: ArtifactSaveResponse = try await api.patch(APIPath.artifact(kind), json: .object([
                    "content": .string(content),
                    "base_content": .string(base),
                ]))
                self?.adoptSavedRow(answer.artifact)
            },
            notify: notify,
            newerMessage: Self.newerArtifactMessage
        ), failure: failure)
    }

    /// Per kind, bumped by every change a tick or "+" makes to the listed row
    /// (its text shown or undone, the saved version's row adopted).
    @ObservationIgnored private var localEdits: [String: Int] = [:]

    private func setContent(_ kind: String, _ content: String) {
        guard let index = artifacts.firstIndex(where: { $0.kind == kind }) else { return }
        artifacts[index].content = content
        localEdits[kind, default: 0] += 1
    }

    private func adoptSavedRow(_ saved: ArtifactDoc) {
        guard let index = artifacts.firstIndex(where: { $0.kind == saved.kind }) else { return }
        artifacts[index].rowId = saved.rowId
        artifacts[index].generatedBy = saved.generatedBy
        artifacts[index].createdAt = saved.createdAt
        localEdits[saved.kind, default: 0] += 1
    }

    /// The fetched list, except for a kind ticked or added to on this device
    /// after the list was requested, or with a save still on its way: the
    /// server may have read the list before that save, so its row would put
    /// the older text back on the page, and the next tap, made on that text,
    /// would be refused as made on an older version (review of #858). Such a
    /// kind keeps the text and version row the page shows; its title,
    /// description and the rest come from the list. The next refresh with no
    /// tap in between takes the server's row again.
    private func keepingLocalEdits(_ fetched: [ArtifactDoc], since before: [String: Int]) -> [ArtifactDoc] {
        fetched.map { row in
            let tapped = localEdits[row.kind] != before[row.kind] || checklistEdits[row.kind]?.isSaving == true
            guard tapped, let shown = artifact(row.kind), shown.exists else { return row }
            var kept = row
            kept.content = shown.content
            kept.rowId = shown.rowId
            kept.generatedBy = shown.generatedBy
            kept.createdAt = shown.createdAt
            return kept
        }
    }
}

/// App-wide watcher for profile generation (web `ProfileGenerationWatcher`,
/// map E §10). Polls `/api/export/profile-progress` while a build runs (60 s
/// for the batch pipeline, 5 s for the synchronous task, no duration cap,
/// stops after 10 consecutive errors), publishes progress for the Profile page
/// and toasts the outcome. It also follows a pre-fill load's final merge that
/// goes on after the person was let in (#731, `profile_merge_pending`, source
/// "merge"): its version gets the usual "updated" toast; an end without one
/// (`unchanged`) says nothing.
@MainActor
@Observable
final class ProfileGenerationWatcher {
    /// What the Profile page renders (`loore_profile_progress` detail).
    struct Progress: Equatable {
        var running: Bool
        var status: String
        var progress: Double
        var message: String
        var source: String?
        var latestProfileId: Int?
    }

    enum Outcome: String, Equatable { case completed, failed, stalled }

    static let batchInterval: TimeInterval = 60
    static let syncInterval: TimeInterval = 5
    static let maxConsecutiveErrors = 10

    private(set) var active = false
    /// The latest broadcast (`loore_profile_progress`); nil until the first one.
    private(set) var progress: Progress?
    /// Bumped on every `loore_profile_done`.
    private(set) var doneCount = 0

    private var source: String?
    private var syncTaskId: String?
    /// The late merge last seen running (#731); once it ends, the endpoint says
    /// from this id whether it saved a version.
    private(set) var mergeId: Int?
    /// nil = never saw it running (`undefined` on the web); .some(nil) = running with no profile yet.
    private var startVersion: Int??
    /// A batch or sync build was seen running during this watch: a late merge
    /// that then ends without a version does not hide its outcome.
    private var sawBuild = false
    private var batchPendingHint = false
    private var loop: Task<Void, Never>?

    /// Side effects, wired by `AppState`.
    var showToast: (String, TimeInterval) -> Void = { _, _ in }
    /// Clears `profile_generation_task_id` / `profile_batch_pending` /
    /// `profile_merge_pending` in the cached user.
    var clearUserFlags: () -> Void = {}
    /// One poll, with the sync task and the late merge last seen running.
    var fetch: (_ taskId: String?, _ mergeId: Int?) async throws -> ProfileProgress = { _, _ in
        throw CancellationError()
    }

    /// The poll's query: `task_id` and `merge_id` when known (web: the endpoint string).
    nonisolated static func query(taskId: String?, mergeId: Int?) -> [URLQueryItem] {
        var items: [URLQueryItem] = []
        if let taskId { items.append(URLQueryItem(name: "task_id", value: taskId)) }
        if let mergeId { items.append(URLQueryItem(name: "merge_id", value: String(mergeId))) }
        return items
    }

    /// The user payload says a build is running (web: `user` effect).
    func userLoaded(_ user: CurrentUser) {
        guard user.profileGenerationTaskId != nil || user.profileBatchPending || user.profileMergePending else {
            return
        }
        batchPendingHint = user.profileBatchPending
        start()
    }

    /// `loore_profile_started` (fired natively after an import returns a profile task).
    func start() {
        guard !active else { return }
        active = true
        loop?.cancel()
        loop = Task { [weak self] in await self?.run() }
    }

    func stop() {
        loop?.cancel()
        loop = nil
        active = false
        source = nil
        syncTaskId = nil
        mergeId = nil
        startVersion = nil
        sawBuild = false
        progress = nil
    }

    private var interval: TimeInterval {
        (source ?? (batchPendingHint ? "batch" : "sync")) == "batch" ? Self.batchInterval : Self.syncInterval
    }

    private func run() async {
        var errors = 0
        var lastStatus: String?
        while active && !Task.isCancelled {
            do {
                let data = try await fetch(syncTaskId, mergeId)
                guard !Task.isCancelled, active else { return }
                errors = 0
                lastStatus = data.status
                handle(data)
                guard active else { return }
            } catch {
                if Task.isCancelled || (error as? APIError)?.isCancelled == true { return }
                errors += 1
                if errors >= Self.maxConsecutiveErrors {
                    if lastStatus != "failed" { gaveUp() }
                    return
                }
            }
            await Poller.sleep(interval, wake: .foreground)
        }
    }

    /// One poll answer (the web's data effect). Returns the terminal outcome, if any.
    @discardableResult
    func handle(_ data: ProfileProgress) -> Outcome? {
        guard active else { return nil }
        if data.running {
            source = data.source
            if data.source == "batch" || data.source == "sync" { sawBuild = true }
            if data.source == "sync", let task = data.taskId, task != syncTaskId { syncTaskId = task }
            if data.source == "merge", let merge = data.mergeId, merge != mergeId { mergeId = merge }
            if startVersion == nil { startVersion = .some(data.latestProfile?.id) }
            progress = Progress(running: true, status: data.status, progress: data.progress, message: data.message,
                                source: data.source, latestProfileId: data.latestProfile?.id)
            return nil
        }
        let sawRunning = startVersion != nil
        let newVersion = sawRunning && data.latestProfile?.id != startVersion!
        // `unchanged`: the late merge ended without a version. A build seen during
        // this watch keeps its own outcome (read as `idle`, as when no merge ran);
        // with none, nothing is said.
        let status = data.status == "unchanged" && sawBuild ? "idle" : data.status
        var outcome: Outcome?
        if status == "unchanged" {
            // The person keeps the profile they have.
            outcome = nil
        } else if status == "failed" {
            outcome = .failed
        } else if status == "stalled" || (status == "idle" && sawRunning && data.batchStepFailed) {
            outcome = .stalled
        } else if status == "completed" || (status == "idle" && newVersion) {
            outcome = .completed
        } else if status == "idle" && sawRunning {
            outcome = .stalled
        }
        reset()
        if let outcome {
            progress = Progress(running: false, status: outcome.rawValue, progress: 0, message: "")
        }
        doneCount += 1
        switch outcome {
        case .completed: showToast("Your profile has been updated ✓", 6)
        case .failed: showToast("Profile generation failed", 3)
        case .stalled: showToast("Profile generation stopped before finishing — it will be retried in the background", 3)
        case nil: break
        }
        return outcome
    }

    /// Polling gave up on errors: stop quietly (no toast), still signal done.
    func gaveUp() {
        guard active else { return }
        reset()
        doneCount += 1
    }

    private func reset() {
        active = false
        source = nil
        syncTaskId = nil
        mergeId = nil
        startVersion = nil
        sawBuild = false
        batchPendingHint = false
        clearUserFlags()
    }
}
