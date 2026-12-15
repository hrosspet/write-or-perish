package org.loore.core.auth

import java.io.File
import java.security.InvalidKeyException
import java.security.UnrecoverableKeyException
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Gives the AES key for an alias, creating it when there is none (the Android Keystore in the app). */
fun interface KeyProvider {
    /**
     * The key for [alias]. Throws [UnrecoverableKeyException] when the entry
     * exists but cannot be loaded (a broken key entry); any other exception is
     * taken as passing trouble.
     */
    fun key(alias: String): SecretKey

    /** Deletes the entry for [alias], so the next [key] makes a new one. */
    fun delete(alias: String) {}

    /** The key can never be used again (Android's `KeyPermanentlyInvalidatedException`). */
    fun isPermanentlyInvalid(error: Throwable): Boolean = false
}

/**
 * A [SecureStore] that keeps each item as one AES-256-GCM encrypted file
 * (docs/ANDROID-APP.md §3.6): `<dir>/<key>.bin` holds the 12-byte IV and the
 * ciphertext with its tag. Each item has its own key alias.
 *
 * - A record that does not decrypt (its tag fails: the key changed, or the
 *   file did) is deleted and reads as absent: the person signs in again.
 * - A key the keystore will never accept again (permanently invalidated) is
 *   deleted with its record at once, and a new key is made.
 * - A key that fails to load or to start the cipher (Android raises
 *   `UnrecoverableKeyException` and `InvalidKeyException` for passing
 *   keystore trouble too) is tried again at once; if it still fails, the
 *   record is kept and a strike file in [dir] notes the failure. Only when
 *   the key fails again in a later launch (another process) is it deleted
 *   with its record and replaced, once per process, so saves work again.
 *   Any success removes the strike.
 * - Any other error keeps the record and reads nothing now.
 */
class EncryptedFileStore(
    private val dir: File,
    private val keys: KeyProvider,
    private val aliasPrefix: String = "org.loore.app.auth.",
    /** Stands for this process in the strike files (a later launch has another). */
    private val launchId: String = java.util.UUID.randomUUID().toString(),
) : SecureStore {
    /** Aliases whose broken entry was already replaced in this process. */
    private val replaced = mutableSetOf<String>()

    private fun file(key: String) = File(dir, "${sanitize(key)}.bin")
    private fun strikeFile(key: String) = File(dir, "${sanitize(key)}.keyfail")

    /** The key for [key]'s alias, tried twice; a key that keeps failing is handled by [keyFailed]. */
    private fun keyFor(key: String): SecretKey? {
        val alias = aliasPrefix + key
        return try {
            keys.key(alias)
        } catch (first: UnrecoverableKeyException) {
            runCatching { keys.key(alias) }.getOrNull() ?: keyFailed(key, first)
        } catch (e: Exception) {
            null
        }
    }

    /**
     * The key failed twice now. Permanently invalid: replaced at once. A
     * strike from an earlier launch: replaced. Else the strike is noted and
     * the record kept.
     */
    private fun keyFailed(key: String, error: Throwable): SecretKey? {
        if (keys.isPermanentlyInvalid(error)) return replaceBrokenKey(key)
        val strike = strikeFile(key)
        val earlier = runCatching { strike.readText() }.getOrNull()
        if (earlier != null && earlier != launchId) return replaceBrokenKey(key)
        runCatching {
            dir.mkdirs()
            strike.writeText(launchId)
        }
        return null
    }

    private fun clearStrike(key: String) {
        strikeFile(key).takeIf { it.exists() }?.delete()
    }

    private fun replaceBrokenKey(key: String): SecretKey? {
        val alias = aliasPrefix + key
        if (!replaced.add(alias)) return null
        // The record was sealed with the broken key: it cannot be read again.
        file(key).delete()
        clearStrike(key)
        runCatching { keys.delete(alias) }
        return runCatching { keys.key(alias) }.getOrNull()
    }

    @Synchronized
    override fun data(key: String): ByteArray? {
        val f = file(key)
        if (!f.exists()) return null
        val bytes = try {
            f.readBytes()
        } catch (e: Exception) {
            return null
        }
        if (bytes.size <= IV_BYTES) {
            f.delete()
            return null
        }
        val secret = keyFor(key) ?: return null
        fun open(k: SecretKey): ByteArray {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, k, GCMParameterSpec(TAG_BITS, bytes, 0, IV_BYTES))
            return cipher.doFinal(bytes, IV_BYTES, bytes.size - IV_BYTES)
        }
        return try {
            open(secret).also { clearStrike(key) }
        } catch (e: AEADBadTagException) {
            f.delete()
            null
        } catch (e: InvalidKeyException) {
            // Passing keystore trouble raises this too: once more with the key loaded again.
            val again = runCatching { keys.key(aliasPrefix + key) }.getOrNull()?.let { k -> runCatching { open(k) }.getOrNull() }
            if (again != null) {
                clearStrike(key)
            } else {
                keyFailed(key, e)
            }
            again
        } catch (e: Exception) {
            // A keystore's ProviderException and the like: keep the file, read nothing now.
            null
        }
    }

    @Synchronized
    override fun set(key: String, data: ByteArray): Boolean {
        val secret = keyFor(key) ?: return false
        return try {
            seal(key, secret, data).also { if (it) clearStrike(key) }
        } catch (e: InvalidKeyException) {
            val again = runCatching { keys.key(aliasPrefix + key) }.getOrNull()?.let { k -> runCatching { seal(key, k, data) }.getOrNull() }
            if (again == true) return true.also { clearStrike(key) }
            val fresh = keyFailed(key, e) ?: return false
            runCatching { seal(key, fresh, data) }.getOrDefault(false)
        } catch (e: Exception) {
            // GeneralSecurityException, IOException, or a keystore's ProviderException.
            false
        }
    }

    private fun seal(key: String, secret: SecretKey, data: ByteArray): Boolean {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // The provider chooses the IV (the Android Keystore requires it).
        cipher.init(Cipher.ENCRYPT_MODE, secret)
        val iv = cipher.iv
        check(iv.size == IV_BYTES) { "unexpected IV length ${iv.size}" }
        val sealed = cipher.doFinal(data)
        dir.mkdirs()
        val tmp = File(dir, "${sanitize(key)}.tmp")
        tmp.writeBytes(iv + sealed)
        return if (!tmp.renameTo(file(key))) {
            file(key).delete()
            tmp.renameTo(file(key))
        } else {
            true
        }
    }

    @Synchronized
    override fun remove(key: String) {
        file(key).delete()
    }

    private fun sanitize(key: String) = key.replace(Regex("[^A-Za-z0-9._-]"), "_")

    companion object {
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
        const val TAG_BITS = 128
    }
}
