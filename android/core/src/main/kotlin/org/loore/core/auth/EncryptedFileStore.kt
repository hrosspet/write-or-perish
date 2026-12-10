package org.loore.core.auth

import java.io.File
import java.security.GeneralSecurityException
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Gives the AES key for an alias, creating it when there is none (the Android Keystore in the app). */
fun interface KeyProvider {
    fun key(alias: String): SecretKey
}

/**
 * A [SecureStore] that keeps each item as one AES-256-GCM encrypted file
 * (docs/ANDROID-APP.md §3.6): `<dir>/<key>.bin` holds the 12-byte IV and the
 * ciphertext with its tag. Each item has its own key alias. An item that does
 * not decrypt (its key is gone, the file was changed) is deleted and reads as
 * absent: the person signs in again.
 */
class EncryptedFileStore(
    private val dir: File,
    private val keys: KeyProvider,
    private val aliasPrefix: String = "org.loore.app.auth.",
) : SecureStore {
    private fun file(key: String) = File(dir, "${sanitize(key)}.bin")

    @Synchronized
    override fun data(key: String): ByteArray? {
        val f = file(key)
        if (!f.exists()) return null
        return try {
            val bytes = f.readBytes()
            if (bytes.size <= IV_BYTES) throw GeneralSecurityException("too short")
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, keys.key(aliasPrefix + key), GCMParameterSpec(TAG_BITS, bytes, 0, IV_BYTES))
            cipher.doFinal(bytes, IV_BYTES, bytes.size - IV_BYTES)
        } catch (e: GeneralSecurityException) {
            f.delete()
            null
        } catch (e: Exception) {
            // IOException, or a keystore's ProviderException: keep the file, read nothing now.
            null
        }
    }

    @Synchronized
    override fun set(key: String, data: ByteArray): Boolean = try {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // The provider chooses the IV (the Android Keystore requires it).
        cipher.init(Cipher.ENCRYPT_MODE, keys.key(aliasPrefix + key))
        val iv = cipher.iv
        check(iv.size == IV_BYTES) { "unexpected IV length ${iv.size}" }
        val sealed = cipher.doFinal(data)
        dir.mkdirs()
        val tmp = File(dir, "${sanitize(key)}.tmp")
        tmp.writeBytes(iv + sealed)
        if (!tmp.renameTo(file(key))) {
            file(key).delete()
            tmp.renameTo(file(key))
        } else {
            true
        }
    } catch (e: Exception) {
        // GeneralSecurityException, IOException, or a keystore's ProviderException.
        false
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
