import AVFoundation
import Network
import Observation
import UIKit
import os

/// What a call needs of the phone's audio session (`AudioSessionController`).
/// A seam, as `CallPhoneNetwork`: the tests drive the controller without a phone.
@MainActor
protocol CallAudio: AnyObject {
    var microphone: AVAudioApplication.recordPermission { get }
    func activateForCall() throws
    func reactivateForCall(on place: CallPlace) throws
    /// The ordinary recording's session, for a recording that is running.
    func callToRecording() throws
    /// The microphone is off: the session stays active, for what the turn plays next.
    func callToPlayback()
    func apply(_ place: CallPlace)
    func currentCallPlace() -> CallPlace
    func callPlaces() -> [CallPlace]
}

extension AudioSessionController: CallAudio {
    var microphone: AVAudioApplication.recordPermission { Self.recordPermission }
}

/// The live conversation of a recording (`docs/LIVE-CALL.md`, "iPhone"; the web's
/// `useLiveCall`), and what only a phone has: its audio session, places for the
/// sound, phone calls, another network, the app's end. The press on Record starts
/// it together with the usual recording (`VoiceTurnController`), which takes its
/// sound from here (`CallMicrophone`) and goes on when the conversation does not.
@MainActor
@Observable
final class CallController: VoiceLive {
    enum Phase: Equatable { case starting, live, stopping }

    /// The microphone brings nothing (the web's words).
    nonisolated static let microphoneLostText = "Loore can't hear you: the microphone was disconnected, or another app is "
        + "using it. The conversation goes on when it is back."
    /// A phone call or another app has the sound: "Continue" is on the screen.
    static let heldText = "Loore can't hear you: a phone call or another app has the microphone. "
        + "Press Continue to go on."

    // INTRODUCED HEURISTIC (Android's): iOS may say that a phone call is over a moment
    // before it gives the sound back. So often it is tried, and so far apart (ms).
    private static let freeTries = 10
    private static let freeAgain = 500.0

    /// nil: nothing is live.
    private(set) var phase: Phase?
    /// Why the recording goes on without the conversation: refused (it did not
    /// start), untilStop (the person asked Loore only to listen), limit, lost, hidden
    /// (on the phone: another app had the sound for too long).
    private(set) var alone: CallPlainReason?
    private(set) var picture: CallPicture?
    private(set) var isMuted = false
    /// Another app has the sound (a phone call): the conversation waits.
    private(set) var isHeld = false
    private(set) var place: CallPlace = .speaker
    private(set) var places: [CallPlace] = [.speaker, .phone]
    private(set) var wave: CallWave?

    var isOn: Bool { phase != nil }
    /// The microphone and the loudspeaker are in use here, also for a recording that
    /// goes on alone.
    var hasSound: Bool { sound != nil && !isOrdinary }
    /// The conversation's sound brought nothing, and the ordinary recording's microphone
    /// has taken its place: everything is as in any recording then.
    @ObservationIgnored private var isOrdinary = false
    /// So often in a row. INTRODUCED HEURISTIC: after two the recordings of this start of
    /// the app begin with the ordinary microphone, so that no first words are lost.
    @ObservationIgnored private var gaveUp = 0
    /// What the microphone brought between the press on Record and `open`.
    @ObservationIgnored private var early: [CallHeard] = []
    /// Stop came before `open`: the microphone is off since then.
    @ObservationIgnored private var hasStoppedEarly = false
    @ObservationIgnored private let timeToOpen = CallBackgroundTime()

    /// Every recording of this account is a live conversation.
    @ObservationIgnored var isOffered: () -> Bool = { false }
    /// Other sound stops.
    @ObservationIgnored var willStart: () -> Void = {}
    @ObservationIgnored var onNode: ((Int) -> Void)?
    @ObservationIgnored var onOver: ((CallOutcome) -> Void)?
    @ObservationIgnored var onLeft: (() -> Void)?
    @ObservationIgnored var onMicrophoneFailed: (() -> Void)?
    @ObservationIgnored var onChange: (() -> Void)?

