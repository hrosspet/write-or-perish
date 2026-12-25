import AVFoundation
import Network
import Observation
import UIKit
import os

/// Why a call has not started (the web's `problem`).
struct CallProblem: Error, Equatable {
    var text: String
    /// AI usage is None on this account: "Account settings".
    var isAccountSettings = false
}

/// What a call needs of the phone's audio session (`AudioSessionController`).
/// A seam, as `CallPhoneNetwork`: the tests drive the controller without a phone.
@MainActor
protocol CallAudio: AnyObject {
    var microphone: AVAudioApplication.recordPermission { get }
    func askForMicrophone() async -> Bool
    func activateForCall() throws
    func reactivateForCall(on place: CallPlace) throws
    func deactivateCall()
    func apply(_ place: CallPlace)
    func currentCallPlace() -> CallPlace
    func callPlaces() -> [CallPlace]
}

extension AudioSessionController: CallAudio {
    var microphone: AVAudioApplication.recordPermission { Self.recordPermission }
    func askForMicrophone() async -> Bool { await Self.requestRecordPermission() }
}

/// The live call of the app (`docs/LIVE-CALL.md`, "iPhone"): what the web's
/// `useCall` and `CallPage` do, and what only a phone has: its audio session,
/// places for the sound, phone calls, the lock screen, another network.
@MainActor
@Observable
final class CallController {
    enum Phase: Equatable { case before, starting, live, ending, over }

    static let unreachableText = "Loore can't be reached. Check your connection, then start the call again."
    static let microphoneOffText = "Microphone access is off for Loore. "
        + "Turn it on in Settings → Loore → Microphone, then start the call again."
    static let noMicrophoneText = "Loore can't use the microphone right now. Try again in a moment."
    static let recordingText = "A recording is still running. Stop it, then start the call."
    /// The microphone brings nothing (the web's words).
    static let microphoneLostText = "Loore can't hear you: the microphone was disconnected, or another app is "
        + "using it. The call goes on when it is back."
    /// A phone call or another app has the sound: "Continue" is on the screen.
    static let heldText = "Loore can't hear you: a phone call or another app has the microphone. "
        + "Press Continue to go on."

    private static let explainedKey = "loore_call_explained"
    /// A press is for the page it leads to, not for a visit minutes later (the web's).
    private static let pressLasts = 5.0
    // INTRODUCED HEURISTIC (Android's): iOS may say that a phone call is over a moment
    // before it gives the sound back. So often it is tried, and so far apart (ms).
    private static let freeTries = 10
    private static let freeAgain = 500.0

    private(set) var phase: Phase = .before
    private(set) var picture: CallPicture?
    private(set) var problem: CallProblem?
    private(set) var over: CallOutcome?
    /// The thread the call goes on in, and where to go from here.
    private(set) var nodeId: Int?
    /// Another app has the sound (a phone call): the call waits.
    private(set) var isHeld = false
    private(set) var place: CallPlace = .speaker
    private(set) var places: [CallPlace] = [.speaker, .phone]
    private(set) var wave: CallWave?

    /// A call begins, is on, or ends.
    var isOn: Bool { [.starting, .live, .ending].contains(phase) }
    /// The call is on, or its screen shows words that are nowhere else.
    var needsItsScreen: Bool { isOn || over?.unsaved != nil }
    /// The sign-in ended with the call: leaving its screen leads to the sign-in.
    var isSignedOut: Bool { signOutWaits != nil }
    /// iOS asks whether Loore may use the microphone.
    private(set) var asksForMicrophone = false
    /// The microphone and the loudspeaker are the call's.
    var hasSound: Bool { sound != nil }

    @ObservationIgnored weak var app: AppState?
    /// A voice turn or a dictation is being recorded.
    @ObservationIgnored var isRecording: () -> Bool = { false }
    /// Other sound stops; and the call is over, in the thread that ends at a node.
    @ObservationIgnored var willStart: () -> Void = {}
    @ObservationIgnored var didEnd: (_ node: Int?) -> Void = { _ in }

