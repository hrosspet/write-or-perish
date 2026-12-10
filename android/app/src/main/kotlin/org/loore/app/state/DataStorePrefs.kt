package org.loore.app.state

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.loore.core.state.DevicePrefs

private val Context.looreDataStore: DataStore<Preferences> by preferencesDataStore(name = "loore_prefs")

/**
 * Per-device preferences in DataStore, with the iPhone's key names (§3.28).
 * Reads come from a copy loaded once at launch (a few small values), so the
 * app's state can read them as the iPhone reads UserDefaults; writes update
 * the copy at once and DataStore in the background.
 */
class DataStorePrefs private constructor(
    private val store: DataStore<Preferences>,
    private val scope: CoroutineScope,
    initial: Map<String, Any>,
) : DevicePrefs {
    private val values = initial.toMutableMap()

    override fun string(key: String): String? = synchronized(values) { values[key] as? String }
    override fun bool(key: String): Boolean? = synchronized(values) { values[key] as? Boolean }
    override fun int(key: String): Int? = synchronized(values) { values[key] as? Int }
    override fun contains(key: String): Boolean = synchronized(values) { key in values }

    override fun setString(key: String, value: String) = write(key, value) { it[stringPreferencesKey(key)] = value }
    override fun setBool(key: String, value: Boolean) = write(key, value) { it[booleanPreferencesKey(key)] = value }
    override fun setInt(key: String, value: Int) = write(key, value) { it[intPreferencesKey(key)] = value }

    override fun remove(key: String) {
        synchronized(values) { values.remove(key) }
        scope.launch {
            store.edit {
                it.remove(stringPreferencesKey(key))
                it.remove(booleanPreferencesKey(key))
                it.remove(intPreferencesKey(key))
            }
        }
    }

    /** Writes [value] and waits until it is on disk (before the process restarts). */
    suspend fun setStringNow(key: String, value: String) {
        synchronized(values) { values[key] = value }
        store.edit { it[stringPreferencesKey(key)] = value }
    }

    private fun write(key: String, value: Any, edit:(androidx.datastore.preferences.core.MutablePreferences) -> Unit) {
        synchronized(values) { values[key] = value }
        scope.launch { store.edit { edit(it) } }
    }

    companion object {
        /** Loads the stored values once (a small file, read before the first screen). */
        fun load(context: Context, scope: CoroutineScope): DataStorePrefs {
            val store = context.applicationContext.looreDataStore
            val initial = runBlocking { store.data.first() }.asMap().mapKeys { it.key.name }
            return DataStorePrefs(store, scope, initial)
        }
    }
}
