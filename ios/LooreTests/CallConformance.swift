import Foundation
#if canImport(Loore)
@testable import Loore
#endif

/// Replays what the web's rules of a live call did (recorded by
/// `frontend/src/call/conformance/recorder.js`, where the format is explained)
/// against the app's port of them. Each function answers with what is
/// different; nothing is different when the port is right.
enum CallConformance {
    typealias JSON = [String: Any]

    static func json(_ data: Data) throws -> JSON {
        try JSONSerialization.jsonObject(with: data) as? JSON ?? [:]
    }

    private static func isNull(_ value: Any?) -> Bool { value == nil || value is NSNull }
    private static func text(_ value: Any?) -> String? { value as? String }
    private static func int(_ value: Any?) -> Int? { (value as? NSNumber)?.intValue }
    private static func number(_ value: Any?) -> Double? { (value as? NSNumber)?.doubleValue }
    private static func flag(_ value: Any?) -> Bool { (value as? NSNumber)?.boolValue ?? false }

    // MARK: After Stop

    /// The web's `conformance/closing.json`.
    static func closings(_ cases: [JSON]) -> [String] {
        var different: [String] = []
        for one in cases {
            let start = one["start"] as? JSON ?? [:]
            var closing = ClosingTurn(replyId: int(start["replyId"]) ?? 0, placeId: int(start["placeId"]),
                                      aloud: flag(start["aloud"]))
            var meta: Any?
            func compare(_ view: Any?, _ step: Int) {
                let mine: JSON = ["line": closing.isNoting, "text": plain(closing.text),
                                  "meta": closing.showsCards ? meta ?? NSNull() : NSNull(), "plays": closing.plays,
                                  "parent": closing.parent, "isOver": closing.isOver]
                guard let view = view as? JSON, NSDictionary(dictionary: view) != NSDictionary(dictionary: mine) else { return }
                different.append("\(one["name"] ?? ""), step \(step): \(mine) instead of \(view)")
            }
            compare(one["begins"], 0)
            for (i, step) in (one["steps"] as? [[JSON]] ?? []).enumerated() where step.count == 2 {
                switch text(step[0]["type"]) {
                case "status":
                    meta = step[0]["meta"]
                    closing.take(.status(text(step[0]["status"]).map(TaskStatus.init(rawString:)),
                                         content: text(step[0]["content"]),
                                         aloud: isNull(step[0]["aloud"]) ? nil : flag(step[0]["aloud"])))
                case "gone": closing.take(.gone)
                case "lost": closing.take(.lost)
                case "record": closing.take(.record)
                default: different.append("\(one["name"] ?? ""): unknown \(step[0])")
                }
                compare(step[1], i + 1)
            }
        }
        return different
    }

    // MARK: The engine

    static func event(_ json: JSON) -> CallEvent? {
        let reply = int(json["replyId"]) ?? -1
        let key = text(json["key"]) ?? ""
        switch text(json["type"]) {
        case "sound":
            return .sound(since: number(json["since"]) ?? 0, sure: isNull(json["sure"]) || flag(json["sure"]))
        case "silence": return .silence(since: number(json["since"]) ?? 0)
        case "words":
            return .words(segment: int(json["segment"]) ?? -1, text: text(json["text"]) ?? "",
                          final: flag(json["final"]), lost: flag(json["lost"]))
        case "offline": return .offline(starting: flag(json["starting"]))
        case "online": return .online
        case "microphone": return .microphone(ok: flag(json["ok"]), blocked: text(json["blocked"]))
        case "mute": return .mute
        case "unmute": return .unmute
        case "answered":
            return .answered(key: key, entryId: int(json["entryId"]), replyId: int(json["replyId"]),
                             text: text(json["text"]), then: text(json["then"]).flatMap(CallThen.init),
                             closing: flag(json["closing"]), aloud: flag(json["aloud"]), code: text(json["code"]))
        case "trouble": return .trouble(key: key)
        case "taken": return .taken(key: key)
        case "refused":
            return .refused(key: key, message: text(json["message"]), code: text(json["code"]),
                            ends: flag(json["ends"]), entryId: int(json["entryId"]))
        case "text": return .text(replyId: reply, text: text(json["text"]) ?? "", atStop: flag(json["atStop"]))
        case "part":
            return .part(replyId: reply, index: int(json["index"]) ?? -1, url: text(json["url"]) ?? "",
                         seconds: number(json["seconds"]), text: text(json["text"]) ?? "")
        case "listening": return .listening(replyId: reply, untilStop: flag(json["untilStop"]))
        case "done":
            return .done(replyId: reply, text: text(json["text"]),
                         speech: isNull(json["speech"]) || flag(json["speech"]), atStop: flag(json["atStop"]))
        case "failed": return .failed(replyId: reply, error: text(json["error"]))
        case "sounding": return .sounding(replyId: reply)
        case "heard": return .heard(replyId: reply, index: int(json["index"]) ?? -1)
        case "stop": return .stop()
        case "plain":
            return .plain(why: text(json["why"]).flatMap(CallPlainReason.init) ?? .lost, atOnce: flag(json["atOnce"]))
        case "leave": return .leave
        case "tick": return .tick(dip: number(json["dip"]) ?? 0)
        default: return nil
        }
    }

