package org.loore.app.feature.references

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.importdata.pickedFile
import org.loore.core.feature.PdfReferenceCopy
import org.loore.core.feature.ReferencesCopy
import org.loore.core.feature.SaveLinkCopy
import org.loore.core.feature.SaveReferenceModel

/**
 * "Save a reference" (the web's `SaveReferenceModal`, the iPhone's
 * `SaveReferenceSheet`): the link field with Save first; under a hairline
 * the disclosure "Add from other sources" (Peter, 2026-12-16: "Pls move this
 * menu into the dialog that opens after clicking the plus icon"), which holds
 * the PDF part (a PDF someone else wrote, "Choose a PDF") and then the source
 * cards ([sources]). The plus opens it closed; an arrival for a source opens
 * it at that part ([SaveReferenceModel.openSources]). A save closes the sheet
 * (the toast and the card then show on References); a refusal stays under the
 * part it belongs to. Swipe down, Back or Close closes it; a typed link stays
 * for the next opening. The title row with Close stays while the rest
 * scrolls.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SaveReferenceSheet(
    model: SaveReferenceModel,
    onImportPage: () -> Unit,
    /** The account's External references switch is off ([SaveLinkCopy.referencesOff]). */
    referencesOff: Boolean = false,
    onOpenAccount: () -> Unit = {},
    /** A dialog above the sheet must be answered first (the new clipper token): no swipe or Back closes the sheet. */
    holdOpen: Boolean = false,
    /** The source cards, after the PDF part; they report their places (`x-bookmarks`, `clipper`) for an arrival. */
    sources: @Composable (onCardPlaced: (anchor: String, LayoutCoordinates) -> Unit) -> Unit = {},
) {
    val c = Loore.colors
    val s by model.state.collectAsState()
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        val file = pickedFile(context, uri)
        model.pdfPicked(file.open, file.name)
    }
    val held by rememberUpdatedState(holdOpen)
    val sheetState = rememberModalBottomSheetState(
        skipPartiallyExpanded = true,
        confirmValueChange = { it != SheetValue.Hidden || !held },
    )
    val scroll = rememberScrollState()
    // The scrolled content and the cards an arrival may ask for, as laid out.
    var content by remember { mutableStateOf<LayoutCoordinates?>(null) }
    val cards = remember { mutableMapOf<String, LayoutCoordinates>() }
    val rowInView = remember { BringIntoViewRequester() }
    val pdfInView = remember { BringIntoViewRequester() }
    // The part an arrival asked for, once the sheet is up and the X card has its status: the row and the PDF
    // part, near the top, with the least scroll (the link stays in view); a card brought to the top.
    LaunchedEffect(s.sourcesTarget, s.sourcesOpen) {
        val target = s.sourcesTarget ?: return@LaunchedEffect
        if (!s.sourcesOpen) return@LaunchedEffect
        delay(500)
        when (target) {
            SOURCES_ROW -> rowInView.bringIntoView()
            ReferencesCopy.PDF_ANCHOR -> pdfInView.bringIntoView()
            else -> {
                val box = content
                val card = cards[target]
                if (box != null && card != null && box.isAttached && card.isAttached) {
                    scroll.animateScrollTo(box.localPositionOf(card, Offset.Zero).y.toInt().coerceAtLeast(0))
                }
            }
        }
        model.sourcesTargetShown()
    }
    ModalBottomSheet(
        onDismissRequest = { if (!held) model.close() },
        sheetState = sheetState,
        containerColor = c.bgCard,
    ) {
        Column(
            Modifier.fillMaxWidth().navigationBarsPadding().imePadding()
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp)
                .testTag("saveReference"),
        ) {
            Row(Modifier.padding(bottom = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(SaveLinkCopy.TITLE, style = LooreType.serif(24f), color = c.textPrimary, modifier = Modifier.weight(1f).semantics { heading() })
                LooreButton("Close", model::close, kind = ButtonKind.QUIET, modifier = Modifier.testTag("saveReference.close"))
            }
            Column(
                Modifier.weight(1f, fill = false).verticalScroll(scroll).onGloballyPositioned { content = it }
                    .testTag("saveReference.body"),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                LinkPart(model, s, referencesOff, onOpenAccount)

                HairlineDivider(Modifier.padding(top = 12.dp))

                SourcesToggle(s.sourcesOpen, Modifier.bringIntoViewRequester(rowInView), model::toggleSources)
                if (s.sourcesOpen) {
                    Column(Modifier.testTag("references.sources"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Column(Modifier.bringIntoViewRequester(pdfInView), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            PdfPart(model, s, onImportPage) { picker.launch(arrayOf("application/pdf")) }
                        }
                        sources { anchor, coordinates -> cards[anchor] = coordinates }
                    }
                }
            }
        }
    }
}

