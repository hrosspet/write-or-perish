package org.loore.core.feature

import org.loore.core.net.ApiClient
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppSignals
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat

/** Where a version history comes from (web `VersionHistoryDrawer` props, iPhone `VersionHistorySource`). */
class VersionHistorySource(
    /** "Todo History", "Profile History", "<title> History". */
    val title: String,
    val loadVersions: suspend () -> List<VersionSummary>,
    val loadContent: suspend (VersionSummary) -> String,
    /** null hides "Revert to this version". */
    val revert: (suspend (VersionSummary) -> Unit)? = null,
) {
    companion object {
        fun todo(api: ApiClient, onReverted: (TodoDoc?) -> Unit) = VersionHistorySource(
            "Todo History",
            loadVersions = { api.get(ApiPath.TODO_VERSIONS, read = VersionSummary::list) },
            loadContent = { v -> v.id.rowId?.let { api.get(ApiPath.todoVersion(it), read = VersionSummary::content) } ?: "" },
            revert = { v ->
                v.id.rowId?.let { id -> onReverted(api.post(ApiPath.todoRevert(id), read = TodoDoc::envelope)) }
            },
        )

        fun artifact(api: ApiClient, artifact: ArtifactDoc, store: ArtifactsStore, signals: AppSignals) = VersionHistorySource(
            "${artifact.title} History",
            loadVersions = { api.get(ApiPath.artifactVersions(artifact.kind), read = VersionSummary::list) },
            loadContent = { v -> v.id.rowId?.let { api.get(ApiPath.artifactVersion(it), read = VersionSummary::content) } ?: "" },
            revert = { v ->
                v.id.rowId?.let { id ->
                    api.send(ApiRequest("POST", ApiPath.artifactRevert(artifact.kind, id)))
                    store.refresh()
                    signals.postArtifactsChanged()
                }
            },
        )
    }
}

/** The version rows' texts (port of `VersionLabels` and `VersionHistoryText`). */
object VersionLabels {
    fun versionLabel(generatedBy: String?, generationType: String?): String {
        when (generatedBy) {
            "user", "manual" -> return "Manual edit"
            "revert" -> return "Reverted"
            "orient_session" -> return "Orient session"
            "voice_session" -> return "Voice"
            "import" -> return "Imported"
        }
        val g = generatedBy ?: "null"
        return when (generationType) {
            "update" -> "Auto-updated ($g)"
            "iterative" -> "Iterative build ($g)"
            "integration" -> "Integrated profile ($g)"
            else -> "Auto-generated ($g)"
        }
    }

    /** `{date, or "File default"} · {label}[ · ~{n} source tokens]`. */
    fun secondLine(version: VersionSummary): String {
        var text = LooreDateFormat.date(version.createdAt, fallback = "File default") + " · " +
            versionLabel(version.generatedBy, version.generationType)
        val tokens = version.sourceTokensUsed
        if (tokens != null && tokens > 0) text += " · ~${JsText.localeNumber(tokens)} source tokens"
        return text
    }
}