    private static func plain(_ value: Any?) -> Any { value ?? NSNull() }

    static func plain(_ command: CallCommand) -> JSON {
        switch command {
        case .again(let segment, let segments, let seconds):
            return ["type": "again", "segment": segment, "segments": segments, "seconds": plain(seconds)]
        case .commit(let segment): return ["type": "commit", "segment": segment]
        case .turn(let t):
            let turn: JSON = ["type": "turn", "key": t.key, "text": t.text, "parentId": plain(t.parentId),
                              "replaces": plain(t.replaces), "silent": t.silent, "segments": t.segments,
                              "missing": t.missing, "pausedAt": t.pausedAt]
            guard let final = t.final else { return turn }
            return turn.merging(["final": true, "promised": final.promised, "after": plain(final.after)]) { $1 }
        case .follow(let id): return ["type": "follow", "replyId": id]
        case .unfollow(let id): return ["type": "unfollow", "replyId": id]
        case .load(let id, let index, let url, let seconds):
            return ["type": "load", "replyId": id, "index": index, "url": url, "seconds": plain(seconds)]
        case .begin(let id): return ["type": "begin", "replyId": id]
        case .quieter: return ["type": "quieter"]
        case .hold: return ["type": "hold"]
        case .louder: return ["type": "louder"]
        case .silence: return ["type": "silence"]
        case .stop(let id, let heard, let ended):
            return ["type": "stop", "replyId": id, "heard": heard].merging(ended ? ["ended": true] : [:]) { $1 }
        case .deaf: return ["type": "deaf"]
        case .recording(let id, let segments):
            return ["type": "recording", "entryId": id, "segments": segments]
        case .passed(let id, let parentId, let clean):
            return ["type": "passed", "entryId": plain(id), "parentId": plain(parentId), "clean": clean]
        case .lessSensitive: return ["type": "lessSensitive"]
        case .asSensitive: return ["type": "asSensitive"]
        case .finish(let f):
            return ["type": "finish", "reason": f.reason.rawValue, "message": plain(f.message),
                    "code": plain(f.code), "text": plain(f.text), "parentId": plain(f.parentId),
                    "missing": f.missing, "unheard": f.unheard]
        case .over(let how):
            switch how {
            case .answered(let replyId, let entryId, let closing):
                return ["type": "over"].merging(answered(replyId, entryId, closing)) { $1 }
            case .ended(let reason, let entryId, let code):
                return ["type": "over"].merging(ended(reason, entryId, code)) { $1 }
            case .refused(let message, let code, let entryId):
                return ["type": "over", "reason": "refused", "message": plain(message), "code": plain(code),
                        "entryId": plain(entryId)]
            case .recording(let why, let parentId):
                return ["type": "over", "reason": "recording", "why": why.rawValue, "parentId": plain(parentId)]
                    .merging(why == .finalize ? [:] : ["gaveWay": true]) { $1 }
            case .leave: return ["type": "over", "reason": "leave"]
            }
        }
    }

    private static func answered(_ replyId: Int, _ entryId: Int?, _ closing: CallClosing?) -> JSON {
        ["reason": "answered", "replyId": replyId, "entryId": plain(entryId)]
            .merging(closing.map { ["closing": true, "aloud": $0.aloud, "why": $0.why.rawValue] } ?? [:]) { $1 }
    }
    private static func ended(_ reason: CallEndReason, _ entryId: Int?, _ code: String?) -> JSON {
        ["reason": reason.rawValue, "entryId": plain(entryId)].merging(code.map { ["code": $0] } ?? [:]) { $1 }
    }

    private static func plain(_ over: CallPicture.Over) -> JSON {
        switch over {
        case .finished(let reason, let message, let code):
            return ["reason": reason.rawValue, "message": plain(message), "code": plain(code)]
        case .answered(let replyId, let entryId, let closing): return answered(replyId, entryId, closing)
        case .ended(let reason, let entryId, let code): return ended(reason, entryId, code)
        case .refused(let message, let code, let entryId):
            return ["reason": "refused", "message": plain(message), "code": plain(code), "entryId": plain(entryId)]
        case .recording(let why): return ["reason": "recording", "why": why.rawValue]
        case .leave: return ["reason": "leave"]
        }
    }

