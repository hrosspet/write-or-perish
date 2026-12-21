package org.loore.core.feature

import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.list
import org.loore.core.json.string
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath

/** `GET /api/nodes/models` entry. `chat: false` marks a read-only (Glean) model (PR #404). */
data class ModelInfo(
    val id: String,
    val name: String = id,
    /** "openai" | "anthropic" */
    val provider: String = "",
    val featured: Boolean = false,
    /** This account's Glean choices (Peter, 2026-12-21: every read model for an admin, Luna and Haiku for everyone else). */
    val read: Boolean = false,
    val chat: Boolean = true,
    /** The name the Glean picker shows ("Luna", "Haiku" for everyone but an admin); null from a server without it. */
    val gleanName: String? = null,
) {
    /** The name a picker of [purpose] shows (web `modelName`). */
    fun displayName(purpose: ModelPurpose): String = if (purpose == ModelPurpose.READ) gleanName ?: name else name

    companion object {
        fun from(o: JsonObject): ModelInfo {
            val id = o.string("id") ?: throw IllegalArgumentException("model without id")
            return ModelInfo(
                id = id, name = o.string("name", id), provider = o.string("provider", ""),
                featured = o.bool("featured", false), read = o.bool("read", false), chat = o.bool("chat", true),
                gleanName = o.string("glean_name"),
            )
        }
    }
}

/** `GET /api/nodes/<id>/suggested-model` or `/api/nodes/default-model`. */
data class SuggestedModel(val suggestedModel: String?, val source: String?) {
    companion object {
        fun from(o: JsonObject) = SuggestedModel(o.string("suggested_model"), o.string("source"))
    }
}

enum class ModelPurpose { CHAT, READ }

/** The picker's rows (port of `ModelPickerOptions`, the web's `ModelSelector` `pickerOptions`). */
sealed interface ModelPickerOptions {
    data class Group(val label: String, val models: List<ModelInfo>)
    data class Flat(val models: List<ModelInfo>, val more: Boolean) : ModelPickerOptions
    data class Grouped(val groups: List<Group>) : ModelPickerOptions

    val allModels: List<ModelInfo>
        get() = when (this) {
            is Flat -> models
            is Grouped -> groups.flatMap { it.models }
        }

    companion object {
        val providers = listOf("anthropic" to "Anthropic", "openai" to "OpenAI")

        /** The models a picker of [purpose] offers: Glean's only read models, a chat picker only chat models. */
        fun offered(models: List<ModelInfo>, purpose: ModelPurpose) =
            models.filter { if (purpose == ModelPurpose.READ) it.read else it.chat }

        /**
         * Featured models first (Anthropic, then OpenAI), a non-featured selection
         * on top once, then "More models…"; expanded, every model by provider.
         * Glean's picker lists its read models only, without "More".
         */
        fun make(models: List<ModelInfo>, selectedId: String?, purpose: ModelPurpose, expanded: Boolean): ModelPickerOptions {
            val candidates = offered(models, purpose)
            if (purpose == ModelPurpose.READ) return Flat(candidates, more = false)
            if (expanded) {
                return Grouped(providers.map { (id, label) -> Group(label, candidates.filter { it.provider == id }) }
                    .filter { it.models.isNotEmpty() })
            }
            val byProvider = providers.flatMap { (id, _) -> candidates.filter { it.provider == id } }
            val featured = byProvider.filter { it.featured }
            val selected = candidates.firstOrNull { it.id == selectedId }
            val short = if (selected != null && !selected.featured) listOf(selected) + featured else featured
            return Flat(short, more = short.size < candidates.size)
        }

        /**
         * The server's suggestion replaces the selection when it is the thread's
         * own model (`predecessor`) or when the selection is not offered here. In the
         * Glean picker it also replaces a selection the person did not pick there
         * ([picked]): that default is what a Glean without a pick runs on.
         * Null: keep the selection.
         */
        fun appliedSuggestion(
            models: List<ModelInfo>, suggestion: SuggestedModel, selected: String?, purpose: ModelPurpose,
            picked: String? = null,
        ): String? {
            val selectable = offered(models, purpose).any { it.id == selected }
            val unpickedGlean = purpose == ModelPurpose.READ && selected != picked
            if (suggestion.source != "predecessor" && selectable && !unpickedGlean) return null
            val suggested = suggestion.suggestedModel ?: return null
            return suggested.takeIf { it != selected }
        }
    }
}

/** The models, fetched once per session (port of `ModelCatalog`). */
class ModelCatalog(private val api: ApiClient) {
    @Volatile
    var models: List<ModelInfo>? = null
        private set
    private val lock = Mutex()

    suspend fun load(): List<ModelInfo>? = lock.withLock {
        models ?: try {
            api.get(ApiPath.NODE_MODELS, read = { it.list("models", ModelInfo::from) }).also { models = it }
        } catch (e: ApiError) {
            null
        }
    }

    /**
     * The model the picker should show for [nodeId] (or the account's default
     * without a node): the server's suggestion when [ModelPickerOptions.appliedSuggestion]
     * takes it, else [selected].
     */
    suspend fun suggestion(nodeId: Int?, selected: String?, purpose: ModelPurpose, picked: String? = null): String? {
        val models = load() ?: return selected
        val path = nodeId?.let(ApiPath::suggestedModel) ?: ApiPath.DEFAULT_MODEL
        val query = if (purpose == ModelPurpose.READ) listOf("purpose" to "read") else emptyList()
        val suggestion = try {
            api.get(path, query, read = SuggestedModel::from)
        } catch (e: ApiError) {
            return selected
        }
        return ModelPickerOptions.appliedSuggestion(models, suggestion, selected, purpose, picked) ?: selected
    }
}
