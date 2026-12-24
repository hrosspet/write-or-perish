package org.loore.core.state

import java.util.UUID

/**
 * The `send_key` a writing form sends with a new entry (#1008, web
 * `utils/sendKey.js`, `docs/SEND-ONCE.md`). On a weak connection an entry can
 * be saved while its answer is lost. The form still holds the text; Send
 * pressed again has the same key, and the server answers with the entry that
 * is there.
 *
 * One key per place, as for drafts: one for new entries, one per entry
 * replied to. It is made at the first press of Send and kept on the phone,
 * because the draft comes back too when the app was ended and is opened
 * again. It is forgotten once the entry is saved, and when the person empties
 * the box or discards the draft: what they write then is new, also with the
 * same words.
 */
object SendKeys {
    /** The key of the entry being written under [parentId] (null: a new entry), made now if there is none. */
    fun of(parentId: Int?, prefs: DevicePrefs): String {
        val name = name(parentId)
        return prefs.string(name) ?: UUID.randomUUID().toString().also { prefs.setString(name, it) }
    }

    fun forget(parentId: Int?, prefs: DevicePrefs) {
        // Asked at each change that leaves the box empty: nothing is written when there is no key.
        val name = name(parentId)
        if (prefs.contains(name)) prefs.remove(name)
    }

    private fun name(parentId: Int?) = "loore_send_key:${parentId ?: "new"}"
}
