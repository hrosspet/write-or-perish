package org.loore.core.model

/**
 * Peter, 2026-12-14: "account ai usage None means no AI requests go out".
 * While the account's Default AI usage is None nothing is sent to a model,
 * whatever an entry is marked (port of the iPhone's `AccountAI`, web
 * `utils/aiUsage.js` `accountAiOff`). Speech and recordings already made
 * still play.
 */
object AccountAI {
    /**
     * The server's refusal (backend `llm_nodes.ACCOUNT_REFUSED_MESSAGE`, scope
     * "account"; web `ACCOUNT_AI_OFF_TEXT`).
     */
    const val OFF_MESSAGE = "Your account's AI usage is set to None, so nothing is sent to an AI. " +
        "You can change this on your Account page."

    /** Whether the signed-in account's Default AI usage is None (no account, or not known: no). */
    fun off(accountAIUsage: AIUsage?): Boolean = accountAIUsage != null && !accountAIUsage.allowsAI
}