    @ObservationIgnored private let audio: CallAudio
    @ObservationIgnored private let api: () -> APIClient
    /// Debug builds: files instead of the microphone and the loudspeaker.
    @ObservationIgnored private let debugFolder: URL?
    @ObservationIgnored private let time: CallTime
    @ObservationIgnored private let makeNetwork: @MainActor (APIClient) -> CallPhoneNetwork
    @ObservationIgnored private let makePhoneSound: @MainActor (CallTime) -> CallSound
    @ObservationIgnored private let log = Logger(subsystem: "org.loore.app", category: "call")
    @ObservationIgnored private let liveActivity = CallLiveActivity()
    @ObservationIgnored private var lastWords = CallBackgroundTime()

    @ObservationIgnored private var session: CallSession?
    /// Calls whose screen is gone while their last words are on the way.
    @ObservationIgnored private var leaving: [(session: CallSession, network: CallPhoneNetwork?)] = []
    @ObservationIgnored private var sound: CallSound?
    @ObservationIgnored private var network: CallPhoneNetwork?
    /// Counted up with every start and every end: what an old start still brings is ignored.
    @ObservationIgnored private var attempt = 0
    @ObservationIgnored private var pressedAt: Date?
    /// When another app took the sound, and what ends the call after too long.
    @ObservationIgnored private var heldSince: Double?
    @ObservationIgnored private var heldTooLong: CallTimer?
    /// The next try to take the sound back, and iOS's time for it with the phone locked.
    @ObservationIgnored private var goingOn: CallTimer?
    @ObservationIgnored private let timeToGoOn = CallBackgroundTime()
    @ObservationIgnored private var pathMonitor: NWPathMonitor?
    @ObservationIgnored private var wasOnline = true
    @ObservationIgnored private var interfaceWas: NWInterface.InterfaceType?
    /// The server refused the sign-in while words of the call were on the screen only.
    private var signOutWaits: APIEvent?
    @ObservationIgnored private var observers: [NSObjectProtocol] = []

    init(audio: CallAudio, api: @escaping () -> APIClient, debugFolder: URL?, time: CallTime? = nil,
         makeNetwork: @escaping @MainActor (APIClient) -> CallPhoneNetwork = { LiveCallNetwork(api: $0) },
         makeSound: @escaping @MainActor (CallTime) -> CallSound = { PhoneCallSound(time: $0) }) {
        self.audio = audio
        self.api = api
        self.time = time ?? RealCallTime()
        self.makeNetwork = makeNetwork
        makePhoneSound = makeSound
        self.debugFolder = debugFolder
        CallActivityCommands.handler = { [weak self] in await self?.run($0) }
        // No queue: iOS ends the app as soon as the observer returns.
        observers.append(NotificationCenter.default.addObserver(
            forName: UIApplication.willTerminateNotification, object: nil, queue: nil
        ) { [weak self] _ in MainActor.assumeIsolated { self?.appCloses() } })
        #if DEBUG
        if debugFolder != nil { listenForDebugInterruptions() }
        #endif
    }

    /// At launch: a Live Activity a killed app's call left behind.
    func endLeftoverActivity() { liveActivity.endLeftovers() }

    // MARK: The screen

    /// "Start a call" was pressed: the call's screen that opens now starts it.
    func press() { pressedAt = Date() }

    func appeared(nodeId: Int?) {
        guard !isOn else { return }
        phase = .before
        problem = nil
        over = nil
        self.nodeId = nodeId
        let isPressed = pressedAt.map { Date().timeIntervalSince($0) < Self.pressLasts } ?? false
        pressedAt = nil
        // The first time, and after a link, a call is explained and waits for its button.
        if isPressed, UserDefaults.standard.bool(forKey: Self.explainedKey) { start() }
    }