    @ObservationIgnored private let audio: CallAudio
    @ObservationIgnored private let api: () -> APIClient
    /// Debug builds: files instead of the microphone and the loudspeaker.
    @ObservationIgnored private let debugFolder: URL?
    @ObservationIgnored private let time: CallTime
    @ObservationIgnored private let makeNetwork: @MainActor (APIClient) -> CallPhoneNetwork
    @ObservationIgnored private let makePhoneSound: @MainActor (CallTime) -> CallSound
    @ObservationIgnored private let makeMicrophone: @MainActor () -> PCMSource
    @ObservationIgnored private let log = Logger(subsystem: "org.loore.app", category: "call")
    /// Of this sign-in. The next one gets its own: what an older request still brings
    /// goes where nobody looks any more.
    @ObservationIgnored private var secrets = CallSecretKept()

    /// Between the press and the first sound of the recording.
    private struct Pressed {
        var network: CallPhoneNetwork
        var server: CallServer
        var mixer: CallMixer
        var starting: CallLater<CallStarting>
    }
    @ObservationIgnored private var pressed: Pressed?
    /// Changes when nobody waits for the last press's conversation any more.
    @ObservationIgnored private var press = 0
    @ObservationIgnored private var session: CallSession?
    /// Every conversation that still has something to send, the one that is on included.
    @ObservationIgnored private var unsettled: [(session: CallSession, network: CallPhoneNetwork)] = []
    /// They send the entries' recordings, also when the conversation is over and settled.
    @ObservationIgnored private var queues: [CallRecordingQueue] = []
    @ObservationIgnored private var sound: CallSound?
    /// Its microphone is off, and Loore's voice fades out.
    @ObservationIgnored private var fading: CallSound?
    /// Where the person wants the sound, for the rest of this visit to Voice.
    @ObservationIgnored private var chosen: CallPlace?
    /// When another app took the sound, and what follows after too long.
    @ObservationIgnored private var heldSince: Double?
    @ObservationIgnored private var heldTooLong: CallTimer?
    /// The next try to take the sound back, and iOS's time for it with the phone locked.
    @ObservationIgnored private var goingOn: CallTimer?
    @ObservationIgnored private let timeToGoOn = CallBackgroundTime()
    @ObservationIgnored private var pathMonitor: NWPathMonitor?
    @ObservationIgnored private var wasOnline = true
    @ObservationIgnored private var interfaceWas: NWInterface.InterfaceType?
    @ObservationIgnored private var observers: [NSObjectProtocol] = []

    init(audio: CallAudio, api: @escaping () -> APIClient, debugFolder: URL?, time: CallTime? = nil,
         makeNetwork: @escaping @MainActor (APIClient) -> CallPhoneNetwork = { LiveCallNetwork(api: $0) },
         makeSound: @escaping @MainActor (CallTime) -> CallSound = { PhoneCallSound(time: $0) },
         makeMicrophone: @escaping @MainActor () -> PCMSource = { MicrophoneSource() }) {
        self.audio = audio
        self.api = api
        self.time = time ?? RealCallTime()
        self.makeNetwork = makeNetwork
        makePhoneSound = makeSound
        self.makeMicrophone = makeMicrophone
        self.debugFolder = debugFolder
        // No queue: iOS ends the app as soon as the observer returns.
        observers.append(NotificationCenter.default.addObserver(
            forName: UIApplication.willTerminateNotification, object: nil, queue: nil
        ) { [weak self] _ in MainActor.assumeIsolated { self?.appCloses() } })
    }

    // MARK: The press on Record

