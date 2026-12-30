package org.loore.core.call

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.double
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.double
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.model.ToolCallMeta
import java.io.File
import kotlin.math.abs

/**
 * The web's rules of a live call, replayed against this app's port of them
 * (`frontend/src/call/conformance/`, recorded by `recorder.js`, where the
 * format is explained). When the web's rules change, its own recording test
 * fails until it is made again; then these fail until the change is ported.
 */
class CallConformanceTest {
    private fun recorded(name: String): JsonObject {
        val dir = System.getProperty("loore.callCases") ?: error("loore.callCases is not set (core/build.gradle.kts)")
        return LooreJson.parseObject(File(dir, "$name.json").readText())
    }

    private fun nothingDiffers(different: List<String>) =
        assertEquals(different.take(5).joinToString("\n"), 0, different.size)

    private fun plain(value: Any?): JsonElement = when (value) {
        null -> JsonNull
        is JsonElement -> value
        is String -> JsonPrimitive(value)
        is Boolean -> JsonPrimitive(value)
        is Number -> JsonPrimitive(value)
        is List<*> -> JsonArray(value.map(::plain))
        else -> error("$value")
    }

    private fun obj(vararg fields: Pair<String, Any?>) = JsonObject(fields.associate { (k, v) -> k to plain(v) })

    /** Equal, and numbers by their value: 600 is 600.0. */
    private fun isSame(a: JsonElement, b: JsonElement): Boolean = when {
        a is JsonObject && b is JsonObject -> a.keys == b.keys && a.all { (k, v) -> isSame(v, b.getValue(k)) }
        a is JsonArray && b is JsonArray -> a.size == b.size && a.indices.all { isSame(a[it], b[it]) }
        a is JsonPrimitive && b is JsonPrimitive && !a.isString && !b.isString && a.doubleOrNull != null ->
            a.doubleOrNull == b.doubleOrNull
        else -> a == b
    }

    // The engine

    private fun event(json: JsonObject): CallEvent? {
        val reply = json.int("replyId") ?: -1
        val key = json.string("key") ?: ""
        val since = json.double("since") ?: 0.0
        return when (val type = json.string("type")) {
            "sound" -> CallEvent.Sound(since, sure = json.bool("sure") ?: true)
            "silence" -> CallEvent.Silence(since)
            "words" -> CallEvent.Words(
                json.int("segment") ?: -1, json.string("text") ?: "", json.bool("final") ?: false, json.bool("lost") ?: false,
            )
            "offline" -> CallEvent.Offline(json.bool("starting") ?: false)
            "online" -> CallEvent.Online
            "microphone" -> CallEvent.Microphone(json.bool("ok") ?: false, json.string("blocked"))
            "mute" -> CallEvent.Mute
            "unmute" -> CallEvent.Unmute
            "answered" -> CallEvent.Answered(
                key, json.int("entryId"), json.int("replyId"), json.string("text"), json.string("then"),
                json.bool("closing") ?: false, json.bool("aloud") ?: false, json.string("code"),
            )
            "trouble" -> CallEvent.Trouble(key)
            "taken" -> CallEvent.Taken(key)
            "refused" -> CallEvent.Refused(
                key, json.string("message"), json.bool("ends") ?: false, json.int("entryId"), json.string("code"),
            )
            "text" -> CallEvent.Text(reply, json.string("text") ?: "", json.bool("atStop") ?: false)
            "part" -> CallEvent.Part(
                reply, json.int("index") ?: -1, json.string("url") ?: "", json.double("seconds"), json.string("text") ?: "",
            )
            "listening" -> CallEvent.Listening(reply, json.bool("untilStop") ?: false)
            "done" ->
                CallEvent.Done(reply, json.string("text"), json.bool("speech") ?: true, json.bool("atStop") ?: false)
            "failed" -> CallEvent.Failed(reply, json.string("error"))
            "sounding" -> CallEvent.Sounding(reply)
            "heard" -> CallEvent.Heard(reply, json.int("index") ?: -1)
            "stop" -> CallEvent.Stop()
            "plain" -> CallEvent.Plain(CallAlone.of(json.string("why")) ?: error("$json"), json.bool("atOnce") ?: false)
            "leave" -> CallEvent.Leave
            "tick" -> CallEvent.Tick(json.double("dip") ?: 0.0)
            "no such event" -> null // the web ignores it; here there is no such thing
            else -> error("unknown event $type")
        }
    }

