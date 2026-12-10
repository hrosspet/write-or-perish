package org.loore.app.state

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import org.loore.core.auth.KeyProvider
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/**
 * AES-256-GCM keys in the Android Keystore, one per alias (one per
 * environment's sign-in record, §3.6). Not exportable. Usable while the phone
 * is locked (no unlocked-device or user-authentication requirement), the
 * counterpart of the iPhone's "after first unlock": uploads, the Voice turn
 * and Record from the lock screen need the cookies with the screen off.
 */
class KeystoreKeyProvider : KeyProvider {
    @Synchronized
    override fun key(alias: String): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    override fun isPermanentlyInvalid(error: Throwable): Boolean =
        error is android.security.keystore.KeyPermanentlyInvalidatedException ||
            error.cause is android.security.keystore.KeyPermanentlyInvalidatedException

    /** Deletes a key entry that cannot be loaded, so [key] makes a new one. */
    @Synchronized
    override fun delete(alias: String) {
        KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }.deleteEntry(alias)
    }

    private companion object {
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
    }
}
