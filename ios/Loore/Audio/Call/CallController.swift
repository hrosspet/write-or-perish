import AVFoundation
import Network
import Observation
import UIKit
import os

/// Why a call has not started (the web's `problem`): shown once, on the page
/// that explains a call or refused the start.
struct CallProblem: Error, Equatable {
    var text: String
    /// "Account settings": AI usage is "None" on this account.
    var isAccountSettings = false
}

/// A live call, end to end (`docs/LIVE-CALL.md`, "iPhone"): the counterpart of
/// the web's `useCall` and `Call` component together, since this app has no
/// component unmount to end a call by itself — the screen going away does it
/// explicitly (`screenClosed`).
@MainActor
@Observable
final class CallController {
    enum Phase: Equatable { case before, starting, live, ending, over }

    static let unreachableText = "Loore can't be reached. Check your connection, then start the call again."
    static let microphoneBlockedText =
        "Loore can't hear you: the microphone was disconnected, or another app is using it. "
        + "The call goes on when it is back."
    private static let explainedKey = "loore_call_explained"

    private(set) var phase: Phase = .before
    private(set) var picture: CallPicture?
    private(set) var problem: CallProblem?
    private(set) var over: CallOutcome?
    /// The thread the call goes on in, or would.
    private(set) var nodeId: Int?
    /// The first time only: a call is explained before "Start the call".
    private(set) var needsExplaining: Bool
    /// The microphone was taken by a phone call or another app.
    private(set) var isHeld = false
    private(set) var place: CallPlace = .speaker
    private(set) var places: [CallPlace] = [.speaker, .phone]
    private(set) var wave: CallWave?

    @ObservationIgnored weak var app: AppState?
    @ObservationIgnored private let audio: AudioSessionController
    @ObservationIgnored private let api: () -> APIClient
    @ObservationIgnored private let debugFolder: URL?
    @ObservationIgnored private let log = Logger(subsystem: "org.loore.app", category: "call")
    @ObservationIgnored private let liveActivity = CallLiveActivity()

    @ObservationIgnored private var session: CallSession?
    @ObservationIgnored private var sound: CallSound?
    @ObservationIgnored private var recordingQueue: CallRecordingQueue?
    @ObservationIgnored private var pathMonitor: NWPathMonitor?
    @ObservationIgnored private var wasOnline = true
    @ObservationIgnored private var interfaceWas: NWInterface.InterfaceType?
    @ObservationIgnored private let time: CallTime = RealCallTime()
    /// The screen that opened this call: its disappearance ends an unfinished
    /// one, the way leaving the web's page does.
    @ObservationIgnored private var screenIsShowing = false

    init(audio: AudioSessionController, api: @escaping () -> APIClient, debugFolder: URL?) {
        self.audio = audio
        self.api = api
        self.debugFolder = debugFolder
        needsExplaining = !UserDefaults.standard.bool(forKey: Self.explainedKey)
        CallActivityCommands.handler = { [weak self] command in await self?.runCommand(command) }
    }

    /// At launch: a Live Activity a killed app's call left behind.
    func endLeftoverActivity() { liveActivity.endLeftovers() }

    /// Sign-out: nothing more can be sent on this account's behalf.
    func signedOut() {
        session = nil
        tearDown()
        phase = .before
        problem = nil
        over = nil
        nodeId = nil
    }

    // MARK: What a screen does

    func appeared(nodeId: Int?) {
        screenIsShowing = true
        if phase == .over { // an earlier, finished call: this is a new visit
            phase = .before
            problem = nil
            over = nil
        }
        self.nodeId = nodeId
        if phase == .before, !needsExplaining {
            // Come from "Start a call": the press was the start.
            start(nodeId: nodeId)
        }
    }

    /// The screen is gone: an unfinished call ends the way leaving the web's
    /// page does. Its last words still go out.
    func screenClosed() {
        screenIsShowing = false
        guard phase == .starting || phase == .live || phase == .ending else { return }
        session?.closeNow()
        tearDown()
        phase = .before
    }

    func start(nodeId: Int?) {
        guard phase == .before || phase == .over else { return }
        self.nodeId = nodeId
        problem = nil
        over = nil
        picture = nil
        guard NetworkStatus.shared.isOnline else {
            problem = CallProblem(text: Self.unreachableText)
            return
        }
        if app?.spendCapped == true {
            app?.notifySpendBlocked()
            problem = CallProblem(text: SpendCap.toastMessage(.record))
            return
        }
        if app?.subscriptionRequired == true {
            app?.notifySubscriptionRequired()
            return
        }
        phase = .starting
        Task { await self.runStart() }
    }

    func mute(_ on: Bool) { session?.mute(on) }
    func end() { session?.end() }