    private fun plain(command: CallCommand): JsonObject = when (command) {
        is CallCommand.Again ->
            obj("type" to "again", "segment" to command.segment, "segments" to command.segments, "seconds" to command.seconds)
        is CallCommand.Commit -> obj("type" to "commit", "segment" to command.segment)
        is CallCommand.Turn -> command.turn.let { t ->
            val atStop = if (t.final) arrayOf("final" to true, "promised" to t.promised, "after" to t.after) else emptyArray()
            obj(
                "type" to "turn", "key" to t.key, "text" to t.text, "parentId" to t.parentId, "replaces" to t.replaces,
                "silent" to t.silent, "segments" to t.segments, "missing" to t.missing, "pausedAt" to t.pausedAt, *atStop,
            )
        }
        is CallCommand.Follow -> obj("type" to "follow", "replyId" to command.replyId)
        is CallCommand.Unfollow -> obj("type" to "unfollow", "replyId" to command.replyId)
        is CallCommand.Load -> obj(
            "type" to "load", "replyId" to command.replyId, "index" to command.index, "url" to command.url,
            "seconds" to command.seconds,
        )
        is CallCommand.Begin -> obj("type" to "begin", "replyId" to command.replyId)
        CallCommand.Quieter -> obj("type" to "quieter")
        CallCommand.Hold -> obj("type" to "hold")
        CallCommand.Louder -> obj("type" to "louder")
        CallCommand.Silence -> obj("type" to "silence")
        is CallCommand.Stop -> obj(
            "type" to "stop", "replyId" to command.replyId, "heard" to command.heard,
            *(if (command.ended) arrayOf("ended" to true) else emptyArray()),
        )
        is CallCommand.Recording ->
            obj("type" to "recording", "entryId" to command.entryId, "segments" to command.segments)
        is CallCommand.Passed ->
            obj("type" to "passed", "entryId" to command.entryId, "parentId" to command.parentId, "clean" to command.clean)
        CallCommand.Deaf -> obj("type" to "deaf")
        CallCommand.LessSensitive -> obj("type" to "lessSensitive")
        CallCommand.AsSensitive -> obj("type" to "asSensitive")
        is CallCommand.Finish -> command.finish.let { f ->
            obj(
                "type" to "finish", "reason" to f.reason.raw, "message" to f.message, "code" to f.code, "text" to f.text,
                "parentId" to f.parentId, "missing" to f.missing, "unheard" to f.unheard,
            )
        }
        is CallCommand.Over -> obj(
            "type" to "over", *plain(command.how),
            *((command.how as? CallOver.Recording)?.let {
                arrayOf("parentId" to command.parentId, *(if (it.gaveWay) arrayOf("gaveWay" to true) else emptyArray()))
            } ?: emptyArray()),
        )
    }

    private fun plain(how: CallOver): Array<Pair<String, Any?>> = when (how) {
        is CallOver.Answered -> arrayOf("reason" to "answered", "replyId" to how.replyId, "entryId" to how.entryId)
        is CallOver.Closing -> arrayOf(
            "reason" to "answered", "replyId" to how.replyId, "entryId" to how.entryId, "closing" to true,
            "aloud" to how.aloud, "why" to how.why.raw,
        )
        is CallOver.Done -> arrayOf(
            "reason" to how.why.raw, "entryId" to how.entryId, *(how.code?.let { arrayOf("code" to it) } ?: emptyArray()),
        )
        is CallOver.Refused ->
            arrayOf("reason" to "refused", "message" to how.message, "code" to how.code, "entryId" to how.entryId)
        is CallOver.Recording -> arrayOf("reason" to "recording", "why" to how.why.raw)
        is CallOver.Ended -> arrayOf("reason" to how.reason.raw, "message" to how.message, "code" to how.code)
        CallOver.Left -> arrayOf("reason" to "leave")
    }

