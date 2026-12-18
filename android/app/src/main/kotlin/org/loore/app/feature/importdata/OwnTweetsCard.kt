package org.loore.app.feature.importdata

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.state.rememberKept
import org.loore.core.feature.ImportModel
import org.loore.core.feature.OwnTweets
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.JsText

/**
 * Above the file importers (A.184; web `OwnTweetsCard` / `OwnTweetsHint`,
 * the iPhone's `OwnTweetsCard`): "Your tweets from the Community Archive" for
 * an account whose X account Loore knows, else the line pointing to Connect X.
 * Import screen only (not Welcome). [onReferencesSources] opens References'
 * "Add from other sources", where the Community Archive card saves tweets as
 * references.
 */
@Composable
fun OwnTweetsOffer(app: AppState, onReferencesSources: () -> Unit) {
    val user by app.user.collectAsState()
    when (val offer = OwnTweets.offer(user?.ownTweetsHandle, signedIn = user != null)) {
        is OwnTweets.Offer.Card -> OwnTweetsCard(app, offer.handle, onReferencesSources)
        OwnTweets.Offer.Hint -> OwnTweetsHint { app.open(AppRoute.Account("x")) }
        OwnTweets.Offer.Nothing -> Unit
    }
}

@Composable
private fun OwnTweetsFrame(tag: String, content: @Composable () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.card)
    Column(
        Modifier.padding(bottom = 19.2.dp).fillMaxWidth().background(c.bgCard, shape).border(1.dp, c.border, shape)
            .padding(vertical = 20.dp, horizontal = 24.dp).testTag(tag),
    ) {
        Text(OwnTweets.TITLE, style = LooreType.serif(19.2f), color = c.textPrimary, modifier = Modifier.padding(bottom = 6.dp).semantics { heading() })
        content()
    }
}

/** "Fetch my tweets": the server reads them (`ImportModel.fetchOwnTweets`); the X archive's confirm dialog opens with the result. */
@Composable
private fun OwnTweetsCard(app: AppState, handle: String, onReferencesSources: () -> Unit) {
    val c = Loore.colors
    val context = LocalContext.current
    val workRoot = remember(context) { importWorkRoot(context) }
    val model = rememberKept("import") { scope -> ImportModel(app, scope, workRoot) }
    val s by model.state.collectAsState()
    OwnTweetsFrame("import.ownTweets") {
        LinkedHelp(OwnTweets.EXPLAINED_LEAD, OwnTweets.EXPLAINED_LINK, OwnTweets.EXPLAINED_TAIL, "import.ownTweetsExplained", onReferencesSources)
        HelpText(OwnTweets.source(handle), "import.ownTweetsSource")
        if (s.fetchingOwnTweets) {
            Row(
                Modifier.background(c.accent, RoundedCornerShape(LooreRadius.control)).padding(vertical = 10.dp, horizontal = 18.dp)
                    .semantics(mergeDescendants = true) {}.testTag("import.ownTweetsFetch"),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                CircularProgressIndicator(Modifier.size(12.dp), color = c.bgDeep, strokeWidth = 1.5.dp)
                Text(
                    OwnTweets.READING + if (s.ownTweetsRead > 0) " ${JsText.localeNumber(s.ownTweetsRead)}" else "",
                    style = LooreType.button, color = c.bgDeep,
                )
            }
        } else {
            LooreButton(
                OwnTweets.BUTTON, { model.launch { fetchOwnTweets() } }, kind = ButtonKind.FILLED,
                enabled = !s.busy && s.analysis == null, modifier = Modifier.testTag("import.ownTweetsFetch"),
            )
        }
        s.ownTweetsMessage?.let {
            Text(
                it, style = LooreType.sans(13.6f), color = c.accent,
                modifier = Modifier.padding(top = 10.dp).semantics { liveRegion = LiveRegionMode.Polite }.testTag("import.ownTweetsMessage"),
            )
        }
    }
}

/** In the card's place when Loore knows no X account of the person's: the link opens Account, where Connect X is. */
@Composable
private fun OwnTweetsHint(onAccount: () -> Unit) {
    OwnTweetsFrame("import.ownTweetsHint") {
        LinkedHelp(OwnTweets.HINT_LEAD, OwnTweets.HINT_LINK, OwnTweets.HINT_TAIL, "import.ownTweetsHintText", onAccount, bottom = 0)
    }
}

@Composable
private fun HelpText(text: String, tag: String) {
    Text(
        text, style = LooreType.sans(13.6f).copy(lineHeight = 21.sp), color = Loore.colors.textMuted,
        modifier = Modifier.padding(bottom = 12.dp).testTag(tag),
    )
}

/** A help line with one link in it ([link] between [lead] and [tail]). */
@Composable
internal fun LinkedHelp(lead: String, link: String, tail: String, tag: String, onLink: () -> Unit, bottom: Int = 12) {
    val c = Loore.colors
    Text(
        buildAnnotatedString {
            append(lead)
            withLink(LinkAnnotation.Clickable(tag, TextLinkStyles(SpanStyle(color = c.accent))) { onLink() }) { append(link) }
            append(tail)
        },
        style = LooreType.sans(13.6f).copy(lineHeight = 21.sp), color = c.textMuted,
        modifier = Modifier.padding(bottom = bottom.dp).testTag(tag),
    )
}

/**
 * "These are your own tweets" (web `OwnTweetsChoiceDialog`): the handle typed
 * on the Community Archive card is the person's own X account. Both choices
 * look alike (neither is the default); Back, a tap outside or Cancel saves
 * nothing. [onChoose]: true references, false entries, null Cancel.
 */
@Composable
internal fun OwnTweetsChoiceDialog(handle: String, onChoose: (Boolean?) -> Unit) {
    LooreDialog(OwnTweets.CHOICE_TITLE, onDismiss = { onChoose(null) }, tag = "import.ownTweetsChoice") {
        Text("@$handle", style = LooreType.sans(14.4f), color = Loore.colors.textMuted)
        DialogBodyText(OwnTweets.CHOICE_TEXT)
        ChoiceButton(OwnTweets.SAVE_AS_REFERENCES, OwnTweets.SAVE_AS_REFERENCES_SUB) { onChoose(true) }
        ChoiceButton(OwnTweets.IMPORT_AS_ENTRIES, OwnTweets.IMPORT_AS_ENTRIES_SUB) { onChoose(false) }
        ChoiceButton("Cancel") { onChoose(null) }
    }
}