    func choosePlace(_ place: CallPlace) {
        audio.chooseCallPlace(place)
        self.place = place
        UIDevice.current.isProximityMonitoringEnabled = place.kind == .phone
    }

    // MARK: Audio session events (`AudioCenter` forwards them while a call is on)

    func systemInterruptionBegan() {
        guard phase == .live || phase == .ending else { return }
        isHeld = true
        sound?.hold()
    }

    func systemInterruptionEnded(shouldResume: Bool) {
        guard isHeld else { return }
        isHeld = false
        guard shouldResume else { return }
        do {
            try audio.reactivateForCall()
            try sound?.goOn()
        } catch {
            log.info("call: could not go on after an interruption")
        }
    }

    func routeChanged() {
        guard phase == .live || phase == .ending else { return }
        place = audio.currentCallPlace()
        places = audio.callPlaces()
    }

    /// The app is about to close with a call on: its last words still go out.
    func appClosing() {
        guard phase == .live || phase == .ending else { return }
        session?.closeNow()
    }

    // MARK: The Live Activity

    private func runCommand(_ command: CallActivityCommand) async {
        switch command {
        case .mute: mute(!(picture?.muted ?? false))
        case .end: end()
        case .continue_:
            guard isHeld else { return }
            isHeld = false
            do {
                try audio.reactivateForCall()
                try sound?.goOn()
            } catch {
                log.info("call: could not continue from the lock screen")
                isHeld = true
            }
        }
    }

    private func activityState() -> CallActivityAttributes.ContentState {
        guard let picture else { return .init(phase: .connecting) }
        let phase: CallActivityAttributes.ContentState.Phase
        if isHeld || picture.blocked != nil {
            phase = .noMicrophone
        } else {
            switch picture.state {
            case .listening, .muted: phase = .listening
            case .thinking: phase = .thinking
            case .speaking: phase = .speaking
            case .reconnecting: phase = .reconnecting
            case .noMicrophone: phase = .noMicrophone
            case .ending, .ended: phase = .ending
            }
        }
        return .init(phase: phase, muted: picture.muted)
    }

    // MARK: Starting

    private func runStart() async {
        if debugFolder == nil {
            var granted = AudioSessionController.recordPermission == .granted
            if !granted, AudioSessionController.recordPermission == .undetermined {
                granted = await AudioSessionController.requestRecordPermission()
            }
            guard phase == .starting else { return }
            guard granted else {
                phase = .before
                problem = CallProblem(text: "Microphone access is off for Loore. "
                    + "Turn it on in Settings → Loore → Microphone, then start the call again.")
                return
            }
        }
        do {
            if debugFolder == nil { try audio.activateForCall() }
        } catch {
            phase = .before
            problem = CallProblem(text: "Loore can't use the microphone right now. Try again.")
            return
        }
        let mixer = CallMixer()
        let callSound: CallSound
        #if DEBUG
        if let debugFolder {
            callSound = FileCallSound(folder: debugFolder, time: time)
        } else {
            callSound = PhoneCallSound(time: time)
        }
        #else
        callSound = PhoneCallSound(time: time)
        #endif
        sound = callSound
        async let network: Result<CallStart, CallProblem> = startOnServer(nodeId: nodeId)
        do {
            try callSound.start(mixer)
        } catch {
            sound = nil
            if debugFolder == nil { audio.deactivateCall() }
            phase = .before
            problem = CallProblem(text: "Loore can't use the microphone right now. Try again.")
            return
        }
        guard phase == .starting else { callSound.stop(); return } // left meanwhile
        switch await network {
        case .failure(let refusal):
            callSound.stop()
            sound = nil
            if debugFolder == nil { audio.deactivateCall() }
            phase = .before
            problem = refusal
        case .success(let started):
            beginSession(started, sound: callSound, mixer: mixer)
        }
    }

    private func startOnServer(nodeId: Int?) async -> Result<CallStart, CallProblem> {
        let body: [String: JSONValue] = nodeId.map { ["node_id": .from($0)] } ?? [:]
        do {
            let (data, http) = try await api().answer(for: .json(.post, CallPath.start, .object(body)))
            if (200..<300).contains(http.statusCode) {
                guard let decoded = try? JSONDecoder().decode([String: JSONValue].self, from: data),
                      let started = CallStart(decoded) else {
                    return .failure(CallProblem(text: Self.unreachableText))
                }
                return .success(started)
            }
            let body = (try? JSONDecoder().decode([String: JSONValue].self, from: data)) ?? [:]
            let failure = CallFailure(status: http.statusCode, body: body)
            if body["code"]?.stringValue == AIUsageNone.code {
                return .failure(CallProblem(text: "AI replies are off for your account. Turn them on in Account to start a call.",
                                            isAccountSettings: true))
            }
            return .failure(CallProblem(text: failure.text ?? Self.unreachableText))
        } catch {
            return .failure(CallProblem(text: Self.unreachableText))
        }
    }