    /// The screen is gone: the call ends here, and what was said last goes out.
    func closed() {
        attempt += 1
        let wasOn = isOn || session != nil
        if let session {
            askForTime()
            leaving.append((session, network))
            session.leave()
        }
        letGo()
        phase = .before
        over = nil
        if wasOn { didEnd(nodeId) }
        if let event = signOutWaits {
            signOutWaits = nil
            app?.handle(event)
        }
    }

    func start() {
        guard !isOn, session == nil else { return }
        problem = nil
        over = nil
        picture = nil
        phase = .before
        guard !isRecording() else {
            problem = CallProblem(text: Self.recordingText)
            return
        }
        attempt += 1
        phase = .starting
        let attempt = attempt
        Task { await self.begin(attempt) }
    }

    func mute(_ on: Bool) {
        session?.mute(on)
        sound?.mute(on)
    }

    func end() { session?.end() }

    func choose(_ place: CallPlace) {
        guard debugFolder == nil else { self.place = place; return }
        audio.apply(place)
        lookAtPlaces()
    }

    /// Leaves the call's screen for the thread, or for the screen before it.
    func openThread(_ node: Int?) {
        guard let router = app?.router, let tab = AppTab.allCases.first(where: {
            if case .call? = router.path(for: $0).last { return true }
            return false
        }) else { return }
        let before = Array(router.path(for: tab).dropLast())
        router.setPath(before + (node.map { [.thread(id: $0, awaitLLM: nil)] } ?? []), for: tab)
    }

    // MARK: Starting

    private func fail(_ attempt: Int, _ problem: CallProblem) {
        guard attempt == self.attempt else { return }
        letGo()
        phase = .before
        self.problem = problem
    }

    private func begin(_ attempt: Int) async {
        // First the microphone: every start uses one of the few transcription
        // secrets an account gets in an hour.
        if debugFolder == nil, audio.microphone != .granted {
            asksForMicrophone = audio.microphone == .undetermined
            let isAllowed = asksForMicrophone ? await audio.askForMicrophone() : false
            asksForMicrophone = false
            guard attempt == self.attempt else { return }
            guard isAllowed else { return fail(attempt, CallProblem(text: Self.microphoneOffText)) }
        }
        willStart()
        let mixer = CallMixer()
        do {
            if debugFolder == nil { try audio.activateForCall() }
            let sound = makeSound()
            self.sound = sound
            lookAtPlaces()
            try sound.start(mixer)
        } catch {
            log.info("call: no microphone")
            return fail(attempt, CallProblem(text: Self.noMicrophoneText))
        }
        let answer = await askServer()
        guard attempt == self.attempt, let sound else { return }
        switch answer {
        case .failure(let problem): fail(attempt, problem)
        case .success(let started): goLive(started, sound, mixer)
        }
    }

    private func makeSound() -> CallSound {
        #if DEBUG
        if let debugFolder { return FileCallSound(folder: debugFolder, time: time) }
        #endif
        return makePhoneSound(time)
    }

    private func askServer() async -> Result<CallStart, CallProblem> {
        let body: [String: JSONValue] = nodeId.map { ["node_id": .from($0)] } ?? [:]
        let network = makeNetwork(api())
        self.network = network
        switch await network.ask(CallPath.start, body) {
        case .success(let body):
            guard let started = CallStart(body) else { return .failure(CallProblem(text: Self.unreachableText)) }
            return .success(started)
        case .failure(let failure):
            return .failure(CallProblem(text: failure.text ?? Self.unreachableText,
                                        isAccountSettings: failure.body["code"]?.stringValue == VoiceAIBlock.code))
        }
    }

