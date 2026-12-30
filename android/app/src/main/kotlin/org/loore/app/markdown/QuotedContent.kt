package org.loore.app.markdown

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.PickVerdict
import org.loore.core.feature.QuoteActions
import org.loore.core.markdown.ArtifactPlaceholder
import org.loore.core.markdown.ContentSegment
import org.loore.core.markdown.ContentSegmenter
import org.loore.core.markdown.InlineArtifacts
import org.loore.core.model.GleanSources
import org.loore.core.model.QuoteData
import org.loore.core.model.QuotedExternal
import org.loore.core.model.SpokenOver
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.state.ToastCenter
import org.loore.core.text.LooreDateFormat

/**
 * What a reference card in a reply needs for its owner's actions: who is
 * signed in, the reply it sits in, and how to open the reference's page.
 * Without it (cards in lists) the card has no actions.
 */
class QuoteHost(
    val api: ApiClient,
    val toasts: ToastCenter,
    val userId: Int?,
    val nodeId: Int?,
    val openReference: (Int) -> Unit,
)

val LocalQuoteHost = staticCompositionLocalOf<QuoteHost?> { null }

/**
 * A node's content (web `QuotedContent`, `QuotedContentView.swift`): the
 * guidance markers applied, then split on the quote markers and
 * placeholders; each text piece is its own markdown document. With [quotes]
 * (the focal node's `resolve-quotes`), `{quote:N}` is "Quoted from @user"
 * with the entry's first 250 characters, and `{quote_ext:N}` a saved
 * reference's card with its owner's actions; until they load, "Loading
 * quote…". Without them (cards in lists) a marker is a plain card. With
 * [context] (a system prompt's `context_artifacts`) `{user_*}` is a
 * collapsed card with the text the model received.
 */
@Composable
fun QuotedContent(
    content: String,
    style: MarkdownStyle,
    onLink: (String) -> Unit,
    shareGuidance: String? = null,
    externalGuidance: String? = null,
    quotes: QuoteData? = null,
    context: JsonObject? = null,
) {
    val segments = remember(content, shareGuidance, externalGuidance) {
        ContentSegmenter.segments(ContentSegmenter.applyGuidance(content, shareGuidance, externalGuidance))
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        for (segment in segments) {
            when (segment) {
                is ContentSegment.Text -> if (segment.markdown.isNotBlank()) MarkdownView(segment.markdown, style, onLink)
                is ContentSegment.Quote -> when {
                    quotes == null -> MarkerCard("Quoted entry", "Open") { onLink("/node/${segment.id}") }
                    !quotes.loaded -> Chip("Loading quote…")
                    else -> {
                        val quote = quotes.quotes[segment.id]
                        when {
                            quote == null -> Chip("[Quoted node inaccessible]")
                            quote.deleted -> Chip("[Quoted node deleted]")
                            else -> QuoteCard("Quoted from @${quote.username ?: ""}", quote.excerpt, quote.parts) { onLink("/node/${quote.id}") }
                        }
                    }
                }
                is ContentSegment.ExternalQuote -> when {
                    quotes == null -> MarkerCard("Saved reference", null, null)
                    !quotes.loaded -> Chip("Loading quote…")
                    else -> quotes.external[segment.id]?.let { ExternalCard(it, onLink) } ?: Chip("[Quoted reference inaccessible]")
                }
                is ContentSegment.Artifact ->
                    if (context == null) MarkerCard(segment.placeholder.label, null, null) else InlineArtifactSection(segment.placeholder, context, onLink)
            }
        }
    }
}

@Composable
private fun Chip(text: String) {
    Text(text, style = LooreType.sans(13f), color = Loore.colors.textMuted, modifier = Modifier.padding(vertical = 4.dp).testTag("quote.chip"))
}