    func press(nodeId: Int?) -> PCMSource? {
        reset()
        alone = nil
        guard isOffered() else { return nil }
        // Without the permission the recording says what is missing.
        guard debugFolder != nil || audio.microphone == .granted, gaveUp < 2 else { return refuse() }
        willStart()
        let mixer = CallMixer()
        do {
            if debugFolder == nil { try audio.activateForCall() }
            let sound = makeSound()
            self.sound = sound
            sound.onGaveUp = { [weak self, weak sound] in
                if let self, let sound, self.sound === sound { self.takeOrdinaryMicrophone() }
            }
            sound.onFrame = { [weak self] in
                guard let self, !self.isMuted, Double(self.early.count) * CallVoice.frameMs < CallOutlet.longestKept * 1000 else { return }
                self.early.append(CallHeard(at: self.time.now, samples: $0))
            }
            if let chosen, debugFolder == nil, audio.callPlaces().contains(chosen) { audio.apply(chosen) }
            lookAtPlaces()
            try sound.start(mixer)
        } catch {
            log.info("call: no microphone")
            giveSound(for: "it did not start")
            return refuse()
        }
        UIApplication.shared.isIdleTimerDisabled = true
        let network = makeNetwork(api())
        let server = CallServer(network: network, time: time, kept: secrets)
        let mine = press
        pressed = Pressed(network: network, server: server, mixer: mixer,
                          starting: server.start(nodeId) { [weak self] in self?.press == mine })
        phase = .starting
        guard let outlet = sound?.outlet else { return refuse() }
        return CallMicrophone(
            outlet: outlet,
            hold: { [weak self] in
                self?.sound?.onLost = nil // the recording knows
                self?.sound?.hold()
            },
            goOn: { [weak self] in
                try self?.takeSound()
                self?.listenAlone()
            },
            // The ordinary microphone may have taken the sound's place: it has the same outlet.
            end: { [weak self, weak outlet] in
                guard let self, let outlet, let sound = self.sound, sound.outlet === outlet else { return }
                if self.session?.isSayingItsLast == true { sound.stopListening() } else { self.closeSound("the recorder has ended") }
            })
    }

    private func refuse() -> PCMSource? {
        alone = .refused
        return nil
    }

    private func makeSound() -> CallSound {
        #if DEBUG
        if let debugFolder { return FileCallSound(folder: debugFolder, time: time) }
        #endif
        return makePhoneSound(time)
    }

    func open(along: CallAlong, nodeId: Int?, entry: String?) {
        guard let pressed, let sound else { return }
        self.pressed = nil
        let (network, time) = (pressed.network, time)
        let queue = CallRecordingQueue(network: network, time: time)
        queues = queues.filter { !$0.isEmpty } + [queue]
        let player = CallPlayer(time: time, mixer: pressed.mixer) { url, done in
            Task { done(await network.loadSound(url)) }
        }
        let timing = CallTiming(time: time) { [weak self] in self?.report($0, $1) }
        // Without a microphone iOS lets a locked phone's app sleep at once: time is
        // asked for until the last words and recordings are sent.
        let lastWords = CallBackgroundTime()
        var hasStarted = false
        var node = nodeId
        // Its answer may be here already: the session hears it when it is this one's.
        let starting = CallLater<CallStarting>()
        weak var mine: CallSession?
        let isNow = { [weak self] in mine != nil && self?.session === mine }
        let session = CallSession(
            time: time, server: pressed.server, queue: queue, player: player, timing: timing, along: along,
            starting: starting, nodeId: nodeId, entry: entry,
            onView: { [weak self] view in
                guard let self, isNow() else { return }
                if let newest = view.node, newest != node {
                    node = newest
                    self.onNode?(newest)
                }
                if view.state == .ending { lastWords.begin() }
                self.picture = view
                self.phase = view.state == .ending ? .stopping : hasStarted ? .live : .starting
                self.onChange?()
            },
            onOver: { [weak self] outcome in
                guard let self, isNow() else { return }
                self.over(outcome)
            })
        mine = session
        self.session = session
        unsettled.append((session, network))
        session.onLeft = { [weak self] in self?.onLeft?() }
        session.onSettled = { [weak self, weak session] in
            lastWords.end(when: queue)
            self?.unsettled.removeAll { $0.session === session }
        }
        session.onNote = { RecordingLog.shared.note("call: \($0)") }
        session.leaks(fromTheLoudspeaker: place.kind == .speaker)
        session.begin(with: early, isAnswered: pressed.starting.isKnown)
        early = []
        sound.onFrame = { [weak session] in session?.frame($0) }
        sound.onLost = { [weak self, weak session] in
            session?.microphoneLost(blocked: self?.isHeld == true ? Self.heldText : nil)
        }
        sound.onBack = { [weak session] in session?.microphoneBack() }
        wave = session.wave
        // It rang while the recording began, or the microphone has brought nothing yet.
        if isHeld || (sound.isLost && !isOrdinary && !hasStoppedEarly) { session.microphoneLost(blocked: isHeld ? Self.heldText : nil) }
        if isMuted { session.mute(true) }
        watchNetwork()
        let since = time.now
        pressed.starting.then { [weak self] started in
            switch started {
            case .begun: RecordingLog.shared.note("call: the conversation began \(Int(time.now - since)) ms after the recording")
            case .refused: RecordingLog.shared.note("call: the server began no conversation")
            case .slow: RecordingLog.shared.note("call: no answer to the start")
            }
            if started.start != nil {
                hasStarted = true
                if let self, isNow(), self.phase == .starting {
                    self.phase = .live
                    self.onChange?()
                }
            }
            starting.set(started)
        }
        // Its sound had given up before the recording had its session.
        if isOrdinary { session.goOnAlone(.lost, atOnce: true) }
    }