    private fun plain(view: CallPicture): JsonObject = obj(
        "state" to view.state.raw, "muted" to view.muted, "blocked" to view.blocked, "words" to view.words,
        "loore" to view.loore, "note" to view.note,
        "over" to view.over?.let { obj(*plain(it)) }, "node" to view.node,
        *(if (view.isLast) arrayOf("last" to true) else emptyArray()),
    )

    private fun position(json: JsonElement): CallPosition? =
        (json as? JsonObject)?.let { CallPosition(it.int("part") ?: 0, it.double("share") ?: 0.0) }

    /** The first difference in a call. */
    private fun replay(call: JsonObject): String? {
        var time = call.double("at") ?: 0.0
        var place: CallPosition? = null
        val engine = CallEngine({ time }, { place }, call.string("keyPrefix") ?: "", call.int("parentId"))
        call.getValue("steps").jsonArray.forEachIndexed { i, step ->
            fun differs(expected: Any?, got: Any?) =
                "${call.string("name")}\n  step $i, at $time: $step\n  the web: $expected\n  here: $got"
            if (step is JsonPrimitive) {
                time += step.double
                val commands = engine.handle(CallEvent.Tick()).map(::plain)
                if (commands.isNotEmpty()) return differs("nothing", commands)
                return@forEachIndexed
            }
            val parts = step.jsonArray
            when (parts[0].jsonPrimitive.contentOrNull) {
                "view" -> {
                    place = position(parts[1])
                    val view = plain(engine.view())
                    if (!isSame(view, parts[2])) return differs(parts[2], view)
                }
                else -> {
                    place = position(parts[2])
                    time += parts[0].jsonPrimitive.double
                    val commands = plain(event(parts[1].jsonObject)?.let(engine::handle).orEmpty().map(::plain))
                    val expected = parts.getOrNull(3) ?: JsonArray(emptyList())
                    if (!isSame(commands, expected)) return differs(expected, commands)
                }
            }
        }
        return null
    }

    private fun compare(web: JsonObject, here: Map<String, Number>): List<String> =
        (web.keys + here.keys).sorted().mapNotNull { name ->
            val theirs = web.double(name)
            val ours = here[name]?.toDouble()
            if (theirs == ours) null else "$name: the web $theirs, here $ours"
        }

    /** The number constants of an object, by their names. */
    private fun constants(of: Class<*>): Map<String, Number> = of.declaredFields
        .filter { it.type == Double::class.java || it.type == Int::class.java }
        .associate { field -> field.name to (field.apply { isAccessible = true }.get(null) as Number) }

    @Test
    fun theRules() {
        val json = recorded("rules")
        nothingDiffers(compare(json.getValue("rules").jsonObject, constants(CallRules::class.java)))
        assertEquals(json.string("silentReplyText"), CallRules.SILENT_REPLY_TEXT)
        assertEquals(json.string("slowStartText"), CallRules.SLOW_START_TEXT)
        // The web's own tests of its rules, one call each.
        val calls = json.getValue("calls").jsonArray.map { it.jsonObject }
        assertTrue("${calls.size} calls", calls.size >= 100)
        nothingDiffers(calls.mapNotNull(::replay))
    }

    @Test
    fun wholeCalls() {
        val calls = recorded("calls").getValue("calls").jsonArray.map { it.jsonObject }
        assertTrue("${calls.size} calls", calls.size > 15)
        nothingDiffers(calls.mapNotNull(::replay))
    }

    /** The screen after Stop, while Loore makes its closing turn. */
    @Test
    fun theClosingTurn() {
        val cases = recorded("closing").getValue("closings").jsonArray.map { it.jsonObject }
        assertTrue("${cases.size} cases", cases.size >= 10)
        nothingDiffers(cases.mapNotNull(::replayClosing))
    }

