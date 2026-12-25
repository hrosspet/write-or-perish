package org.loore.core.net

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.boolValue
import org.loore.core.json.string
import org.loore.core.json.stringValue
import org.loore.core.model.DeletedAccount
import org.loore.core.model.LooreDate
import org.loore.core.text.SpendCap
import java.io.EOFException
import java.io.IOException
import java.io.InterruptedIOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.CancellationException

/**
 * The JSON error body: `{"error": …}` plus, on some routes, `message`, `code`,
 * `reason`, `details` and route-specific extras kept in [extra].
 */
data class ServerErrorBody(
    val error: String? = null,
    val message: String? = null,
    val code: String? = null,
    val reason: String? = null,
    val details: String? = null,
    val extra: Map<String, JsonElement> = emptyMap(),
) {
    companion object {
        /** Parses a JSON object body; null when the body is not a JSON object. */
        fun parse(text: String): ServerErrorBody? {
            val o = runCatching { LooreJson.parse(text) }.getOrNull() as? JsonObject ?: return null
            return ServerErrorBody(
                error = o.string("error"),
                message = o.string("message"),
                code = o.string("code"),
                reason = o.string("reason"),
                details = o.string("details"),
                extra = o,
            )
        }
    }
}

/** App-wide signals the client raises while handling answers (`APIEvent`). */
sealed interface ApiEvent {
    /** With the account when the server said it is deleted (#777). */
    data class Unauthorized(val deleted: DeletedAccount? = null) : ApiEvent
    data class SpendCapped(val message: String) : ApiEvent
    /** Payments on, no AI replies on this account (#438). */
    data class SubscriptionRequired(val message: String) : ApiEvent
    /** Payments on, the account has no subscription yet: read the user again. */
    data object NotLetIn : ApiEvent
    /** First letters (#849): the free period has not started (402 `free_period_not_started`): read the user again. */
    data object FreePeriodNotStarted : ApiEvent
    data object NotApproved : ApiEvent
}

/** Every failure the API client reports (port of `APIError.swift`). */
sealed class ApiError(message: String) : Exception(message) {
    /** 401: signed out. Carries the account when the server said it is deleted. */
    data class Unauthorized(val deleted: DeletedAccount? = null) : ApiError("You are signed out.")

    /** 403 with the approval message, or `code=account_not_active`. */
    data class NotApproved(val text: String) : ApiError(text)

    /** 402 `monthly_spend_limit_reached`. */
    data class SpendCapReached(val text: String) : ApiError(text)

    /** 402 `subscription_required` (#438). */
    data class SubscriptionRequired(val text: String) : ApiError(text)

    /** Any other non-2xx answer; [body] is null when it was not JSON. */
    data class Server(val statusCode: Int, val errorBody: ServerErrorBody?) :
        ApiError(errorBody?.error ?: errorBody?.message ?: "Server error ($statusCode).")

    /** No HTTP answer: offline, timeout, TLS, cancelled. */
    data class Transport(val kind: TransportKind, val description: String) : ApiError(description)

    /** A 2xx answer that did not decode into the expected shape. */
    data class Decoding(val detail: String) : ApiError("Unexpected answer from the server ($detail).")

    enum class TransportKind { OFFLINE, CANCELLED, OTHER }

    val status: Int?
        get() = when (this) {
            is Unauthorized -> 401
            is NotApproved -> 403
            is SpendCapReached, is SubscriptionRequired -> 402
            is Server -> statusCode
            is Transport, is Decoding -> null
        }

    val body: ServerErrorBody? get() = (this as? Server)?.errorBody

    /** Server `error` text (or `message`) when there is one. */
    val serverMessage: String?
        get() = when (this) {
            is NotApproved -> text
            is SpendCapReached -> text
            is SubscriptionRequired -> text
            // The free period's refusal names its state in `error` and says it in `message` (#849).
            is Server -> if (errorBody?.error == FREE_PERIOD_NOT_STARTED_CODE) errorBody.message ?: errorBody.error
            else errorBody?.error ?: errorBody?.message
            else -> null
        }

    val code: String? get() = body?.code
    val reason: String? get() = body?.reason
    val isNotFound: Boolean get() = status == 404
    val isNoSubscription: Boolean get() = status == 402 && body?.error == NO_SUBSCRIPTION_CODE
    val isFreePeriodNotStarted: Boolean get() = status == 402 && body?.error == FREE_PERIOD_NOT_STARTED_CODE
    val isCancelled: Boolean get() = this is Transport && kind == TransportKind.CANCELLED
    val isOffline: Boolean get() = this is Transport && kind == TransportKind.OFFLINE

    /** Loore gave no answer, or its server failed. A 5xx with a code is a refusal: its sentence says why. */
    val isNotReached: Boolean get() = !isCancelled && (status ?: 500) >= 500 && code == null