    /// The phone has a microphone, and the conversation's sound brings nothing of it. The
    /// recording goes on with the ordinary one, in the ordinary session, and the
    /// conversation gives way. What is said is never lost to a sound that doesn't come.
    private func takeOrdinaryMicrophone() {
        guard let broken = sound, !isOrdinary else { return }
        // No microphone is needed any more, and nobody hears the answer.
        if let session, session.isSayingItsLast { return session.goOnAlone(.lost, atOnce: true) }
        if !broken.hasWorked { gaveUp += 1 }
        isOrdinary = true
        UIDevice.current.isProximityMonitoringEnabled = false
        let ordinary = OrdinaryCallSound(outlet: broken.outlet, microphone: makeMicrophone(), time: time)
        sound = ordinary
        do {
            try audio.callToRecording()
        } catch {
            log.error("the ordinary recording's session was refused")
        }
        try? ordinary.start(CallMixer())
        if let session { session.goOnAlone(.lost, atOnce: true) } else if pressed == nil { listenAlone() }
        onChange?()
    }

    // MARK: How it goes on

    /// The conversation is over: its answer to Stop is on the way, or the recording
    /// goes on alone, with the sound it has.
    private func over(_ outcome: CallOutcome) {
        switch outcome.how {
        case .answered: RecordingLog.shared.note("call: over, Stop was answered")
        case .recording(let why): RecordingLog.shared.note("call: over, the recording has to answer (\(why))")
        case .ended(_, _, let code):
            RecordingLog.shared.note("call: over, nothing follows" + (code.map { " (\($0))" } ?? ""))
        case .refused, .finished, .leave: RecordingLog.shared.note("call: over")
        }
        var isAlone = false
        if case .recording(let why) = outcome.how, why != .finalize {
            alone = why
            isAlone = true
        }
        forgetSession()
        if !isAlone { closeSound("the conversation is over") }
        onOver?(outcome)
        if isAlone {
            // Held or muted: that is the recording's now.
            notHeld()
            if isMuted { sound?.mute(false) }
            isMuted = false
            listenAlone()
        }
        onChange?()
    }

    /// For a recording that goes on alone, a microphone that brings nothing is said
    /// as ever: nobody is to speak into a dead one.
    private func listenAlone() {
        guard session == nil, let sound else { return }
        // Not even the ordinary microphone started, before anybody could hear of it.
        if isOrdinary, sound.isLost { onMicrophoneFailed?() }
        // One that goes on trying ends with the ordinary microphone: only that one can fail.
        guard !sound.isLost, !sound.triesOn else { return }
        sound.onLost = { [weak self] in self?.onMicrophoneFailed?() }
    }

    private func forgetSession() {
        press += 1
        session = nil
        phase = nil
        picture = nil
        wave = nil
        sound?.onFrame = nil
        sound?.onLost = nil
        sound?.onBack = nil
        pathMonitor?.cancel()
        pathMonitor = nil
    }

    func stop() -> Bool {
        if let session {
            RecordingLog.shared.note("call: Stop")
            session.stop(atOnce: isHeld)
            return true
        }
        if pressed != nil {
            press += 1
            pressed = nil
            phase = nil
        }
        return false
    }

    var hasAnswered: Bool { session?.hasAnswered == true }

