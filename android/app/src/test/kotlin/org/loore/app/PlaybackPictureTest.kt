package org.loore.app

import android.graphics.Bitmap
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.platform.InfiniteAnimationPolicy
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.hasScrollAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.voice.LiveActions
import org.loore.app.feature.voice.LiveRecording
import org.loore.app.feature.voice.PlaybackPicture
import org.loore.app.feature.voice.PulsingDot
import org.loore.app.feature.voice.VoiceScreenContent
import org.loore.app.feature.voice.VoiceScreenState
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.QueueEngine
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.call.CallPicture
import org.loore.core.call.CallTime
import org.loore.core.call.CallTimer
import org.loore.core.call.CallVoice
import org.loore.core.call.CallWave
import org.loore.core.call.LiveState
import org.loore.core.call.ReplyWave
import org.loore.core.feature.NodePrefetch
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.voice.VoiceApprovals
import org.loore.core.voice.VoiceAudio
import org.loore.core.voice.VoiceBackend
import org.loore.core.voice.VoiceNotices
import org.loore.core.voice.VoiceRecording
import org.loore.core.voice.VoiceScreenChecks
import org.loore.core.voice.VoiceScreenHost
import org.loore.core.voice.VoiceScreenModel
import org.loore.core.voice.VoiceTurnController
import org.loore.core.voice.VoiceTurnController.Closing
import org.loore.core.voice.VoiceTurnController.State
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.lang.reflect.Proxy
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