    static func plain(_ view: CallPicture) -> JSON {
        ["state": view.state.rawValue, "muted": view.muted, "blocked": plain(view.blocked),
         "words": plain(view.words), "loore": plain(view.loore), "note": plain(view.note),
         "over": view.over.map { plain($0) as Any } ?? NSNull(),
         "node": plain(view.node)].merging(view.last ? ["last": true] : [:]) { $1 }
    }

    private static func isSame(_ a: Any, _ b: Any) -> Bool { (a as? NSObject)?.isEqual(b) ?? false }

    /// The first difference in each call.
    static func engine(_ calls: [JSON]) -> [String] {
        calls.compactMap { call -> String? in
            var time = number(call["at"]) ?? 0
            var place: CallPosition?
            let engine = CallEngine(clock: { time }, position: { place },
                                    keyPrefix: text(call["keyPrefix"]) ?? "", parentId: int(call["parentId"]))
            for (i, step) in (call["steps"] as? [Any] ?? []).enumerated() {
                func differs(_ expected: Any, _ got: Any) -> String {
                    "\(text(call["name"]) ?? "")\n  step \(i), at \(time): \(step)\n  the web: \(expected)\n  here: \(got)"
                }
                if let ms = number(step) {
                    time += ms
                    let commands = engine.handle(.tick()).map(plain)
                    if !commands.isEmpty { return differs("nothing", commands) }
                    continue
                }
                let parts = step as? [Any] ?? []
                place = (parts[parts.first is String ? 1 : 2] as? JSON).map {
                    CallPosition(part: int($0["part"]) ?? 0, share: number($0["share"]) ?? 0)
                }
                if parts.first as? String == "view" {
                    let view = plain(engine.view())
                    if !isSame(view, parts[2]) { return differs(parts[2], view) }
                    continue
                }
                time += number(parts[0]) ?? 0
                guard let event = event(parts[1] as? JSON ?? [:]) else { continue }
                let commands = engine.handle(event).map(plain)
                let expected = parts.count > 3 ? parts[3] : [JSON]()
                if !isSame(commands, expected) { return differs(expected, commands) }
            }
            return nil
        }
    }

    static func rules(_ web: JSON) -> [String] {
        let here: [String: Double] = [
            "PAUSE_MS": CallRules.pause, "LONG_PAUSE_MS": CallRules.longPause,
            "MAX_DROPPED": Double(CallRules.maxDropped), "SILENT_MS": CallRules.silent,
            "NOBODY_SPOKE_MS": CallRules.nobodySpoke, "SENTENCE_PAUSE_MS": CallRules.sentencePause,
            "COMMIT_MS": CallRules.commit, "LAST_WORD_MS": CallRules.lastWord,
            "SENTENCE_END_MS": CallRules.sentenceEnd, "AGAIN_MS": CallRules.again,
            "AROUND_MS": CallRules.around, "AGAIN_FOR_NOTHING": Double(CallRules.againForNothing),
            "LAST_WORDS_MS": CallRules.lastWords, "OFFLINE_MS": CallRules.offline,
            "NO_WORD_MS": CallRules.noWord, "NOISE_MS": CallRules.noise,
            "HESITATION_MS": CallRules.hesitation, "SAME_MOMENT_MS": CallRules.sameMoment,
            "ANSWER_MS": CallRules.answer, "KEEP_MS": CallRules.keep,
            "UNHEARD_SPEECH_MS": CallRules.unheardSpeech, "HOLD_MS": CallRules.hold,
            "TURN_OVER_MS": CallRules.turnOver,
            "WRONG_STOPS": Double(CallRules.wrongStops), "START_WITHIN_MS": CallRules.startWithin, "START_AGAIN_MS": CallRules.startAgain,
            "NO_ECHO_MS": CallRules.noEcho,
            "STOP_HEARD_MS": CallRules.stopHeard,
            "ENDING_MS": CallRules.ending, "STOP_TROUBLE_MS": CallRules.stopTrouble,
            "PLAIN_AFTER_MS": CallRules.plainAfter, "WORDLESS": Double(CallRules.wordless),
            "SENSITIVE_AGAIN_MS": CallRules.sensitiveAgain, "UNHEARD_SOUND_MS": CallRules.unheardSound,
            "UNWRITTEN_MS": CallRules.unwritten,
            "ECHO_BEGINS_MS": CallRules.echoBegins, "ECHO_LASTS_MS": CallRules.echoLasts,
            "BACK_MS": CallRules.back, "RECONNECTING_AFTER_MS": CallRules.reconnectingAfter,
            "SAID_BEFORE": Double(CallRules.saidBefore), "SAID_AFTER": Double(CallRules.saidAfter),
        ]
        return compare(web, here)
    }

