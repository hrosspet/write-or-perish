package org.loore.core.net

/**
 * A URL or path taken apart without failing on characters a strict parser
 * refuses (links copied from mail and prose): scheme, host, port, path, the
 * raw query and the fragment. Relative paths have no scheme or host.
 */
data class LooseUrl(
    val scheme: String?,
    val host: String?,
    val port: Int?,
    val path: String,
    val rawQuery: String?,
    val fragment: String?,
) {
    /** The first query item named [name], percent-decoded (`+` stays `+`, as URLComponents does). */
    fun queryItem(name: String): String? {
        val query = rawQuery ?: return null
        for (pair in query.split('&')) {
            val eq = pair.indexOf('=')
            val key = if (eq >= 0) pair.substring(0, eq) else pair
            if (percentDecode(key) == name) {
                val value = if (eq >= 0) pair.substring(eq + 1) else ""
                return percentDecode(value) ?: value
            }
        }
        return null
    }

    companion object {
        fun parse(text: String): LooseUrl {
            var rest = text
            var fragment: String? = null
            rest.indexOf('#').takeIf { it >= 0 }?.let {
                fragment = rest.substring(it + 1)
                rest = rest.substring(0, it)
            }
            var rawQuery: String? = null
            rest.indexOf('?').takeIf { it >= 0 }?.let {
                rawQuery = rest.substring(it + 1)
                rest = rest.substring(0, it)
            }
            var scheme: String? = null
            var host: String? = null
            var port: Int? = null
            val schemeEnd = rest.indexOf("://")
            if (schemeEnd > 0 && rest.substring(0, schemeEnd).all { it.isLetterOrDigit() || it in "+-." }) {
                scheme = rest.substring(0, schemeEnd).lowercase()
                val afterScheme = rest.substring(schemeEnd + 3)
                val slash = afterScheme.indexOf('/')
                val authority = if (slash >= 0) afterScheme.substring(0, slash) else afterScheme
                rest = if (slash >= 0) afterScheme.substring(slash) else ""
                val hostPort = authority.substringAfterLast('@')
                val colon = hostPort.lastIndexOf(':')
                if (colon >= 0 && !hostPort.endsWith("]")) {
                    host = hostPort.substring(0, colon)
                    port = hostPort.substring(colon + 1).toIntOrNull()
                } else {
                    host = hostPort
                }
                host = host.lowercase().ifEmpty { null }
            }
            return LooseUrl(scheme, host, port, rest, rawQuery, fragment)
        }

        /** Percent-decoding as Swift's `removingPercentEncoding`: null when an escape is malformed. */
        fun percentDecode(s: String): String? {
            if ('%' !in s) return s
            val bytes = java.io.ByteArrayOutputStream()
            var i = 0
            while (i < s.length) {
                val c = s[i]
                if (c == '%') {
                    if (i + 2 >= s.length) return null
                    val hex = s.substring(i + 1, i + 3).toIntOrNull(16) ?: return null
                    bytes.write(hex)
                    i += 3
                } else {
                    val cp = s.codePointAt(i)
                    bytes.write(String(Character.toChars(cp)).toByteArray(Charsets.UTF_8))
                    i += Character.charCount(cp)
                }
            }
            val decoded = bytes.toByteArray()
            val text = String(decoded, Charsets.UTF_8)
            // Invalid UTF-8 is a failure too.
            return if (text.toByteArray(Charsets.UTF_8).contentEquals(decoded)) text else null
        }
    }
}
