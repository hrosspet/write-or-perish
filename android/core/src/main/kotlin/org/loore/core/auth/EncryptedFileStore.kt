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
}

/**
 * A [SecureStore] that keeps each item as one AES-256-GCM encrypted file
 * (docs/ANDROID-APP.md §3.6): `<dir>/<key>.bin` holds the 12-byte IV and the
 * ciphertext with its tag. Each item has its own key alias.
 *
 * - A record that does not decrypt (its tag fails: the key changed, or the
 *   file did) is deleted and reads as absent: the person signs in again.
 * - A key entry that cannot be loaded is deleted with its record, once per
 *   process, and a new key is made, so later saves work again.
 * - Any other error (a keystore that is busy or not ready) keeps the record
 *   and reads nothing now.
 */
class EncryptedFileStore(
    private val dir: File,
    private val keys: KeyProvider,
    private val aliasPrefix: String = "org.loore.app.auth.",
) : SecureStore {
    /** Aliases whose broken entry was already replaced in this process. */
    private val replaced = mutableSetOf<String>()

    private fun file(key: String) = File(dir, "${sanitize(key)}.bin")

    /** The key for [key]'s alias; a broken entry is replaced once (its record goes with it). */
    private fun keyFor(key: String): SecretKey? {
        val alias = aliasPrefix + key
        return try {
            keys.key(alias)
        } catch (e: UnrecoverableKeyException) {
            replaceBrokenKey(key)
        } catch (e: Exception) {
            null
        }
    }

    private fun replaceBrokenKey(key: String): SecretKey? {
        val alias = aliasPrefix + key
        if (!replaced.add(alias)) return null
        // The record was sealed with the broken key: it cannot be read again.
        file(key).delete()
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
        return try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, secret, GCMParameterSpec(TAG_BITS, bytes, 0, IV_BYTES))
            cipher.doFinal(bytes, IV_BYTES, bytes.size - IV_BYTES)
        } catch (e: AEADBadTagException) {
            f.delete()
            null
        } catch (e: InvalidKeyException) {
            // The keystore no longer accepts the key (permanently invalidated).
            replaceBrokenKey(key)
            null
        } catch (e: Exception) {
            // A keystore's ProviderException and the like: keep the file, read nothing now.
            null
        }
    }

    @Synchronized
    override fun set(key: String, data: ByteArray): Boolean {
        val secret = keyFor(key) ?: return false
        return try {
            seal(key, secret, data)
        } catch (e: InvalidKeyException) {
            val fresh = replaceBrokenKey(key) ?: return false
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