/**
 * A reply on the Voice screen is drawn by its own sound, on an account that speaks live;
 * on any other the pulse is there. The player is a place in made-up files here, and time is the test's. With
 * `LOORE_SNAPSHOT_DIR` set the pictures are written there.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class PlaybackPictureTest {
    /** The line moves in these tests, too. */
    private object Moving : InfiniteAnimationPolicy {
        override suspend fun <R> onInfiniteOperation(block: suspend () -> R): R = block()
    }

    @get:Rule
    val compose = createComposeRule(Moving)

    private inner class TestTime : CallTime {
        override val now: Double get() = 1.8e12 + compose.mainClock.currentTime
        override fun after(ms: Double, then: () -> Unit) = CallTimer()
    }

    /** The player goes on to the next file. */
    private fun ChunkQueue.nextPiece() {
        engine.at = engine.at.first + 1 to 0.1
        tick()
    }

    private class Engine : QueueEngine {
        var at = 0 to 0.0
        override var listener: QueueEngine.Listener? = null
        override fun load(urls: List<String>, index: Int, offset: Double) = Unit
        override fun add(url: String) = Unit
        override fun removeAt(index: Int) = Unit
        override fun seek(index: Int, offset: Double) = Unit
        override fun play(rate: Float) = Unit
        override fun pause() = Unit
        override fun setRate(rate: Float) = Unit
        override fun clear() = Unit
        override fun position(): Pair<Int, Double>? = at
    }

    private val engine = Engine()
    private val queue = ChunkQueue(engine)
    private val answers = ArrayList<(FloatArray?) -> Unit>()

    /** When the sound began, or null while nothing sounds. */
    private var since: Double? = null
    private val time = TestTime()
    private var turn by mutableStateOf(
        VoiceTurnController.Snapshot(state = State.PLAYING, closing = Closing.NOTING, replyContent = "Sleep well.", lastReplyNodeId = 101),
    )
    private var player by mutableStateOf(ChunkQueue.Snapshot())
    private var atEnd by mutableStateOf(false)
    private var speaksLive = true
    private var playsAtOnce = true
    private var hasEnough = true

    /** Something that does nothing: no server, no microphone, no sound. */
    private fun <T> idle(type: Class<T>): T = type.cast(
        Proxy.newProxyInstance(type.classLoader, arrayOf(type)) { _, method, _ ->
            when {
                method.returnType == Boolean::class.javaPrimitiveType -> false
                method.returnType == Int::class.javaPrimitiveType -> 0
                method.returnType == Double::class.javaPrimitiveType -> 0.0
                StateFlow::class.java.isAssignableFrom(method.returnType) -> MutableStateFlow(emptyList<Any>())
                method.returnType.isInterface && method.returnType.name.startsWith("org.loore") -> idle(method.returnType)
                else -> null
            }
        },
    )!!

    /** The whole Voice screen, as the app draws it. */
    private fun model(): VoiceScreenModel {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        val voice = VoiceTurnController(
            idle(VoiceBackend::class.java), idle(VoiceRecording::class.java), idle(VoiceAudio::class.java), idle(VoiceNotices::class.java), scope,
        )
        return VoiceScreenModel(
            app, voice, VoiceApprovals(api, voice, scope), idle(VoiceScreenChecks::class.java), queue, idle(VoiceScreenHost::class.java),
            NodePrefetch(scope, fetch = { error("not fetched in this test") }), scope, parentId = null, resumeLLMId = null,
        )
    }

    private fun show(theme: ThemeChoice = ThemeChoice.DARK, whole: Boolean = false) {
        queue.load(listOf("https://x/a.mp3"), listOf(5.0), title = "Voice", source = ChunkQueue.Source.Voice)
        queue.wave = ReplyWave(
            time, files = { queue.entries.map { it.url } }, isOn = { speaksLive }, hasAll = { hasEnough },
            sounding = { since?.let { ReplyWave.Sounding(engine.at.first, time.now - it) } },
            read = { _, done ->
                answers += done
                return@ReplyWave {}
            },
        )
        player = queue.state.value.copy(playing = playsAtOnce)
        val model = model()
        compose.mainClock.autoAdvance = false
        compose.setContent {
            LooreTheme(theme) {
                if (whole) {
                    val state = VoiceScreenState(
                        turn = turn, screen = VoiceScreenModel.ScreenState(recoveryChecked = true, availabilityChecked = true), aiBlock = null,
                        online = true, showsGleanButton = false, canGlean = false, gleanLabel = "", gleanHint = "", player = player, atEnd = atEnd,
                    )
                    return@LooreTheme VoiceScreenContent(state, model, level = 0f, live = { turn, question ->
                        LiveRecording(turn, live, liveWave, question, LiveActions({}, {}, {}, {}, {}))
                    })
                }
                Column(Modifier.fillMaxSize().background(Loore.colors.bgDeep).padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    PlaybackPicture(player, queue, atEnd)
                    PulsingDot(Modifier.testTag("below"))
                }
            }
        }
        pass(100)
    }

    private fun pass(ms: Long) {
        compose.mainClock.advanceTimeBy(ms)
        compose.waitForIdle()
    }

    private fun isLine() = compose.onAllNodesWithTag("voice.playback.line").fetchSemanticsNodes().isNotEmpty()
    private fun isPulse() = compose.onAllNodesWithTag("voice.playback.bars").fetchSemanticsNodes().isNotEmpty()

    /** By turns 0.6 s of a loud voice and 0.6 s of a quiet one, with a short pause after each. */
    private fun voice(sample: Int): Float {
        val at = sample.toDouble() / CallVoice.RATE
        val loud = when (at % 1.4) {
            in 0.0..0.6 -> 0.8
            in 0.7..1.3 -> 0.08
            else -> 0.0
        }
        return (loud * (0.55 + 0.45 * sin(2 * PI * 3.1 * at)) * sin(2 * PI * 170 * at)).toFloat()
    }

    private fun sound() = ReplyWave.pointsOf(FloatArray(8 * CallVoice.RATE) { voice(it) })

    private fun theSoundIsKnown() {
        since = time.now
        answers.removeAt(0)(sound())
        pass(100)
    }

    /** At rest from the beginning; the pulse only when Loore speaks and nothing is read yet. */
    @Test
    fun theLineComesWithTheSoundAndNothingBelowMoves() {
        show()
        assertTrue("it rests at first", isLine() && !isPulse())
        val below = compose.onNodeWithTag("below").getUnclippedBoundsInRoot().top.value
        pass(3000)
        assertTrue("the player loads", isLine() && !isPulse())
        since = time.now
        pass(1000)
        assertTrue("never a line that lies flat while Loore speaks", isPulse() && !isLine())
        assertEquals(below, compose.onNodeWithTag("below").getUnclippedBoundsInRoot().top.value, 0.5f)
        theSoundIsKnown()
        assertTrue("in the pulse's place", isLine() && !isPulse())
        assertEquals(below, compose.onNodeWithTag("below").getUnclippedBoundsInRoot().top.value, 0.5f)
    }

    @Test
    fun whereTheSoundCantBeHadThereIsThePulse() {
        show()
        answers.removeAt(0)(null)
        pass(100)
        assertTrue(isPulse() && !isLine())
        pass(3000)
        assertTrue(isPulse() && !isLine())
    }

    /** The player loads: the file is read as soon as it has enough, though nothing else on the screen changes. */
    @Test
    fun theSoundComesFirst() {
        hasEnough = false
        playsAtOnce = false
        show()
        pass(2000)
        assertTrue(answers.isEmpty())
        hasEnough = true
        pass(500)
        assertEquals(1, answers.size)
    }

    /** A later piece that takes long: the line rests for three seconds of it, then there is the pulse until it is read. */
    @Test
    fun aLaterPieceRestsForAMomentOnly() {
        show()
        theSoundIsKnown()
        hasEnough = false
        queue.append("https://x/b.mp3", 60.0)
        queue.nextPiece()
        player = queue.state.value.copy(playing = true, time = 5.1)
        pass(2500)
        assertTrue(isLine() && !isPulse())
        pass(1000)
        assertTrue(isPulse() && !isLine())
        hasEnough = true
        pass(500)
        answers.removeAt(0)(sound())
        pass(100)
        assertTrue(isLine() && !isPulse())
    }

    /** An account without live: the page is the one it always was, and nothing is read a second time. */
    @Test
    fun withoutLiveThePulseIsAsItWas() {
        speaksLive = false
        show()
        pass(1000)
        assertTrue(isPulse() && !isLine())
        assertTrue(answers.isEmpty())
    }

    /** A usual reply too, and before Play is pressed: the line is there and lies still. */
    @Test
    fun aReplyThatWaitsForPlayShowsTheLineAtRest() {
        turn = turn.copy(closing = Closing.NONE)
        playsAtOnce = false
        show()
        pass(2000)
        assertTrue(isLine() && !isPulse())
        answers.removeAt(0)(sound())
        pass(100)
        assertTrue(isLine() && !isPulse())
        atEnd = true
        pass(3100)
        assertTrue("one that is over doesn't", isPulse() && !isLine())
    }

    @Test
    fun pausedTheLineStaysAndThreeSecondsAfterTheEndThePageIsAsToday() {
        show()
        theSoundIsKnown()
        pass(1000)
        since = null
        player = player.copy(playing = false)
        pass(10_000)
        assertTrue("paused", isLine())
        player = player.copy(playing = true)
        pass(500)
        assertTrue("it goes on", isLine())
        player = player.copy(playing = false)
        atEnd = true
        pass(2500)
        assertTrue("the last sound is on its way out", isLine())
        pass(1000)
        assertTrue(isPulse() && !isLine())
    }

    /** What is loud stands high, what is quiet low, in the picture itself; and paused it lies flat. */
    @Test
    fun theLineIsTheSound() = draw("usual", ThemeChoice.DARK)

    @Test
    fun andOnPaper() = draw("usual-light", ThemeChoice.LIGHT)

    @Test
    @Config(qualifiers = "w320dp-h568dp-xhdpi")
    fun andOnTheSmallestScreen() = draw("small", ThemeChoice.DARK)

    private fun draw(name: String, theme: ThemeChoice) {
        turn = turn.copy(replyContent = "The question about the garden is still open. Sleep well.")
        show(theme, whole = true)
        theSoundIsKnown()
        // After 5.55 s a quiet part has just been said, and before it a loud one.
        pass(((since!! + 5550) - time.now).toLong())
        player = player.copy(time = 5.5, total = 8.0)
        pass(20)
        val playing = picture()
        write("playing-$name")
        // The dot is 14 dp from the right end, and 0.14 dp are a millisecond.
        val scale = playing.width / compose.onNodeWithTag("voice.playback.line").getUnclippedBoundsInRoot().let { (it.right - it.left).value }
        fun height(ago: IntRange): Int {
            val end = playing.width - 14 * scale
            return heightOf(playing, (end - ago.last * 0.14f * scale).toInt(), (end - ago.first * 0.14f * scale).toInt())
        }
        val quiet = height(230..520)
        val loud = height(760..1000)
        assertTrue("quiet $quiet, loud $loud of ${playing.height}", quiet > 4 * scale && loud > 2 * quiet)

        since = null
        player = player.copy(playing = false)
        pass(4000)
        val paused = picture()
        write("paused-$name")
        val rest = heightOf(paused, paused.width / 3, paused.width / 2)
        assertTrue("at rest: $rest", rest <= 4 * scale)
    }

    // The place of the line

    private val live = LiveState(
        LiveState.Phase.LIVE,
        CallPicture(
            CallPicture.State.SPEAKING, muted = false, blocked = null, words = null, loore = "What about the garden?", note = null, over = null, node = null,
        ),
    )
    private val liveWave = CallWave(time)

    /** From the upper edge of the screen to where the line, or the pulse, rests. */
    private fun rest(tag: String): Float {
        val box = compose.onNodeWithTag(tag).getUnclippedBoundsInRoot()
        // As the drawn pulse's flat ends: 81.6 of 168.
        return box.top.value + (box.bottom - box.top).value * 81.6f / 168
    }

    private fun isInView(tag: String) {
        val screen = compose.onNodeWithTag("voice.screen").getUnclippedBoundsInRoot()
        val box = compose.onNodeWithTag(tag).getUnclippedBoundsInRoot()
        assertTrue("$tag from ${box.top} to ${box.bottom} on a screen of ${screen.bottom}", box.top >= screen.top && box.bottom <= screen.bottom)
    }

    /** From live over Stop to the closing words and their end: the line's middle doesn't move. */
    private fun staysInItsPlace(name: String, words: String = "The question about the garden is still open. Sleep well.", within: Float = 1f) {
        turn = VoiceTurnController.Snapshot(state = State.RECORDING, isLive = true)
        show(whole = true)
        val sound = sound()
        since = time.now
        // What the live line had heard of Loore: the last 170 ms at each look.
        liveWave.latest = { count ->
            val end = ((time.now - since!!) * CallVoice.RATE / 1000).toInt()
            FloatArray(count) { i -> (end - count + i).let { if (it < 0) 0f else voice(it) } }
        }
        liveWave.shownAt() // The drawn pulse goes out from here on, not only when the picture is taken.
        repeat(170) {
            compose.mainClock.advanceTimeBy(20)
            liveWave.look()
        }
        pass(20)
        val there = rest("voice.live.sound")
        val before = compose.onRoot().captureToImage().asAndroidBitmap()

        turn = VoiceTurnController.Snapshot(state = State.STOPPING, isLive = true, closes = true)
        pass(100)
        assertEquals("after Stop", there, rest("voice.pulse"), within)
        isInView("voice.record")
        turn = VoiceTurnController.Snapshot(closing = Closing.NOTING)
        pass(100)
        assertEquals("ready", there, rest("voice.pulse"), within)

        since = null
        turn = VoiceTurnController.Snapshot(state = State.PLAYING, closing = Closing.NOTING, replyContent = words, lastReplyNodeId = 101)
        pass(100)
        assertEquals("at rest", there, rest("voice.playback.line"), within)
        since = time.now
        answers.removeAt(0)(sound)
        pass(3400)
        assertEquals("speaking", there, rest("voice.playback.line"), within)
        isInView("voice.playPause")
        isInView("voice.continue")
        isInView("voice.closing.noting")
        val player = compose.onNodeWithTag("voice.playPause").getUnclippedBoundsInRoot().top
        val under = player - compose.onNodeWithTag("voice.playback.line").getUnclippedBoundsInRoot().bottom
        assertTrue("the player is right under it: $under", under.value in -1f..12f)
        beside(before, compose.onRoot().captureToImage().asAndroidBitmap(), name)

        this.player = this.player.copy(playing = false)
        atEnd = true
        pass(3200)
        assertEquals("over", there, rest("voice.pulse"), within)
        assertEquals("the player doesn't move", player.value, compose.onNodeWithTag("voice.playPause").getUnclippedBoundsInRoot().top.value, 0.5f)
    }

    @Test
    fun theLineStaysWhereTheLiveConversationHadIt() = staysInItsPlace("usual")

    @Test
    @Config(qualifiers = "w320dp-h568dp-xhdpi")
    fun alsoOnTheSmallestScreen() = staysInItsPlace("small")

    /** Longer than their room, the words scroll in it. */
    @Test
    @Config(qualifiers = "w320dp-h568dp-xhdpi")
    fun alsoUnderLongWords() {
        staysInItsPlace("small-long", LONG_WORDS)
        val words = compose.onNodeWithTag("voice.closing.text")
        val range = words.fetchSemanticsNode().config[SemanticsProperties.VerticalScrollAxisRange]
        assertTrue("they are longer than their room", range.maxValue() > 0)
        scrollToTheEnd(words)
        assertEquals("and can be read to their end", range.maxValue(), range.value(), 1f)
    }

    /** (The test holds the clock, so `performScrollTo` can't be used.) */
    private fun scrollToTheEnd(node: SemanticsNodeInteraction) {
        val scroll = node.fetchSemanticsNode().config[SemanticsActions.ScrollBy].action!!
        compose.runOnUiThread { scroll(0f, 10_000f) }
        pass(3000)
    }

    /** With large text short words move nothing; long ones push the line down, and the page scrolls: all can be read. */
    @Test
    fun withLargeTextTheLineStaysToo() {
        RuntimeEnvironment.setFontScale(1.3f)
        staysInItsPlace("large", within = 3f)
    }

    /** The largest text on a low screen. */
    @Test
    @Config(qualifiers = "w360dp-h480dp-xhdpi")
    fun largeWordsAreNotSqueezed() {
        RuntimeEnvironment.setFontScale(2f)
        turn = turn.copy(replyContent = LONG_WORDS)
        show(whole = true)
        val words = compose.onNodeWithTag("voice.closing.text")
        assertFalse("no scroll inside the scroll", SemanticsProperties.VerticalScrollAxisRange in words.fetchSemanticsNode().config)
        // Eight sentences on this width at twice the size are more than eight lines.
        val box = words.getUnclippedBoundsInRoot()
        assertTrue("whole: ${box.bottom - box.top}", (box.bottom - box.top).value > 8 * 40)
        val noting = compose.onNodeWithTag("voice.closing.noting").getUnclippedBoundsInRoot()
        val line = compose.onNodeWithTag("voice.playback.line").getUnclippedBoundsInRoot()
        assertTrue("one below the other", noting.top >= box.bottom && line.top >= noting.bottom)
        // The page's own scroll is the only one there is.
        scrollToTheEnd(compose.onNode(hasScrollAction()))
        compose.onNodeWithTag("voice.continue").assertIsDisplayed()
    }

    @Test
    @Config(qualifiers = "w360dp-h500dp-xhdpi")
    fun alsoWhereTheSoundHasLessRoom() = staysInItsPlace("low")

    /** While Loore thinks about a usual reply, too. */
    @Test
    fun theUsualReplyIsInTheSamePlace() {
        turn = VoiceTurnController.Snapshot(state = State.RECORDING, isLive = true)
        show(whole = true)
        val there = rest("voice.live.sound")
        turn = VoiceTurnController.Snapshot(state = State.AWAITING_AUDIO)
        pass(100)
        assertEquals(there, rest("voice.pulse"), 1f)
        turn = VoiceTurnController.Snapshot(state = State.PLAYING, replyContent = "A usual reply.", lastReplyNodeId = 101)
        pass(100)
        assertEquals(there, rest("voice.playback.line"), 1f)
    }

    /** Without live the pages are centred, and the bars have their own room. */
    @Test
    fun withoutLiveNothingHasMoved() {
        speaksLive = false
        turn = VoiceTurnController.Snapshot(state = State.PLAYING, replyContent = "A usual reply.", lastReplyNodeId = 101)
        show(whole = true)
        val pulse = compose.onNodeWithTag("voice.pulse").getUnclippedBoundsInRoot()
        val bars = compose.onNodeWithTag("voice.playback.bars").getUnclippedBoundsInRoot()
        val play = compose.onNodeWithTag("voice.playPause").getUnclippedBoundsInRoot()
        val goOn = compose.onNodeWithTag("voice.continue").getUnclippedBoundsInRoot()
        assertEquals(32f, (bars.top - pulse.bottom).value, 0.5f)
        assertEquals(24f, (play.top - bars.bottom).value, 0.5f)
        val screen = compose.onNodeWithTag("voice.screen").getUnclippedBoundsInRoot()
        assertEquals("centred", (pulse.top - screen.top).value, (screen.bottom - goOn.bottom).value, 1f)
    }

    private companion object {
        val LONG_WORDS = List(8) { "The question about the garden is still open." }.joinToString(" ")
    }

    /** Both pages side by side, with a thin line through the live one's rest. */
    private fun beside(before: Bitmap, after: Bitmap, name: String) {
        val dir = System.getenv("LOORE_SNAPSHOT_DIR")?.takeIf { it.isNotEmpty() } ?: return
        val both = Bitmap.createBitmap(before.width + after.width + 20, before.height, Bitmap.Config.ARGB_8888)
        val canvas = android.graphics.Canvas(both)
        canvas.drawColor(android.graphics.Color.DKGRAY)
        canvas.drawBitmap(before.copy(Bitmap.Config.ARGB_8888, false), 0f, 0f, null)
        canvas.drawBitmap(after.copy(Bitmap.Config.ARGB_8888, false), before.width + 20f, 0f, null)
        File(dir).mkdirs()
        File(dir, "android-live-and-closing-$name.png").outputStream().use { both.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun picture(): Bitmap = compose.onNodeWithTag("voice.playback.line").captureToImage().asAndroidBitmap().copy(Bitmap.Config.ARGB_8888, false)

    /** From the highest to the lowest place between two x where the line itself stands, not its glow. */
    private fun heightOf(bitmap: Bitmap, from: Int, to: Int): Int {
        val ground = bitmap.getPixel(2, 2)
        fun differs(x: Int, y: Int): Boolean {
            val p = bitmap.getPixel(x, y)
            return listOf(16, 8, 0).sumOf { abs((p shr it and 0xff) - (ground shr it and 0xff)) } > 60
        }
        val rows = (0 until bitmap.height).filter { y -> (from until to).any { x -> differs(x, y) } }
        return if (rows.isEmpty()) 0 else rows.last() - rows.first() + 1
    }

    /** The whole screen, when somebody wants to look at it. */
    private fun write(name: String) {
        val dir = System.getenv("LOORE_SNAPSHOT_DIR")?.takeIf { it.isNotEmpty() } ?: return
        val bitmap = compose.onRoot().captureToImage().asAndroidBitmap()
        File(dir).mkdirs()
        File(dir, "android-closing-line-$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }
}