    private fun meta(json: JsonElement?): List<ToolCallMeta>? = (json as? JsonArray)?.map { ToolCallMeta.from(it.jsonObject) }

    private fun replayClosing(case: JsonObject): String? {
        val start = case.getValue("start").jsonObject
        val closing = CallClosing(start.int("replyId")!!, start.int("placeId"), start.bool("aloud") ?: false)
        fun differs(at: String, web: JsonObject): String? {
            val view = closing.view
            val theirs = CallClosing.View(
                web.bool("line")!!, web.string("text"), meta(web["meta"]), web.bool("plays")!!, web.int("parent")!!, web.bool("isOver")!!,
            )
            return if (view == theirs) null else "${case.string("name")}, $at\n  the web: $theirs\n  here: $view"
        }
        differs("before", case.getValue("begins").jsonObject)?.let { return it }
        case.getValue("steps").jsonArray.forEachIndexed { i, step ->
            val event = step.jsonArray[0].jsonObject
            when (val type = event.string("type")) {
                "status" -> closing.status(event.string("status"), event.string("content"), event.bool("aloud"), meta(event["meta"]))
                "gone" -> closing.gone()
                "lost" -> closing.lost()
                "record" -> closing.record()
                else -> error("unknown event $type")
            }
            differs("step $i: $event", step.jsonArray[1].jsonObject)?.let { return it }
        }
        return null
    }

    // The words

    private fun parts(value: JsonElement): List<String?> =
        value.jsonArray.map { part -> (part as? JsonObject)?.let { it.string("text") ?: "" } }

    @Test
    fun theWords() {
        var compared = 0
        val different = ArrayList<String>()
        for ((name, list) in recorded("words")) {
            for (item in list.jsonArray) {
                val args = item.jsonArray[0].jsonArray
                val expected = item.jsonArray[1]
                fun text(i: Int) = args.getOrNull(i)?.jsonPrimitive?.contentOrNull ?: ""
                fun flag(i: Int) = args.getOrNull(i)?.jsonPrimitive?.booleanOrNull ?: true
                val got: Any? = when (name) {
                    "asSaid" -> CallWords.asSaid(text(0))
                    "wordsOf" -> CallWords.words(text(0))
                    "hasWords" -> CallWords.hasWords(text(0))
                    "onlyHesitation" -> CallWords.onlyHesitation(text(0))
                    "endsSentence" -> CallWords.endsSentence(text(0))
                    "letsLooreGoOn" -> CallWords.letsLooreGoOn(text(0), flag(1))
                    "isEcho" -> CallWords.isEcho(text(0), text(1), flag(2))
                    "withoutEcho" -> CallWords.withoutEcho(text(0), text(1))
                    "heardAgain" -> {
                        val options = args.getOrNull(2) as? JsonObject ?: JsonObject(emptyMap())
                        val skip = options.double("skip") ?: 0.0
                        CallWords.heardAgain(
                            args[0].jsonArray.map { it.jsonPrimitive.content }, text(1),
                            final = options.bool("final") ?: true, skip = skip, inside = options.bool("inside") ?: (skip > 0),
                        )
                    }
                    "sentenceAt" -> CallWords.sentence(text(0), args[1].jsonPrimitive.int)
                    "tailOf" -> CallWords.tail(text(0), args[1].jsonPrimitive.int)
                    "placesOf" -> CallWords.places(parts(args[1]).filterNotNull(), text(0))
                        .map { obj("start" to it.start, "end" to it.end) }
                    "charactersHeard" ->
                        CallWords.charactersHeard(text(0), parts(args[1]), args.getOrNull(2)?.let(::position))
                    else -> error("$name is not ported")
                }
                compared += 1
                if (!isSame(plain(got), expected)) different += "$name($args)\n  the web: $expected\n  here: ${plain(got)}"
            }
        }
        assertTrue("$compared compared", compared > 800)
        nothingDiffers(different)
    }

