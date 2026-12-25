package org.loore.app.state

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.flow.MutableStateFlow

/**
 * Online / offline, like the iPhone's `NetworkStatus` (`NWPathMonitor`'s
 * satisfied path) and the web's `navigator.onLine`: online while the system
 * has a default network for the app. Offline, Record, Continue, Glean and
 * Send are greyed out and the screens say "You're offline".
 *
 * A network the system has not validated (its check has not run yet or
 * failed, or it found a sign-in page) counts as online. After a failed check
 * the system waits up to ten minutes before the next one, and some networks
 * block only the check: "offline" would lock Record and Send where Loore
 * answers. Counted as online, a request that does not get through fails with
 * its message where the person pressed, and their words stay.
 */
class NetworkStatus(context: Context, private val online: MutableStateFlow<Boolean>) {
    private val connectivity = context.getSystemService(ConnectivityManager::class.java)

    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            online.value = true
        }

        /** No default network is left. From Wi-Fi to mobile data this can come a moment before the new network's [onAvailable]. */
        override fun onLost(network: Network) {
            online.value = false
        }
    }

    /**
     * Follows the default network for the process's life; call once, on the
     * main thread. Without a network the system calls nothing, so the value at
     * the start is read, after registering: a change in between is called later.
     */
    fun start() {
        connectivity.registerDefaultNetworkCallback(callback, Handler(Looper.getMainLooper()))
        online.value = connectivity.activeNetwork != null
    }
}