@Composable
private fun QuoteCard(heading: String, text: String, parts: SpokenOver?, onOpen: () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    Column(
        Modifier.fillMaxWidth().background(c.bgDeep, shape).border(1.dp, c.border, shape)
            .clickable(role = Role.Button, onClick = onOpen).padding(horizontal = 14.dp, vertical = 10.dp).testTag("quote.card"),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(heading, style = LooreType.meta, color = c.accent)
        if (parts == null) {
            Text(text, style = LooreType.sans(14f), color = c.textSecondary)
        } else {
            SpokenOverAnswer(parts, gap = 9.6.dp) { part, isNeverSaid ->
                Text(part, style = LooreType.sans(14f), color = if (isNeverSaid) c.textNeverSaid else c.textSecondary)
            }
        }
    }
}

/**
 * A saved reference or a gleaning's pick (port of `ExternalQuoteBubble`):
 * byline, 500 characters, "Twitter ↗" / "Open original ↗". For its owner:
 * the card opens the reference's page; opening the original marks it read;
 * ⊕/⊖ and "Mark as read"; on a gleaning's pick the pick's verdict pair and
 * the bookmark that saves it to the references instead of ⊕/⊖.
 */
@Composable
private fun ExternalCard(quote: QuotedExternal, onLink: (String) -> Unit) {
    val c = Loore.colors
    val host = LocalQuoteHost.current
    val scope = rememberCoroutineScope()
    val shape = RoundedCornerShape(LooreRadius.small)
    val mine = host != null && host.userId != null && quote.userId == host.userId
    val pick = mine && host?.nodeId != null && quote.recommendationKind in GleanSources.pickKinds
    var readAt by remember(quote.id, quote.readAt) { mutableStateOf(quote.readAt) }
    var feedback by remember(quote.id, quote.feedback) { mutableStateOf(quote.feedback) }
    var saved by remember(quote.id, quote.saved) { mutableStateOf(quote.saved == true) }
    var busy by remember { mutableStateOf(false) }
    fun setRead(want: Boolean, via: String? = null) {
        val h = host ?: return
        if (busy) return
        busy = true
        scope.launch {
            try {
                readAt = QuoteActions.setRead(h.api, quote.id, want, h.nodeId, via)
            } catch (e: ApiError) {
                h.toasts.show(QuoteActions.READ_FAILED, 4.0)
            }
            busy = false
        }
    }
    Column(Modifier.fillMaxWidth()) {
        Column(
            Modifier.fillMaxWidth().background(c.bgDeep, shape).border(1.dp, c.border, shape)
                .then(if (mine) Modifier.clickable(role = Role.Button) { host?.openReference(quote.id) } else Modifier)
                .padding(horizontal = 14.dp, vertical = 10.dp)
                .testTag("quote.external"),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            val (name, handle) = quote.byline
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                name?.let { Text(it, style = LooreType.sans(13.6f, FontWeight.Normal), color = c.textPrimary) }
                handle?.let { Text(it, style = LooreType.sans(13f), color = c.textMuted) }
                quote.postedAt?.let { Text("· ${LooreDateFormat.date(it, relative = false)}", style = LooreType.sans(13f), color = c.textMuted) }
            }
            if (quote.content.isNotEmpty()) Text(quote.excerpt, style = LooreType.sans(14f), color = c.textSecondary)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
                itemVerticalAlignment = Alignment.CenterVertically) {
                quote.url?.takeIf { it.isNotEmpty() }?.let { url ->
                    Text(
                        if (quote.isTweet) "Twitter ↗" else "Open original ↗",
                        style = LooreType.meta, color = c.accent,
                        modifier = Modifier.clickable(role = Role.Button) {
                            onLink(url)
                            // Opening the post is reading it.
                            if (mine) setRead(true, via = "open")
                        }.padding(vertical = 6.dp),
                    )
                }
                if (mine && !pick && host != null) {
                    VerdictPair(feedback, "Good quote", "Bad quote") { tapped ->
                        scope.launch {
                            try {
                                val answer = QuoteActions.setFeedback(host.api, quote.id, QuoteActions.nextFeedback(feedback, tapped), host.nodeId)
                                feedback = answer.feedback
                                if (answer.readAt != null && readAt == null) readAt = answer.readAt
                            } catch (e: ApiError) {
                                host.toasts.show(QuoteActions.FEEDBACK_FAILED, 4.0)
                            }
                        }
                    }
                }
                if (mine) {
                    Text(
                        if (readAt != null) "Mark as unread" else "Mark as read",
                        style = LooreType.meta, color = c.textMuted,
                        modifier = Modifier.clickable(role = Role.Button, enabled = !busy) { setRead(readAt == null) }
                            .padding(vertical = 6.dp).testTag("quote.read"),
                    )
                    if (pick && host != null) {
                        Text(
                            if (saved) "★" else "☆",
                            style = LooreType.sans(15f), color = if (saved) c.accent else c.textMuted,
                            modifier = Modifier.clickable(role = Role.Button) {
                                scope.launch {
                                    try {
                                        saved = QuoteActions.setSaved(host.api, quote.id, !saved)
                                    } catch (e: ApiError) {
                                        host.toasts.show(e.userMessage(QuoteActions.SAVE_FAILED), 4.0)
                                    }
                                }
                            }.semantics { contentDescription = if (saved) QuoteActions.SAVED_LABEL else QuoteActions.SAVE_LABEL }
                                .padding(6.dp),
                        )
                    }
                    if (!pick && feedback == null && quote.ratedBeforeVerdict != null) {
                        Text("You rated this ${quote.ratedBeforeVerdict} on ${LooreDateFormat.date(quote.ratedBeforeAt, relative = false)}",
                            style = LooreType.meta, color = c.textMuted)
                    }
                }
            }
        }
        if (pick && host != null) {
            val nodeId = host.nodeId ?: return@Column
            PickVerdictRow(host, nodeId, quote) { answer ->
                feedback = answer.feedback
                if (answer.readAt != null && readAt == null) readAt = answer.readAt
            }
        }
    }
}