    // The voice

    private fun detector(item: JsonObject): String? {
        val detector = CallVoiceDetector()
        item.getValue("steps").jsonArray.forEachIndexed { i, step ->
            fun differs(got: Any?) = "${item.string("name")} step $i: $step, here $got"
            when {
                step is JsonObject -> {
                    step.double("dip")?.let { if (it != detector.dip) return differs(detector.dip) }
                    step.double("room")?.let { if (abs(it - (detector.room ?: 0.0)) > 1e-4) return differs(detector.room) }
                    step.double("leak")?.let { if (abs(it - detector.leak) > 1e-4) return differs(detector.leak) }
                }
                step is JsonArray -> {
                    val got = detector.push(step[0].jsonPrimitive.double, step[1].jsonPrimitive.double)
                    val change = if (step.size < 4) {
                        null
                    } else {
                        // When it began, also from where it is sent, and whether it is sure.
                        CallVoiceDetector.Change(
                            step[2].jsonPrimitive.booleanOrNull == true, step[3].jsonPrimitive.double,
                            step.getOrNull(4)?.jsonPrimitive?.doubleOrNull ?: 0.0, step.getOrNull(5)?.jsonPrimitive?.booleanOrNull ?: false,
                        )
                    }
                    if (got != change) return differs(got)
                }
                step is JsonPrimitive && !step.isString -> detector.push(step.double)?.let { return differs(it) }
                else -> when (step.jsonPrimitive.content) {
                    "loore" -> detector.loore(true)
                    "alone" -> detector.loore(false)
                    "less" -> detector.lessSensitive()
                    "leaks" -> detector.leaks(true)
                    "no leak" -> detector.leaks(false)
                    "reset" -> detector.reset()
                    else -> return differs("unknown")
                }
            }
        }
        return null
    }

    private fun gate(item: JsonObject): String? {
        val options = item["options"] as? JsonObject ?: JsonObject(emptyMap())
        val gate = CallGate<Int>(options.double("before") ?: 400.0, options.double("after") ?: 300.0)
        item.getValue("steps").jsonArray.forEachIndexed { i, step ->
            if (step is JsonArray) {
                val out = gate.push(i, step[0].jsonPrimitive.booleanOrNull == true, step.getOrNull(2)?.jsonPrimitive?.double ?: 0.0).size
                if (out != step[1].jsonPrimitive.int) return "gate step $i: $step, here $out"
            } else if (step.jsonPrimitive.content == "close") {
                gate.close()
            } else {
                gate.reset()
            }
        }
        return null
    }

    /** Frames of samples with what the web's meter said of each. */
    private fun meter(frames: JsonElement, name: String, meter: (ShortArray) -> Double): List<String> =
        frames.jsonArray.mapNotNull { frame ->
            val samples = frame.jsonArray[0].jsonArray
            val got = meter(ShortArray(samples.size) { samples[it].jsonPrimitive.int.toShort() })
            val expected = frame.jsonArray[1].jsonPrimitive.double
            if (abs(got - expected) > 1e-4) "$name: the web $expected, here $got" else null
        }

    @Test
    fun theVoice() {
        val json = recorded("voice")
        val here = constants(CallVoice::class.java) - setOf("RATE", "FRAME_MS", "FRAME", "LOWEST", "NOTHING")
        nothingDiffers(compare(json.getValue("voice").jsonObject, here))
        nothingDiffers(json.getValue("detectors").jsonArray.mapNotNull { detector(it.jsonObject) })
        nothingDiffers(json.getValue("gates").jsonArray.mapNotNull { gate(it.jsonObject) })
        nothingDiffers(json.getValue("levels").jsonArray.flatMap { meter(it, "level", CallLevelMeter()::level) })
        nothingDiffers(json.getValue("tones").jsonArray.flatMap { meter(it, "tone", CallToneMeter()::tone) })
    }
}
