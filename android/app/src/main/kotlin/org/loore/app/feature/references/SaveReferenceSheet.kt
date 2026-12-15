package org.loore.app.feature.references

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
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
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.importdata.pickedFile
import org.loore.core.feature.PdfReferenceCopy
import org.loore.core.feature.SaveLinkCopy
import org.loore.core.feature.SaveReferenceModel

/**
 * "Save a reference" (the web's `SaveReferenceModal`, the iPhone's
 * `SaveReferenceSheet`): the link field with Save first; under a hairline the
 * quieter second way, a PDF someone else wrote, with "Choose a PDF". A save
 * closes the sheet (the toast and the card then show on References); a
 * refusal stays under the part it belongs to. Swipe down, Back or Close
 * closes it; a typed link stays for the next opening.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SaveReferenceSheet(
    model: SaveReferenceModel,
    onImportPage: () -> Unit,
    /** The account's External references switch is off ([SaveLinkCopy.referencesOff]). */
    referencesOff: Boolean = false,
    onOpenAccount: () -> Unit = {},
) {
    val c = Loore.colors
    val s by model.state.collectAsState()
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        val file = pickedFile(context, uri)
        model.pdfPicked(file.open, file.name)
    }
    ModalBottomSheet(
        onDismissRequest = model::close,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = c.bgCard,
    ) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().imePadding()
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp)
                .testTag("saveReference"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(SaveLinkCopy.TITLE, style = LooreType.serif(24f), color = c.textPrimary, modifier = Modifier.weight(1f).semantics { heading() })
                LooreButton("Close", model::close, kind = ButtonKind.QUIET)
            }
            // The link: Loore opens the page and keeps it as a reference.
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
            // Once, under the link field: it holds for the PDF part below too (web `SaveReferenceModal`, 2026-12-14).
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

            HairlineDivider(Modifier.padding(top = 12.dp, bottom = 4.dp))

            // A PDF someone else wrote, the quieter second way.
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
                    { picker.launch(arrayOf("application/pdf")) },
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
    }
}

/** An empty References list: the way to save one (the plus's sheet), and the sources below (web `references-empty`). */
@Composable
fun EmptyReferences(onSave: () -> Unit, modifier: Modifier = Modifier) {
    val c = Loore.colors
    val links = TextLinkStyles(SpanStyle(color = c.accent))
    Text(
        buildAnnotatedString {
            val text = SaveLinkCopy.EMPTY
            val save = text.indexOf(SaveLinkCopy.EMPTY_SAVE_LINK)
            append(text.substring(0, save))
            withLink(LinkAnnotation.Clickable("save", links) { onSave() }) { append(SaveLinkCopy.EMPTY_SAVE_LINK) }
            append(text.substring(save + SaveLinkCopy.EMPTY_SAVE_LINK.length))
        },
        style = LooreType.body,
        color = c.textSecondary,
        modifier = modifier.testTag("references.empty"),
    )
}