/** ⊕ ⊖ for a verdict: the lit one is the current verdict. */
@Composable
private fun VerdictPair(value: String?, goodLabel: String, badLabel: String, onTap: (String) -> Unit) {
    val c = Loore.colors
    Row {
        for ((kind, label) in listOf("good" to goodLabel, "bad" to badLabel)) {
            val lit = value == kind
            Text(
                if (kind == "good") "⊕" else "⊖",
                style = LooreType.sans(17f, if (lit) FontWeight.Bold else FontWeight.Light),
                color = if (lit) c.accent else c.textMuted,
                modifier = Modifier.clickable(role = Role.Button) { onTap(kind) }
                    .semantics { contentDescription = if (lit) "$label, chosen" else label }
                    .padding(horizontal = 6.dp, vertical = 4.dp),
            )
        }
    }
}

/**
 * A gleaning pick's verdicts (port of `PickVerdictView`, #502): one pair
 * "Good pick / Bad pick" at rest; a verdict opens it into "The intro ⊕ ⊖
 * The tweet ⊕ ⊖". The glyphs show what the server answered.
 */
@Composable
private fun PickVerdictRow(host: QuoteHost, nodeId: Int, quote: QuotedExternal, onAnswer: (PickVerdict.Answer) -> Unit) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    var marks by remember(quote.id) { mutableStateOf(PickVerdict.Marks(quote.introVerdict, quote.feedback)) }
    var saving by remember { mutableStateOf(false) }
    val noun = GleanSources.pickNounForKind(quote.recommendationKind)
    fun choose(subject: PickVerdict.Subject, value: String) {
        if (saving) return
        saving = true
        scope.launch {
            try {
                val answer = PickVerdict.send(host.api, nodeId, quote.id, PickVerdict.body(subject, value, marks))
                marks = PickVerdict.Marks(answer.introVerdict, answer.feedback)
                onAnswer(answer)
            } catch (e: ApiError) {
                host.toasts.show(QuoteActions.VERDICT_FAILED, 4.0)
            }
            saving = false
        }
    }
    @Composable
    fun pair(subject: PickVerdict.Subject) {
        Row {
            for (value in listOf("good", "bad")) {
                val lit = marks.value(subject) == value
                Text(
                    if (value == "good") "⊕" else "⊖",
                    style = LooreType.sans(17f, if (lit) FontWeight.Bold else FontWeight.Light),
                    color = if (lit) c.accent else c.textMuted,
                    modifier = Modifier.clickable(role = Role.Button) { choose(subject, value) }
                        .semantics { contentDescription = PickVerdict.label(subject, value, noun) }
                        .padding(horizontal = 6.dp, vertical = 4.dp),
                )
            }
        }
    }
    FlowRow(Modifier.padding(top = 4.dp).testTag("quote.pickVerdict"), horizontalArrangement = Arrangement.spacedBy(10.dp),
        itemVerticalAlignment = Alignment.CenterVertically) {
        if (marks.opened) {
            for (subject in listOf(PickVerdict.Subject.INTRO, PickVerdict.Subject.TWEET)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(PickVerdict.partTitle(subject, noun), style = LooreType.meta, color = c.textMuted)
                    pair(subject)
                }
            }
        } else {
            pair(PickVerdict.Subject.PICK)
        }
        val verdict = quote.ratedBeforeVerdict
        if (verdict != null && marks.tweet == null) {
            Text("You rated this $noun $verdict on ${LooreDateFormat.date(quote.ratedBeforeAt, relative = false)}", style = LooreType.meta, color = c.textMuted)
        }
    }
}