    private func goLive(_ started: CallStart, _ sound: CallSound, _ mixer: CallMixer) {
        guard let network else { return }
        // A call that was left may still report: it is told by its number.
        let number = attempt
        let isNow = { [weak self] in self?.attempt == number }
        let lastWords = CallBackgroundTime()
        self.lastWords = lastWords
        let queue = CallRecordingQueue(network: network, time: time)
        let player = CallPlayer(time: time, mixer: mixer) { url, done in
            Task { done(await network.loadSound(url)) }
        }
        let timing = CallTiming(time: time) { [weak self] in self?.report($0, $1) }
        let session = CallSession(time: time, network: network, queue: queue, player: player, timing: timing,
                                  started: started, nodeId: nodeId, onView: { [weak self] in if isNow() { self?.show($0) } },
                                  onOver: { [weak self] in if isNow() { self?.ended($0) } })
        self.session = session
        wave = session.wave
        // From the press on End the microphone is off, also while the last words
        // are still on their way.
        session.onDeaf = { [weak self] in
            guard isNow() else { return }
            self?.askForTime()
            self?.closeSound()
        }
        session.onSettled = { [weak self, weak session] in
            lastWords.end(when: queue)
            self?.leaving.removeAll { $0.session === session }
        }
        sound.onFrame = { [weak session] in session?.frame($0) }
        sound.onLost = { [weak self, weak session] in
            session?.microphoneLost(blocked: self?.isHeld == true ? Self.heldText : nil)
        }
        sound.onBack = { [weak session] in session?.microphoneBack() }
        phase = .live
        UserDefaults.standard.set(true, forKey: Self.explainedKey)
        UIApplication.shared.isIdleTimerDisabled = true
        // It rang while the call began, or the microphone has brought nothing yet.
        if isHeld || sound.isLost { session.microphoneLost(blocked: isHeld ? Self.heldText : nil) }
        liveActivity.start(activityState())
        watchNetwork()
    }

    // MARK: What the call says

    private func show(_ view: CallPicture) {
        guard session != nil || phase == .starting, phase != .over else { return }
        picture = view
        if let node = view.node { saved(node) }
        if session != nil { phase = view.state == .ending || view.state == .ended ? .ending : .live }
        liveActivity.sync(activityState())
    }

    /// The newest message of this call: something of the person's is saved (the web's
    /// `onEntry`), so Home no longer asks the first question.
    private func saved(_ node: Int) {
        nodeId = node
        app?.markHasOwnEntries()
    }

    private func ended(_ outcome: CallOutcome) {
        if let node = outcome.node { saved(node) }
        over = outcome
        phase = .over
        liveActivity.end()
        // The words said last are tried on, and stand on the screen meanwhile.
        if outcome.trying { return }
        letGo()
        didEnd(nodeId)
        if outcome.reason == .person, outcome.unsaved == nil { openThread(nodeId) }
    }

    // MARK: Letting go

    private func closeSound() {
        guard let sound else { return }
        self.sound = nil
        notHeld()
        UIDevice.current.isProximityMonitoringEnabled = false
        UIApplication.shared.isIdleTimerDisabled = false
        sound.stop { [weak self] in
            // Another call may have begun meanwhile.
            guard let self, self.sound == nil, self.debugFolder == nil else { return }
            self.audio.deactivateCall()
        }
    }

    private func letGo() {
        liveActivity.end()
        pathMonitor?.cancel()
        pathMonitor = nil
        closeSound()
        session = nil
        network = nil
        wave = nil
    }

    /// Without a microphone iOS lets a locked phone's app sleep at once: time is
    /// asked for until the last words and recordings are sent.
    private func askForTime() { lastWords.begin() }

    /// iOS closes the app (swiped away) with a call on, or one that was just left.
    private func appCloses() {
        for call in leaving {
            call.network?.appCloses = true
            call.session.closeNow()
        }
        if let session {
            network?.appCloses = true
            session.closeNow()
        }
        liveActivity.endNow()
        letGo()
    }

    // MARK: Signing out

    /// Signed out: nothing more can be sent for this account.
    func signedOut() {
        attempt += 1
        session?.drop()
        leaving.forEach { $0.session.drop() }
        letGo()
        phase = .before
        picture = nil
        problem = nil
        over = nil
        nodeId = nil
        signOutWaits = nil
    }

    /// The server no longer takes the sign-in. The words said last are nowhere but
    /// here: the call ends by its own next answer and shows them, and the app
    /// signs out when the page is left.
    func waitsWithSignOut(_ event: APIEvent) -> Bool {
        guard session != nil || (phase == .over && over?.unsaved != nil) else { return false }
        signOutWaits = event
        return true
    }