    /// Not while a phone call has the sound: nobody would hear it, and it would wait.
    var letsAnswerEnd: Bool { !isHeld && session?.letsAnswerEnd == true }

    func stopEarly() {
        guard pressed != nil, let sound, !hasStoppedEarly else { return }
        RecordingLog.shared.note("call: Stop, before the recording was open")
        hasStoppedEarly = true
        // Nothing sounds any more: a locked phone's app would sleep.
        timeToOpen.begin()
        sound.hold()
    }

    func mute(_ on: Bool) {
        // While the last answer is said, the microphone is off.
        guard isOn, session?.isSayingItsLast != true else { return }
        isMuted = on
        session?.mute(on)
        sound?.mute(on)
        sound?.outlet.mute(on)
        onChange?()
    }

    func reset() {
        press += 1
        pressed = nil
        if let leaving = session {
            forgetSession()
            leaving.leave()
        }
        phase = nil
        alone = nil
        isMuted = false
        giveSound(for: "Voice begins anew or was left")
        onChange?()
    }

    /// The Voice screen closed: the next visit begins with the usual place.
    func conversationEnded() { chosen = nil }

    // MARK: The sound

    func choose(_ place: CallPlace) {
        chosen = place
        guard debugFolder == nil else { self.place = place; return }
        audio.apply(place)
        lookAtPlaces()
    }

    /// The person has moved the sound away from the headset, which is still there: its
    /// microphone wasn't lost.
    var isAwayFromHeadset: Bool { hasSound && chosen.map { $0.kind != .headset } ?? false }

    /// The microphone goes off at once; Loore's voice fades out.
    private func closeSound(_ why: String) {
        guard let closing = sound else { return }
        RecordingLog.shared.note("call: the sound is closed: \(why)")
        sound = nil
        early = []
        hasStoppedEarly = false
        timeToOpen.end()
        if !isOrdinary, closing.hasWorked { gaveUp = 0 }
        let wasOrdinary = isOrdinary
        isOrdinary = false
        notHeld()
        UIDevice.current.isProximityMonitoringEnabled = false
        UIApplication.shared.isIdleTimerDisabled = false
        fading = closing
        closing.stop { [weak self] in
            guard let self, self.fading === closing else { return }
            self.fading = nil
            if self.debugFolder == nil, !wasOrdinary { self.audio.callToPlayback() }
        }
    }

    /// Something of the turn plays now (its answer, a sentence): the session is its.
    func giveSound(for what: String) {
        guard session == nil, pressed == nil else { return }
        closeSound(what)
        fading?.stopNow()
    }

    /// The sound again after another app had it, for the conversation or for a
    /// recording that goes on alone.
    private func takeSound() throws {
        guard let sound, !hasStoppedEarly else { return }
        // Its session is taken as after any recording's pause (`AudioCenter.reactivate`).
        if isOrdinary { return try sound.goOn() }
        if debugFolder == nil { try audio.reactivateForCall(on: place) }
        try sound.goOn()
        lookAtPlaces()
    }

    private func lookAtPlaces() {
        guard debugFolder == nil else { return }
        let was = place.kind
        if !isHeld { place = audio.currentCallPlace() }
        if place.kind != was { session?.leaks(fromTheLoudspeaker: place.kind == .speaker) }
        places = audio.callPlaces()
        // At the ear the screen goes dark.
        UIDevice.current.isProximityMonitoringEnabled = hasSound && place.kind == .phone
    }

    func routeChanged(_ reason: AVAudioSession.RouteChangeReason, from old: AudioRoute, to new: AudioRoute) {
        guard hasSound, !isHeld else { return }
        // A headset that is put on now is the newer wish.
        if reason == .newDeviceAvailable, audio.callPlaces().contains(where: { $0.kind == .headset }) { chosen = nil }
        // Not after a change the person made, nor one of the call's own session: `place`
        // is where the sound was until now.
        if reason == .oldDeviceUnavailable, place.kind == .headset, CallPlace.current(new) == .speaker {
            audio.apply(.phone)
        } else if reason == .newDeviceAvailable, CallPlace.current(new).kind != .headset,
                  let headset = audio.callPlaces().first(where: { $0.kind == .headset }) {
            audio.apply(headset)
        }
        lookAtPlaces()
    }

