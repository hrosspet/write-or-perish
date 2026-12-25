package org.loore.core.state

import java.util.UUID

/**
 * The `send_key` a writing form sends with a new entry (#1008, web
 * `utils/sendKey.js`, `docs/SEND-ONCE.md`). On a weak connection an entry can
 * be saved while its answer is lost. The form still holds the text; Send
 * pressed again has the same key, and the server answers with the entry that
 * is there.
 *
 * The key is made at the first press of Send. The form keeps it, and the
 * phone keeps a copy per place, as for drafts (one for new entries, one per
 * entry replied to), because the draft comes back too when the app was ended
 * and is opened again. The copy goes with the draft: it is forgotten once the
 * entry is saved, when the person empties the box or discards the draft, and
 * when a form opens and the server has no draft. What they write then is new,
 * also with the same words.
 */
object SendKeys {
    /**
     * The phone's copy, for a form that opens with the place's draft: the text and the key belong together, also when
     * an answer to an earlier press takes both away afterwards.
     */
    fun copy(parentId: Int?, prefs: DevicePrefs): String? = prefs.string(name(parentId))

    /**
     * The key for a press of Send under [parentId] (null: a new entry): the form's own, else the phone's copy,
     * else a new one. The phone has it before the entry leaves.
     */
    fun of(parentId: Int?, own: String?, prefs: DevicePrefs): String {
        val copy = copy(parentId, prefs)
        val key = own ?: copy ?: UUID.randomUUID().toString()
        if (key != copy) prefs.setString(name(parentId), key)
        return key
    }

    /** Forgets the phone's copy. */
    fun forget(parentId: Int?, prefs: DevicePrefs) {
        // Asked at each change that leaves the box empty: nothing is written when there is no key.
        val name = name(parentId)
        if (prefs.contains(name)) prefs.remove(name)
    }

    private fun name(parentId: Int?) = "loore_send_key:${parentId ?: "new"}"
}