/** The anchor of the disclosure row itself (`/references#sources`). */
private const val SOURCES_ROW = "sources"

/** The link: Loore opens the page and keeps it as a reference. */
@Composable
private fun LinkPart(model: SaveReferenceModel, s: SaveReferenceModel.State, referencesOff: Boolean, onOpenAccount: () -> Unit) {
    val c = Loore.colors
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        LooreTextField(
            value = s.link,
            onValueChange = model::linkChanged,
            placeholder = SaveLinkCopy.PLACEHOLDER,
            enabled = !s.linkSaving,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done, autoCorrectEnabled = false),
            keyboardActions = KeyboardActions(onDone = { model.saveLink() }),
            modifier = Modifier.weight(1f).testTag("saveLink.field"),
        )
        LooreButton(
            if (s.linkSaving) "Saving…" else "Save",
            { model.saveLink() },
            kind = ButtonKind.FILLED,
            enabled = s.canSaveLink,
            modifier = Modifier.testTag("saveLink.save"),
        )
    }
    s.linkRefusal?.let {
        Text(
            it, style = LooreType.sans(13.6f), color = c.accent,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("saveLink.refusal"),
        )
    }
    if (s.xConnected) Text(SaveLinkCopy.X_BOOKMARKS_NOTE, style = LooreType.sans(12.8f), color = c.textMuted)
    // Once, under the link field: it holds for the PDF part and the sources too (web `SaveReferenceModal`, 2026-12-14).
    if (referencesOff) {
        Text(
            buildAnnotatedString {
                append(SaveLinkCopy.REFERENCES_OFF_BEFORE)
                withLink(
                    LinkAnnotation.Clickable("account", TextLinkStyles(SpanStyle(color = c.accent))) { onOpenAccount() },
                ) { append(SaveLinkCopy.REFERENCES_OFF_LINK) }
                append(SaveLinkCopy.REFERENCES_OFF_AFTER)
            },
            style = LooreType.sans(13.6f),
            color = c.textSecondary,
            modifier = Modifier.testTag("saveLink.referencesOff"),
        )
    }
}