    // MARK: Interruptions and places (from the audio session)

    func interruptionBegan() {
        stopGoingOn() // taken again meanwhile
        guard let sound, !isHeld else { return }
        isHeld = true
        heldSince = time.now
        heldTooLong = time.after(CallRules.nobodySpoke) { [weak self] in self?.endIfHeldTooLong() }
        sound.hold()
        liveActivity.sync(activityState())
    }

    func interruptionEnded(shouldResume: Bool) {
        if shouldResume || UIApplication.shared.applicationState == .active { goOnWhenGiven(Self.freeTries) }
    }

    private func goOnWhenGiven(_ tries: Int) {
        if goOn() || !isHeld || tries <= 1 { return stopGoingOn() }
        timeToGoOn.begin()
        goingOn = time.after(Self.freeAgain) { [weak self] in self?.goOnWhenGiven(tries - 1) }
    }

    private func stopGoingOn() {
        goingOn?.cancel()
        goingOn = nil
        timeToGoOn.end()
    }

    /// Three minutes without a word end a call, also when Loore was in the middle of
    /// its answer: after an hour on the phone nobody expects it to go on aloud.
    @discardableResult
    private func endIfHeldTooLong() -> Bool {
        guard isHeld, let session, let heldSince, time.now - heldSince >= CallRules.nobodySpoke else { return false }
        session.end(.quiet)
        return true
    }

    private func notHeld() {
        isHeld = false
        heldSince = nil
        heldTooLong?.cancel()
        heldTooLong = nil
        stopGoingOn()
    }

    /// Back in the app: the end of an interruption is not always told, and iOS
    /// gives a card on the lock screen only to an app in front.
    func appBecameActive() {
        if phase == .live { liveActivity.start(activityState()) }
        goOn()
    }

    /// "Continue", and by itself where iOS allows it. While the other app still
    /// has the sound it can't, and the call waits on.
    @discardableResult
    func goOn() -> Bool {
        // First of all: the app may have slept, and no timer came.
        guard isHeld, let sound, !endIfHeldTooLong() else { return false }
        do {
            if debugFolder == nil { try audio.reactivateForCall(on: place) }
            try sound.goOn()
            notHeld()
        } catch {
            log.info("call: the sound is still taken")
        }
        lookAtPlaces()
        liveActivity.sync(activityState())
        return !isHeld
    }

    /// iOS started its sound services anew: everything has to be made again.
    func mediaServicesReset() {
        interruptionBegan()
        goOn()
    }

    func routeChanged(_ reason: AVAudioSession.RouteChangeReason, from old: AudioRoute, to new: AudioRoute) {
        guard hasSound, !isHeld else { return }
        // Not after a change the person made, nor one of the call's own session: `place`
        // is where the call was until now.
        if reason == .oldDeviceUnavailable, place.kind == .headset, CallPlace.current(new) == .speaker {
            audio.apply(.phone)
        } else if reason == .newDeviceAvailable, CallPlace.current(new).kind != .headset,
                  let headset = audio.callPlaces().first(where: { $0.kind == .headset }) {
            audio.apply(headset)
        }
        lookAtPlaces()
    }

    private func lookAtPlaces() {
        guard debugFolder == nil else { return }
        if !isHeld { place = audio.currentCallPlace() }
        places = audio.callPlaces()
        // At the ear the screen goes dark.
        UIDevice.current.isProximityMonitoringEnabled = hasSound && place.kind == .phone
    }

    // MARK: The lock screen

    private func run(_ command: CallActivityCommand) async {
        guard session != nil else { return liveActivity.endLeftovers() }
        switch command {
        case .mute:
            mute(!(picture?.muted ?? false))
            await liveActivity.isShown()
        case .continue_:
            goOn()
            await liveActivity.isShown()
        case .end:
            end()
            // The app may sleep once this returns: it waits for the last words.
            await lastWords.wait()
        }
    }