    private static func compare(_ web: JSON, _ here: [String: Double]) -> [String] {
        Set(web.keys).union(here.keys).sorted().compactMap { name in
            let (theirs, ours) = (number(web[name]), here[name])
            return theirs == ours ? nil
                : "\(name): the web \(theirs.map { "\($0)" } ?? "none"), here \(ours.map { "\($0)" } ?? "none")"
        }
    }

    // MARK: The words

    /// How many answers were compared, and which are different.
    static func words(_ functions: JSON) -> (compared: Int, different: [String]) {
        var compared = 0
        var different: [String] = []
        for (name, list) in functions {
            for item in list as? [[Any]] ?? [] {
                let args = item[0] as? [Any] ?? []
                func string(_ i: Int) -> String { i < args.count ? text(args[i]) ?? "" : "" }
                let final = args.count > 1 && !isNull(args[args.count - 1]) ? flag(args[args.count - 1]) : true
                let got: Any
                switch name {
                case "wordsOf": got = CallWords.words(string(0))
                case "hasWords": got = CallWords.hasWords(string(0))
                case "asSaid": got = CallWords.asSaid(string(0))
                case "onlyHesitation": got = CallWords.onlyHesitation(string(0))
                case "endsSentence": got = CallWords.endsSentence(string(0))
                case "letsLooreGoOn": got = CallWords.letsLooreGoOn(string(0), final: final)
                case "isEcho":
                    got = CallWords.isEcho(string(0), string(1), final: args.count > 2 ? flag(args[2]) : true)
                case "withoutEcho": got = CallWords.withoutEcho(string(0), string(1))
                case "heardAgain":
                    let options = args.count > 2 ? args[2] as? JSON ?? [:] : [:]
                    got = CallWords.heardAgain(
                        args[0] as? [String] ?? [], string(1),
                        final: isNull(options["final"]) || flag(options["final"]),
                        skip: number(options["skip"]) ?? 0,
                        inside: isNull(options["inside"]) ? nil : flag(options["inside"]))
                case "sentenceAt": got = CallWords.sentence(of: string(0), at: int(args[1]) ?? 0)
                case "tailOf": got = CallWords.tail(of: string(0), length: int(args[1]) ?? 0)
                case "placesOf":
                    got = CallWords.places(of: parts(args[1]).compactMap { $0 }, in: string(0))
                        .map { ["start": $0.start, "end": $0.end] }
                case "charactersHeard":
                    let at = args.count > 2 ? args[2] as? JSON : nil
                    got = CallWords.charactersHeard(string(0), parts(args[1]), at.map {
                        CallPosition(part: int($0["part"]) ?? 0, share: number($0["share"]) ?? 0)
                    })
                default:
                    different.append("\(name) is not ported")
                    continue
                }
                compared += 1
                if !isSame(got, item[1]) {
                    different.append("\(name)(\(args))\n  the web: \(item[1])\n  here: \(got)")
                }
            }
        }
        return (compared, different)
    }

    private static func parts(_ value: Any) -> [String?] {
        (value as? [Any] ?? []).map { ($0 as? JSON).map { text($0["text"]) ?? "" } }
    }

    // MARK: The voice