/** A PDF someone else wrote, the first part of "Add from other sources". */
@Composable
private fun PdfPart(model: SaveReferenceModel, s: SaveReferenceModel.State, onImportPage: () -> Unit, onChoose: () -> Unit) {
    val c = Loore.colors
    Text(
        buildAnnotatedString {
            val line = SaveLinkCopy.PDF_LINE
            val at = line.indexOf(SaveLinkCopy.PDF_LINE_LINK)
            append(line.substring(0, at))
            withLink(
                LinkAnnotation.Clickable(
                    "import",
                    TextLinkStyles(SpanStyle(color = c.accent)),
                ) { onImportPage() },
            ) { append(SaveLinkCopy.PDF_LINE_LINK) }
            append(line.substring(at + SaveLinkCopy.PDF_LINE_LINK.length))
        },
        style = LooreType.sans(13.6f),
        color = c.textSecondary,
        modifier = Modifier.testTag("savePdf.line"),
    )
    val pdf = s.pdf
    if (pdf != null) {
        Text(pdf.summary, style = LooreType.sans(13.6f), color = c.textSecondary, modifier = Modifier.testTag("savePdf.summary"))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LooreButton(
                if (s.pdfStage == SaveReferenceModel.PdfStage.SAVING) "Saving…" else PdfReferenceCopy.SAVE,
                { model.savePdf() },
                kind = ButtonKind.FILLED,
                enabled = !s.pdfBusy,
                modifier = Modifier.testTag("savePdf.save"),
            )
            LooreButton("Cancel", model::cancelPdf, enabled = !s.pdfBusy, modifier = Modifier.testTag("savePdf.cancel"))
        }
    } else {
        LooreButton(
            when (s.pdfStage) {
                SaveReferenceModel.PdfStage.UPLOADING -> PdfReferenceCopy.uploading(s.pdfPercent)
                SaveReferenceModel.PdfStage.READING -> PdfReferenceCopy.READING
                else -> PdfReferenceCopy.CHOOSE
            },
            onChoose,
            enabled = !s.pdfBusy,
            modifier = Modifier.testTag("savePdf.choose"),
        )
    }
    s.pdfError?.let {
        Text(
            it, style = LooreType.sans(13.6f), color = c.accent,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("savePdf.error"),
        )
    }
}

/**
 * "Add from other sources" with its chevron, turned when open (the row the
 * References screen had, web `sourcesToggleStyle`): one button the width of
 * the sheet, at least 48 dp high, whose state TalkBack reads.
 */
@Composable
private fun SourcesToggle(open: Boolean, modifier: Modifier = Modifier, onToggle: () -> Unit) {
    val c = Loore.colors
    Row(
        modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button, onClick = onToggle)
            .semantics { stateDescription = if (open) "Expanded" else "Collapsed" }.testTag("references.sourcesToggle"),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        androidx.compose.material3.Icon(
            org.loore.app.designsystem.LooreGlyphs.chevronRight, contentDescription = null, tint = c.textSecondary,
            modifier = Modifier.size(12.dp).rotate(if (open) 90f else 0f),
        )
        Text(ReferencesCopy.SOURCES, style = LooreType.sans(15.2f), color = c.textSecondary)
    }
}

/**
 * An empty References list (web `references-empty`): two links, both to
 * "Save a reference" with "Add from other sources" open, since the sources
 * are in the sheet now (2026-12-16). [onSave]: "Save a link or a PDF";
 * [onSources]: "add references from other sources".
 */
@Composable
fun EmptyReferences(
    onSave: () -> Unit,
    onSources: () -> Unit,
    modifier: Modifier = Modifier,
    clipperInStore: Boolean = false,
) {
    val c = Loore.colors
    val links = TextLinkStyles(SpanStyle(color = c.accent))
    Text(
        buildAnnotatedString {
            val text = SaveLinkCopy.EMPTY
            val save = text.indexOf(SaveLinkCopy.EMPTY_SAVE_LINK)
            val sources = text.indexOf(SaveLinkCopy.EMPTY_SOURCES_LINK)
            append(text.substring(0, save))
            withLink(LinkAnnotation.Clickable("save", links) { onSave() }) { append(SaveLinkCopy.EMPTY_SAVE_LINK) }
            append(text.substring(save + SaveLinkCopy.EMPTY_SAVE_LINK.length, sources))
            withLink(LinkAnnotation.Clickable("sources", links) { onSources() }) { append(SaveLinkCopy.EMPTY_SOURCES_LINK) }
            append(text.substring(sources + SaveLinkCopy.EMPTY_SOURCES_LINK.length))
            if (clipperInStore) append(" " + SaveLinkCopy.EMPTY_CLIPPER)
        },
        style = LooreType.body,
        color = c.textSecondary,
        modifier = modifier.testTag("references.empty"),
    )
}