    /** Text for a toast or inline error: the server's words, else [fallback]. */
    fun userMessage(fallback: String): String = serverMessage ?: fallback

    companion object {
        const val NOT_APPROVED_PREFIX = "Your account is not approved"
        const val NOT_ACTIVE_CODE = "account_not_active"
        const val SPEND_CAP_CODE = "monthly_spend_limit_reached"
        const val DEFAULT_SPEND_CAP_MESSAGE =
            "You've reached your monthly usage limit for the free alpha. It resets at the start of next month."
        /** While payments are on, without the day the server sent; with it, [SpendCap.paidCapMessage]. */
        const val PAID_SPEND_CAP_MESSAGE =
            "You've reached your monthly usage limit. It resets at the start of next month."
        const val SUBSCRIPTION_REQUIRED_CODE = "subscription_required"
        const val NO_SUBSCRIPTION_CODE = "no_subscription"
        const val FREE_PERIOD_NOT_STARTED_CODE = "free_period_not_started"
        const val DEFAULT_SUBSCRIPTION_MESSAGE =
            "Loore doesn't reply on an account without a subscription. Your writing is saved."

        /** Set from the signed-in user's `payments_enabled`. Off: every text is the pre-payments one. */
        @Volatile
        var paymentsEnabled: Boolean = false

        /**
         * The spend-cap text when the server sent none: a free period's
         * ceiling is the server's sentence, a cap only the first payment
         * lifts says so, and while payments are on the day new AI requests are paused until.
         */
        val spendCapFallbackMessage: String
            get() = SpendCap.freePeriodMessage ?: when {
                SpendCap.liftsWithPayment -> SpendCap.UNTIL_PAYMENT_MESSAGE
                paymentsEnabled -> SpendCap.paidCapMessage()
                else -> DEFAULT_SPEND_CAP_MESSAGE
            }

        /** Maps a non-2xx answer. The body is read as JSON only when `Content-Type` says so. */
        fun from(status: Int, contentType: String?, body: String): ApiError {
            val isJson = (contentType ?: "").lowercase().contains("json")
            val parsed = if (isJson) ServerErrorBody.parse(body) else null
            return when {
                status == 401 -> Unauthorized(DeletedAccount.from(parsed))
                status == 402 && parsed?.error == SPEND_CAP_CODE -> {
                    // Which cap it is (#438), before the caller's toast reads it.
                    SpendCap.liftsWithPayment = parsed?.extra?.get("lifts_with_payment")?.boolValue == true
                    // The day the limit resets, for the texts the app writes itself.
                    parsed?.extra?.get("lifts_on")?.stringValue?.let(LooreDate::parse)?.let { SpendCap.liftsOn = it }
                    // A free period's ceiling: its sentence is the message (web api.js); another cap clears it.
                    SpendCap.freePeriodMessage = SpendCap.freePeriodMessage(
                        withFounder = parsed?.extra?.get("lifts_with_founder")?.boolValue == true,
                        message = parsed?.message,
                    )
                    SpendCapReached(parsed?.message ?: spendCapFallbackMessage)
                }
                status == 402 && parsed?.error == SUBSCRIPTION_REQUIRED_CODE ->
                    SubscriptionRequired(parsed?.message ?: DEFAULT_SUBSCRIPTION_MESSAGE)
                status == 403 -> {
                    val text = parsed?.error
                    if (text != null && (text.startsWith(NOT_APPROVED_PREFIX) || parsed?.code == NOT_ACTIVE_CODE)) {
                        NotApproved(text)
                    } else {
                        Server(status, parsed)
                    }
                }
                else -> Server(status, parsed)
            }
        }

        /** Maps a failure without an HTTP answer. */
        fun fromTransport(error: Throwable): ApiError {
            if (error is ApiError) return error
            val kind = when {
                error is CancellationException -> TransportKind.CANCELLED
                error is IOException && error.message == "Canceled" -> TransportKind.CANCELLED
                error is UnknownHostException || error is ConnectException || error is NoRouteToHostException ||
                    error is SocketTimeoutException -> TransportKind.OFFLINE
                // OkHttp's call timeout, and a connection dropped on the way.
                error is InterruptedIOException && error.message == "timeout" -> TransportKind.OFFLINE
                error is SocketException -> TransportKind.OFFLINE
                // The connection closed before the answer's end (the iPhone's `NSURLErrorNetworkConnectionLost`).
                error is EOFException || error.message?.startsWith("unexpected end of stream") == true -> TransportKind.OFFLINE
                else -> TransportKind.OTHER
            }
            return Transport(kind, error.message ?: error.javaClass.simpleName)
        }
    }
}
