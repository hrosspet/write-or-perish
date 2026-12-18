package org.loore.core.json

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull
import org.loore.core.model.LooreDate
import java.time.Instant

/**
 * Tolerant reading of the backend's JSON, the convention of the iPhone app
 * (`DecodingHelpers.swift`): only ids are required; a missing, null or
 * mistyped field becomes its default, so one odd field never fails a payload.
 *
 * kotlinx.serialization's generated decoders fail a whole object on one
 * mistyped field, so payloads are parsed to a [JsonElement] and read with
 * these helpers (also what the deep reply tree needs, §3.21).
 */
object LooreJson {
    /** Lenient parser for answers; numbers and strings are told apart by [JsonPrimitive.isString]. */
    val parser: Json = Json {
        ignoreUnknownKeys = true
        isLenient = false
    }

    /** Parses a body, or throws [kotlinx.serialization.SerializationException] / IllegalArgumentException. */
    fun parse(text: String): JsonElement = parser.parseToJsonElement(text)

    fun parseObject(text: String): JsonObject =
        parse(text) as? JsonObject ?: throw IllegalArgumentException("not a JSON object")
}

private fun JsonObject.primitive(key: String): JsonPrimitive? = (this[key] as? JsonPrimitive)?.takeIf { it !is JsonNull }

/** A string field (not a number or a boolean). */
fun JsonObject.string(key: String): String? = primitive(key)?.takeIf { it.isString }?.content

fun JsonObject.string(key: String, default: String): String = string(key) ?: default

/** A boolean field (`true`/`false`, not a string or a number). */
fun JsonObject.bool(key: String): Boolean? = primitive(key)?.takeIf { !it.isString }?.booleanOrNull

fun JsonObject.bool(key: String, default: Boolean): Boolean = bool(key) ?: default

/** An integral number field (not a string; `3.0` counts, `3.5` does not). */
fun JsonObject.int(key: String): Int? = primitive(key)?.let(::integral)?.toInt()

fun JsonObject.int(key: String, default: Int): Int = int(key) ?: default

fun JsonObject.long(key: String): Long? = primitive(key)?.let(::integral)

/** A number field as a double. */
fun JsonObject.double(key: String): Double? = primitive(key)?.takeIf { !it.isString && it.booleanOrNull == null }?.doubleOrNull

/** An `Int` that may arrive as a number or a numeric string (`flexibleInt`). */
fun JsonObject.flexibleInt(key: String): Int? {
    val p = primitive(key) ?: return null
    if (p.isString) return p.content.toIntOrNull()
    if (p.booleanOrNull != null) return null
    return p.longOrNull?.toInt() ?: p.doubleOrNull?.toInt()
}

/** A timestamp string in any shape [LooreDate] reads; anything else is null. */
fun JsonObject.instant(key: String): Instant? = string(key)?.let(LooreDate::parse)

fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject

fun JsonObject.array(key: String): JsonArray? = this[key] as? JsonArray

/** The objects of an array field; other elements are skipped. */
fun JsonObject.objects(key: String): List<JsonObject> = array(key)?.mapNotNull { it as? JsonObject } ?: emptyList()

/**
 * A list of objects, read as the iPhone's `tolerant(.key, default: [])` reads
 * it: all or nothing. An element that is not an object or does not read (a
 * missing id) leaves the whole list empty, as a failed array decode does there.
 */
inline fun <T> JsonObject.list(key: String, read: (JsonObject) -> T?): List<T> {
    val elements = array(key) ?: return emptyList()
    val out = ArrayList<T>(elements.size)
    for (element in elements) {
        val o = element as? JsonObject ?: return emptyList()
        val value = runCatching { read(o) }.getOrNull() ?: return emptyList()
        out += value
    }
    return out
}

private fun integral(p: JsonPrimitive): Long? {
    if (p.isString || p.booleanOrNull != null) return null
    p.longOrNull?.let { return it }
    val d = p.doubleOrNull ?: return null
    return if (d == Math.floor(d) && !d.isInfinite() && kotlin.math.abs(d) < 9.0E15) d.toLong() else null
}

/** The value of a primitive element as a Kotlin value (for error bodies' extras). */
val JsonElement.stringValue: String? get() = (this as? JsonPrimitive)?.takeIf { it.isString }?.content
val JsonElement.intValue: Int? get() = (this as? JsonPrimitive)?.takeIf { it !is JsonNull }?.let(::integral)?.toInt()
val JsonElement.boolValue: Boolean? get() = (this as? JsonPrimitive)?.takeIf { it !is JsonNull && !it.isString }?.booleanOrNull

/** Thrown when a required field (an id) is missing: the payload does not decode. */
class MissingFieldException(field: String) : IllegalArgumentException("missing $field")

fun JsonObject.requireInt(key: String): Int = int(key) ?: throw MissingFieldException(key)
