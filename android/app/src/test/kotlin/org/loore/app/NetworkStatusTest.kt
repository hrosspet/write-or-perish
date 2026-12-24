package org.loore.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.state.NetworkStatus
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowNetwork
import org.robolectric.shadows.ShadowNetworkCapabilities

/** `AppState.online` from the system's default network (#1000; the iPhone's `NetworkStatus`). */
@RunWith(AndroidJUnit4::class)
class NetworkStatusTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val connectivity = context.getSystemService(ConnectivityManager::class.java)
    private val wifi: Network = ShadowNetwork.newInstance(1)
    private val mobile: Network = ShadowNetwork.newInstance(2)

    private fun callback() = shadowOf(connectivity).networkCallbacks.single()

    @Test
    fun theValueAtTheStartIsReadBecauseTheSystemCallsNothingWithoutANetwork() {
        shadowOf(connectivity).setDefaultNetworkActive(false)
        val online = MutableStateFlow(true)
        NetworkStatus(context, online).start()
        assertFalse(online.value)
        callback().onAvailable(wifi)
        assertTrue(online.value)
    }

    @Test
    fun itFollowsTheDefaultNetwork() {
        val online = MutableStateFlow(true)
        NetworkStatus(context, online).start()
        assertTrue(online.value)
        callback().onLost(wifi)
        assertFalse(online.value)
        callback().onAvailable(wifi)
        assertTrue(online.value)
        // From Wi-Fi to mobile data when the new default arrives without the old one being lost first.
        callback().onAvailable(mobile)
        assertTrue(online.value)
        callback().onLost(mobile)
        assertFalse(online.value)
        assertEquals("one callback for the process", 1, shadowOf(connectivity).networkCallbacks.size)
    }

    /** A sign-in page, or a network that blocks the system's check: Record and Send stay usable. */
    @Test
    fun aNetworkTheSystemHasNotValidatedIsNotOffline() {
        val online = MutableStateFlow(true)
        NetworkStatus(context, online).start()
        callback().onLost(mobile)
        val capabilities = ShadowNetworkCapabilities.newInstance()
        shadowOf(capabilities).addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        shadowOf(capabilities).addCapability(NetworkCapabilities.NET_CAPABILITY_CAPTIVE_PORTAL)
        callback().onAvailable(wifi)
        callback().onCapabilitiesChanged(wifi, capabilities)
        assertFalse(capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED))
        assertTrue(online.value)
    }
}