    static func voice(_ web: JSON) -> [String] {
        let here: [String: Double] = [
            "ABOVE_ROOM": CallVoice.aboveRoom, "STILL_ABOVE": CallVoice.stillAbove, "RISE": CallVoice.rise,
            "RISE_MS": CallVoice.riseMs, "FAINTEST": CallVoice.faintest,
            "BEGIN_FRAMES": Double(CallVoice.beginFrames), "END_MS": CallVoice.endMs,
            "OVER_LOORE": CallVoice.overLoore, "OVER_LOORE_STEP": CallVoice.overLooreStep,
            "LEAK_AT_FIRST": CallVoice.leakAtFirst, "LEAK_MOST": CallVoice.leakMost,
            "OVER_LEAK": CallVoice.overLeak, "OVER_LEAK_FRAMES": Double(CallVoice.overLeakFrames),
            "STILL_OVER_LEAK": CallVoice.stillOverLeak, "LEARN_LEAK": CallVoice.learnLeak,
            "FORGET_LEAK": CallVoice.forgetLeak, "RECOVER_MS": CallVoice.recoverMs, "STEADY_MS": CallVoice.steadyMs,
            "STEADY": CallVoice.steady, "WINDOW_MS": CallVoice.windowMs, "LEARN_UP": CallVoice.learnUp,
            "TONE": CallVoice.tone, "TONE_FRAMES": Double(CallVoice.toneFrames),
            "TONE_WITHIN": Double(CallVoice.toneWithin), "TONELESS_MS": CallVoice.tonelessMs,
            "WHISPER_FRAMES": Double(CallVoice.whisperFrames), "WHISPER_WITHIN": Double(CallVoice.whisperWithin),
            "TONE_BELOW": CallVoice.toneBelow, "SURE_FRAMES": Double(CallVoice.sureFrames),
            "WHISPER_KEPT_MS": CallVoice.whisperKeptMs,
        ]
        return compare(web["voice"] as? JSON ?? [:], here)
            + detectors(web["detectors"] as? [JSON] ?? [])
            + gates(web["gates"] as? [JSON] ?? [])
            + levels(web["levels"] as? [[[Any]]] ?? [])
            + tones(web["tones"] as? [[[Any]]] ?? [])
    }

    private static func detectors(_ list: [JSON]) -> [String] {
        list.compactMap { item in
            let detector = CallVoiceDetector()
            for (i, step) in (item["steps"] as? [Any] ?? []).enumerated() {
                func differs(_ got: Any) -> String { "\(text(item["name"]) ?? "") step \(i): \(step), here \(got)" }
                if let level = number(step) {
                    if let change = detector.push(level) { return differs(change) }
                } else if let given = step as? [Any] {
                    let got = detector.push(number(given[0]) ?? 0, number(given[1]) ?? 0)
                    let change = given.count < 4 ? nil : CallVoiceDetector.Change(
                        voice: flag(given[2]), since: number(given[3]) ?? 0,
                        from: given.count > 4 ? number(given[4]) ?? 0 : 0, sure: given.count > 5 && flag(given[5]))
                    if got != change { return differs(got as Any) }
                } else if let asked = step as? JSON {
                    if let dip = number(asked["dip"]), dip != detector.dip { return differs(detector.dip) }
                    if let leak = number(asked["leak"]), abs(leak - detector.leak) > 1e-4 {
                        return differs(detector.leak)
                    }
                    if let room = number(asked["room"]), abs(room - (detector.room ?? 0)) > 1e-4 {
                        return differs(detector.room as Any)
                    }
                } else {
                    switch step as? String {
                    case "loore": detector.loore(true)
                    case "alone": detector.loore(false)
                    case "less": detector.lessSensitive()
                    case "as": detector.asSensitive()
                    case "leaks": detector.leaks(fromTheLoudspeaker: true)
                    case "no leak": detector.leaks(fromTheLoudspeaker: false)
                    case "reset": detector.reset()
                    default: return differs("unknown")
                    }
                }
            }
            return nil
        }
    }

    private static func gates(_ list: [JSON]) -> [String] {
        list.compactMap { item in
            let options = item["options"] as? JSON ?? [:]
            var gate = CallGate<Int>(before: number(options["before"]) ?? 400, after: number(options["after"]) ?? 300)
            for (i, step) in (item["steps"] as? [Any] ?? []).enumerated() {
                if let pushed = step as? [Any] {
                    let since = pushed.count > 2 ? number(pushed[2]) ?? 0 : 0
                    let out = gate.push(i, flag(pushed[0]), since: since).count
                    if out != int(pushed[1]) { return "gate step \(i): \(step), here \(out)" }
                } else if step as? String == "close" { gate.close() } else { gate.reset() }
            }
            return nil
        }
    }

    private static func levels(_ list: [[[Any]]]) -> [String] {
        list.flatMap { frames -> [String] in
            var meter = CallLevelMeter()
            return frames.compactMap { frame in
                let got = meter.level((frame[0] as? [NSNumber] ?? []).map(\.int16Value))
                let expected = number(frame[1]) ?? 0
                return abs(got - expected) > 1e-4 ? "level: the web \(expected), here \(got)" : nil
            }
        }
    }

    private static func tones(_ list: [[[Any]]]) -> [String] {
        list.flatMap { frames -> [String] in
            var meter = CallToneMeter()
            return frames.compactMap { frame in
                let got = meter.tone((frame[0] as? [NSNumber] ?? []).map(\.int16Value))
                let expected = number(frame[1]) ?? 0
                return abs(got - expected) > 1e-4 ? "tone: the web \(expected), here \(got)" : nil
            }
        }
    }
}