/** `{user_<kind>}`: a collapsed card that expands to the text the model received (the web's `InlineArtifactSection`). */
@Composable
private fun InlineArtifactSection(placeholder: ArtifactPlaceholder, context: JsonObject, onLink: (String) -> Unit) {
    val c = Loore.colors
    var expanded by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(6.dp)
    @Composable
    fun container(content: @Composable () -> Unit) {
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min).background(c.bgDeep, shape).border(1.dp, c.border, shape).testTag("quote.artifact")) {
            Box(Modifier.width(3.dp).fillMaxHeight().background(c.accent))
            Column(Modifier.weight(1f)) { content() }
        }
    }
    @Composable
    fun header(chevron: String, text: String, onClick: (() -> Unit)?) {
        Row(
            Modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(role = Role.Button, onClick = onClick) else Modifier)
                .padding(horizontal = 12.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(chevron, style = LooreType.sans(11.2f), color = c.textMuted)
            Text(text, style = LooreType.sans(13.6f, FontWeight.Medium), color = c.textSecondary)
        }
    }
    if (placeholder == ArtifactPlaceholder.RECENT_RAW) {
        val raw = InlineArtifacts.recentRaw(context)
        if (raw == null) Chip(InlineArtifacts.unavailable(placeholder)) else container { header("■", "${placeholder.label} — ${InlineArtifacts.rangeText(raw)}", null) }
        return
    }
    val artifact = InlineArtifacts.versioned(context, placeholder)
    if (artifact == null) {
        Chip(InlineArtifacts.unavailable(placeholder))
        return
    }
    container {
        header(if (expanded) "▼" else "▶", InlineArtifacts.headerLabel(placeholder, artifact)) { expanded = !expanded }
        if (expanded) {
            Box(Modifier.fillMaxWidth().height(1.dp).background(c.border))
            Box(Modifier.padding(12.dp)) {
                MarkdownView(artifact.content, MarkdownStyle(fontSize = 14.4f, lineHeight = 1.6f, paragraphMargin = 0.3f), onLink)
            }
        }
    }
}

@Composable
private fun MarkerCard(title: String, action: String?, onClick: (() -> Unit)?) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    var m = Modifier.fillMaxWidth().background(c.bgDeep, shape).border(1.dp, c.border, shape)
    if (onClick != null) m = m.clickable(role = Role.Button, onClick = onClick)
    Column(m.padding(horizontal = 14.dp, vertical = 10.dp)) {
        Text(title, style = LooreType.sans(13.6f), color = c.textSecondary)
        if (action != null) Text(action, style = LooreType.meta, color = c.accent)
    }
}
