package org.loore.core.state

/**
 * Per-device preferences, with the iPhone's key names (§3.28): the app keeps
 * them in DataStore, tests in memory.
 */
interface DevicePrefs {
    fun string(key: String): String?
    fun bool(key: String): Boolean?
    fun int(key: String): Int?
    fun setString(key: String, value: String)
    fun setBool(key: String, value: Boolean)
    fun setInt(key: String, value: Int)
    fun remove(key: String)
    fun contains(key: String): Boolean
}

class InMemoryPrefs : DevicePrefs {
    val values = mutableMapOf<String, Any>()
    override fun string(key: String) = values[key] as? String
    override fun bool(key: String) = values[key] as? Boolean
    override fun int(key: String) = values[key] as? Int
    override fun setString(key: String, value: String) { values[key] = value }
    override fun setBool(key: String, value: Boolean) { values[key] = value }
    override fun setInt(key: String, value: Int) { values[key] = value }
    override fun remove(key: String) { values.remove(key) }
    override fun contains(key: String) = key in values
}

/** Preference keys; the web's localStorage names where the web has the same preference. */
object PrefKey {
    const val ENVIRONMENT = "loore.debug.environment"
    const val LOCAL_BACKEND_URL = "loore.debug.localBackendURL"
    const val LOCAL_FRONTEND_URL = "loore.debug.localFrontendURL"
    /** "light" | "dark"; absent = follow the system. */
    const val THEME = "loore_theme"
    /** Fallback mirror of `user.craft_mode`. */
    const val CRAFT_MODE = "loore_craft_mode"
    const val AUTO_GENERATE = "loore_auto_generate"
    const val AGENTIC_REPLY = "loore_agentic_reply"
    const val PUBLIC_REPLY_ACK = "loore_public_reply_ack"
    /** "Don't ask again in this thread" (Circles): followed by the account's id and the shared entry's (web `replyAckKey`). */
    const val CIRCLE_REPLY_ACK = "loore_circle_reply_ack"
    const val HOME_REFLECT_MODE = "home.reflectMode"
    const val HOME_GLEAN_MODE = "home.gleanMode"
    const val THINKING_CUE = "loore_thinking_cue"
    /** The end date whose "free period ends" notice was dismissed (web `loore:free-period-notice-dismissed`). */
    const val FREE_PERIOD_NOTICE_DISMISSED = "loore:free-period-notice-dismissed"
}

/**
 * Choices this phone remembers for the account that made them (port of
 * `DeviceChoices.swift`): when a different account signs in they are
 * removed; the same account signing in again finds them as it left them.
 */
object DeviceChoices {
    val keys = listOf(PrefKey.PUBLIC_REPLY_ACK, PrefKey.AGENTIC_REPLY, PrefKey.AUTO_GENERATE)

    /**
     * Kept by earlier versions and read no more: a new entry's last privacy
     * level and AI usage. A new entry starts from the account's defaults
     * (Peter, 2026-12-14; web `RETIRED_KEYS`), so what a phone still holds
     * under these keys is removed at each launch ([clearRetired]).
     */
    val retiredKeys = listOf("loore_last_privacy_level", "loore_last_ai_usage")

    /** The id of the account the choices belong to. */
    const val OWNER_KEY = "loore_choices_owner"

    private fun clear(prefs: DevicePrefs) = keys.forEach(prefs::remove)

    /** Removes the [retiredKeys]; other choices stay. */
    fun clearRetired(prefs: DevicePrefs) = retiredKeys.forEach(prefs::remove)

    /** [userId] is signed in: another account's choices are removed. */
    fun signedIn(userId: Int, prefs: DevicePrefs) {
        val owner = prefs.int(OWNER_KEY)
        if (owner != null && owner != userId) clear(prefs)
        prefs.setInt(OWNER_KEY, userId)
    }

    /** The app opened with nobody signed in: choices without a recorded owner are removed. */
    fun signedOutAtLaunch(prefs: DevicePrefs) {
        if (!prefs.contains(OWNER_KEY)) clear(prefs)
    }
}