    private func beginSession(_ started: CallStart, sound: CallSound, mixer: CallMixer) {
        guard phase == .starting else { sound.stop(); return }
        let network = LiveCallNetwork(api: api())
        let queue = CallRecordingQueue(network: network, time: time)
        recordingQueue = queue
        let player = CallPlayer(time: time, mixer: mixer) { url, done in
            Task { done(await network.loadSound(url)) }
        }
        let timing = CallTiming(time: time) { [weak self] replyId, marks in
            self?.sendTiming(replyId, marks)
        }
        let session = CallSession(time: time, network: network, queue: queue, player: player, timing: timing,
                                  started: started, nodeId: nodeId, onView: { [weak self] in self?.take($0) },
                                  onOver: { [weak self] in self?.tookOver($0) })
        self.session = session
        wave = session.wave
        sound.onFrame = { [weak session] samples in session?.frame(samples) }
        sound.onLost = { [weak session] in session?.microphoneLost(blocked: Self.microphoneBlockedText) }
        sound.onBack = { [weak session] in session?.microphoneBack() }
        phase = .live
        needsExplaining = false
        UserDefaults.standard.set(true, forKey: Self.explainedKey)
        UIApplication.shared.isIdleTimerDisabled = true
        place = audio.currentCallPlace()
        places = audio.callPlaces()
        liveActivity.start(activityState())
        startWatchingNetwork()
    }

    private func sendTiming(_ replyId: Int, _ marks: [String: Double]) {
        Task {
            guard let api = app?.api else { return }
            var best: (rtt: Double, offset: Double)?
            for _ in 0..<3 {
                let t0 = Date().timeIntervalSince1970 * 1000
                guard let server: Double = try? await api.get(APIPath.voiceTimingClock, poll: true) else { return }
                let t1 = Date().timeIntervalSince1970 * 1000
                let rtt = t1 - t0
                if best == nil || rtt < best!.rtt { best = (rtt, server * 1000 - (t0 + t1) / 2) }
            }
            guard let best else { return }
            let body: JSONValue = .object([
                "node_id": .from(replyId), "marks": .object(marks.mapValues { .number($0) }),
                "offset_ms": .number(best.offset), "rtt_ms": .number(best.rtt),
            ])
            _ = try? await api.data(for: .json(.post, APIPath.voiceTiming, body))
        }
    }

    // MARK: What the engine says

    private func take(_ view: CallPicture) {
        picture = view
        if let node = view.node { nodeId = node }
        phase = view.state == .ending || view.state == .ended ? .ending : .live
        liveActivity.sync(activityState())
    }

    private func tookOver(_ outcome: CallOutcome) {
        if let node = outcome.node { nodeId = node }
        over = outcome
        guard outcome.unsaved == nil || !outcome.trying else { return } // still trying: stay on "ending"
        phase = .over
        liveActivity.end()
        stopWatchingNetwork()
        releaseHardware()
        if outcome.reason == .person, outcome.unsaved == nil, let app, let node = nodeId {
            app.router.replaceTop(with: .thread(id: node, awaitLLM: nil))
        }
    }

    private func releaseHardware() {
        sound?.stop()
        sound = nil
        session = nil
        wave = nil
        UIApplication.shared.isIdleTimerDisabled = false
        UIDevice.current.isProximityMonitoringEnabled = false
        if debugFolder == nil { audio.deactivateCall() }
    }

    private func tearDown() {
        liveActivity.end()
        stopWatchingNetwork()
        releaseHardware()
    }

    // MARK: The network path (Wi-Fi ⇄ mobile mid-call)

    private func startWatchingNetwork() {
        wasOnline = true
        interfaceWas = nil
        let monitor = NWPathMonitor()
        monitor.pathUpdateHandler = { [weak self] path in
            Task { @MainActor in self?.pathChanged(path) }
        }
        monitor.start(queue: DispatchQueue(label: "org.loore.app.call-network"))
        pathMonitor = monitor
    }

    private func stopWatchingNetwork() {
        pathMonitor?.cancel()
        pathMonitor = nil
    }

    private func pathChanged(_ path: NWPath) {
        guard session != nil else { return }
        let online = path.status == .satisfied
        let interface = path.availableInterfaces.first?.type
        if online && !wasOnline { session?.networkBack() } else if !online && wasOnline {
            session?.networkLost()
        } else if online, let interface, let before = interfaceWas, interface != before {
            session?.networkChanged()
        }
        wasOnline = online
        if let interface { interfaceWas = interface }
    }
}

/// The server's code for an account without AI replies. (`APIError.notApproved`
/// covers accounts not let in at all; this one only turns off AI usage.)
enum AIUsageNone {
    static let code = "ai_usage_none"
}
