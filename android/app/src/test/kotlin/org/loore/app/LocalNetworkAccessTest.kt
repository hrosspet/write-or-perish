package org.loore.app

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.state.AppEnvironment

/**
 * Found on the first emulator run: on Android 17 the debug build's requests to
 * the local backend (10.0.2.2) hung in SYN_SENT until the app held
 * `ACCESS_LOCAL_NETWORK`. Only a debug build on the local backend asks.
 */
class LocalNetworkAccessTest {
    @Test
    fun onlyADebugBuildOnTheLocalBackendAsksOnAndroid17() {
        assertTrue(LocalNetworkAccess.needed(debug = true, environment = AppEnvironment.LOCAL, sdk = 37))
        assertFalse(LocalNetworkAccess.needed(debug = false, environment = AppEnvironment.LOCAL, sdk = 37))
        assertFalse(LocalNetworkAccess.needed(debug = true, environment = AppEnvironment.PRODUCTION, sdk = 37))
        assertFalse(LocalNetworkAccess.needed(debug = true, environment = AppEnvironment.STAGING, sdk = 37))
        assertFalse(LocalNetworkAccess.needed(debug = true, environment = AppEnvironment.LOCAL, sdk = 36))
    }
}