    // MARK: Interruptions (from the audio session), while it is on

    func interruptionBegan() {
        stopGoingOn() // taken again meanwhile
        guard let sound, !isHeld else { return }
        isHeld = true
        heldSince = time.now
        heldTooLong = time.after(CallRules.nobodySpoke) { [weak self] in self?.goOnAloneIfHeldTooLong() }
        sound.hold()
        onChange?()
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

    /// After an hour on the phone nobody expects Loore to go on aloud: after the time
    /// that ends a conversation in which nobody speaks, the recording is all there is.
    /// It waits as a recording does after a phone call, with what was said last.
    @discardableResult
    private func goOnAloneIfHeldTooLong() -> Bool {
        guard isHeld, let session, let heldSince, time.now - heldSince >= CallRules.nobodySpoke else { return false }
        session.goOnAlone(.hidden, atOnce: true)
        return true
    }

    private func notHeld() {
        isHeld = false
        heldSince = nil
        heldTooLong?.cancel()
        heldTooLong = nil
        stopGoingOn()
    }

    /// Back in the app: the end of an interruption is not always told.
    func appBecameActive() { if isOn { goOn() } }

    /// "Continue", and by itself where iOS allows it. While the other app still
    /// has the sound it can't, and the conversation waits on.
    @discardableResult
    func goOn() -> Bool {
        // First of all: the app may have slept, and no timer came.
        guard isHeld, sound != nil, !goOnAloneIfHeldTooLong() else { return false }
        do {
            try takeSound()
            notHeld()
            lookAtPlaces()
        } catch {
            log.info("call: the sound is still taken")
        }
        onChange?()
        return !isHeld
    }

    /// iOS started its sound services anew: the recording has to be begun again by
    /// hand, as ever, and the conversation doesn't outlive it.
    func mediaServicesReset() { session?.goOnAlone(.lost, atOnce: true) }

    // MARK: The app's end, and signing out

    /// iOS closes the app (swiped away) during a conversation, or right after one.
    private func appCloses() {
        for call in unsettled {
            call.network.appCloses = true
            call.session.leave()
        }
    }

    /// Signed out: nothing more can be sent for this account.
    func signedOut() {
        forgetSession()
        unsettled.forEach { $0.session.drop() }
        unsettled = []
        queues.forEach { $0.drop() }
        queues = []
        secrets = CallSecretKept()
        reset()
    }

    // MARK: The network

    /// From Wi-Fi to the mobile network in the middle of a conversation.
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
        let times = marks.sorted { $0.value < $1.value }.map { "\($0.key) \(Int($0.value))" }
        RecordingLog.shared.note("call: an answer's times: " + times.joined(separator: ", "))
        Task { await LiveCallNetwork.reportTiming(api, replyId, marks) }
    }
}

#if DEBUG
/// With files for sound there is no audio session, so a phone call is played by
/// notifications (`simctl spawn <id> notifyutil -p org.loore.debug.call.hold`).
@MainActor
final class DebugInterruptions {
    private let tell: (AudioSessionController.Event) -> Void

    init(_ tell: @escaping (AudioSessionController.Event) -> Void) {
        self.tell = tell
        let center = CFNotificationCenterGetDarwinNotifyCenter()
        for name in ["hold", "over"] {
            CFNotificationCenterAddObserver(center, Unmanaged.passUnretained(self).toOpaque(), { _, observer, name, _, _ in
                guard let observer, let name = name?.rawValue as String? else { return }
                let mine = Unmanaged<DebugInterruptions>.fromOpaque(observer).takeUnretainedValue()
                Task { @MainActor in
                    mine.tell(name.hasSuffix("hold") ? .interruptionBegan : .interruptionEnded(shouldResume: true))
                }
            }, "org.loore.debug.call.\(name)" as CFString, nil, .deliverImmediately)
        }
    }
}
#endif

/// Time from iOS to finish something with the phone locked (about half a minute).
@MainActor
final class CallBackgroundTime {
    private var task = UIBackgroundTaskIdentifier.invalid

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

    func end() {
        guard task != .invalid else { return }
        UIApplication.shared.endBackgroundTask(task)
        task = .invalid
    }
}