    private func activityState() -> CallActivityAttributes.ContentState {
        guard let picture else { return .init(phase: .connecting) }
        let phase: CallActivityAttributes.ContentState.Phase
        switch picture.state {
        case _ where isHeld: phase = .held
        case .listening, .muted: phase = .listening
        case .thinking: phase = .thinking
        case .speaking: phase = .speaking
        case .reconnecting: phase = .reconnecting
        case .noMicrophone: phase = .noMicrophone
        case .ending, .ended: phase = .ending
        }
        return .init(phase: phase, muted: picture.muted)
    }

    // MARK: The network

    /// From Wi-Fi to the mobile network in the middle of a call.
    private func watchNetwork() {
        wasOnline = true
        interfaceWas = nil
        let monitor = NWPathMonitor()
        monitor.pathUpdateHandler = { [weak self] path in
            Task { @MainActor in self?.pathChanged(path) }
        }
        monitor.start(queue: DispatchQueue(label: "org.loore.app.call-network"))
        pathMonitor = monitor
    }

    private func pathChanged(_ path: NWPath) {
        guard let session else { return }
        let isOnline = path.status == .satisfied
        let interface = path.availableInterfaces.first?.type
        if isOnline, !wasOnline {
            session.networkBack()
        } else if !isOnline, wasOnline {
            session.networkLost()
        } else if isOnline, let interface, let interfaceWas, interface != interfaceWas {
            session.networkChanged()
        }
        wasOnline = isOnline
        if let interface { interfaceWas = interface }
    }

    private func report(_ replyId: Int, _ marks: [String: Double]) {
        let api = api()
        Task { await LiveCallNetwork.reportTiming(api, replyId, marks) }
    }

    #if DEBUG
    /// With files for sound there is no audio session, so a phone call is played
    /// by two notifications (`simctl spawn <id> notifyutil -p org.loore.debug.call.hold`).
    private func listenForDebugInterruptions() {
        let center = CFNotificationCenterGetDarwinNotifyCenter()
        for name in ["hold", "over", "release", "headset"] {
            CFNotificationCenterAddObserver(center, Unmanaged.passUnretained(self).toOpaque(), { _, observer, name, _, _ in
                guard let observer, let name = name?.rawValue as String? else { return }
                let call = Unmanaged<CallController>.fromOpaque(observer).takeUnretainedValue()
                Task { @MainActor in
                    switch name.split(separator: ".").last {
                    case "hold": call.interruptionBegan()
                    case "over": call.interruptionEnded(shouldResume: true)
                    case "headset":
                        let headset = CallPlace(kind: .headset, name: "Ines’s AirPods", uid: "debug")
                        call.places = [headset, .phone, .speaker]
                        call.place = headset
                    default: break
                    }
                }
            }, "org.loore.debug.call.\(name)" as CFString, nil, .deliverImmediately)
        }
    }
    #endif
}

/// Time from iOS to finish something with the phone locked (about half a minute).
@MainActor
final class CallBackgroundTime {
    private var task = UIBackgroundTaskIdentifier.invalid
    private var waiting: [CheckedContinuation<Void, Never>] = []

    func begin() {
        guard task == .invalid else { return }
        task = UIApplication.shared.beginBackgroundTask(withName: "loore.call") {
            MainActor.assumeIsolated { self.end() }
        }
    }

    /// When the recordings are sent, too. The queue holds it until then: iOS closes an
    /// app that doesn't give its time back.
    func end(when queue: CallRecordingQueue) {
        if queue.isEmpty { return end() }
        queue.onEmpty = { self.end() }
    }

    /// Until everything is sent, or iOS gives no more time.
    func wait() async {
        guard task != .invalid else { return }
        await withCheckedContinuation { waiting.append($0) }
    }

    func end() {
        waiting.forEach { $0.resume() }
        waiting = []
        guard task != .invalid else { return }
        UIApplication.shared.endBackgroundTask(task)
        task = .invalid
    }
}
