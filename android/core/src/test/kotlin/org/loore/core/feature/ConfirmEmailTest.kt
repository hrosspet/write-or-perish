package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser

/** Port of `ConfirmEmailModelTests` (the web's ConfirmEmailPage). */
class ConfirmEmailTest : StubbedAppTest() {
    @Test
    fun postsTheTokenOnceAndUpdatesTheUser() = test {
        backend.stub { json(200, """{"message":"Email confirmed.","email":"new@example.com","pending_email":null,"pending_email_expired":false}""") }
        val model = ConfirmEmailModel(app, "tok123", scope)
        model.startOnce()
        val first = model.confirmJob
        model.startOnce()
        assertSame("the second call starts nothing", first, model.confirmJob)
        model.confirmJob?.join()
        assertEquals(listOf("POST /api/dashboard/email/confirm"), calls)
        assertEquals("tok123", body("POST /api/dashboard/email/confirm")?.get("token")?.jsonPrimitive?.content)
        assertEquals(ConfirmEmailModel.Status.Confirmed("new@example.com"), model.status.value)
        assertEquals("Email confirmed", model.heading)
        assertEquals("new@example.com", app.user.value?.email)
        assertEquals("Back to your account", model.backLabel)
    }

    @Test
    fun aWaitlistedAccountContinues() {
        app.useForTesting(CurrentUser.from(LooreJson.parseObject("""{"id":5,"username":"seowriter","approved":false}""")))
        assertEquals("Continue", ConfirmEmailModel(app, "t", scope).backLabel)
    }

    @Test
    fun anotherAccountsLinkSaysWhoseSessionThisIs() = test {
        backend.stub { json(403, """{"error":"This confirmation link was requested from a different Loore account. Sign in to that account to use it.","reason":"other_account"}""") }
        val model = ConfirmEmailModel(app, "tok", scope)
        model.startOnce()
        model.confirmJob?.join()
        assertEquals("Not confirmed", model.heading)
        assertTrue(model.body.endsWith(" You are signed in as @seowriter."))
        assertEquals(ConfirmEmailModel.Action.SIGN_OUT, model.action)
    }

    @Test
    fun noAnswerOffersTryAgainWhichPostsAgain() = test {
        backend.server.shutdown()
        val model = ConfirmEmailModel(app, "tok", scope)
        model.startOnce()
        model.confirmJob?.join()
        assertEquals(ConfirmEmailModel.Action.RETRY, model.action)
        model.confirm()
        model.confirmJob?.join()
        assertEquals(ConfirmEmailModel.Action.RETRY, model.action)
    }

    @Test
    fun withoutATokenNothingIsPosted() = test {
        val model = ConfirmEmailModel(app, null, scope)
        model.startOnce()
        delay(100)
        assertTrue(calls.isEmpty())
        assertEquals("This link is incomplete", model.heading)
        assertEquals(ConfirmEmailModel.Action.BACK, model.action)
        assertNull(model.confirmJob)
    }

    @Test
    fun pastedLinkParsing() {
        assertEquals("abc123def456ghi789", AccountModel.confirmToken(" https://loore.org/confirm-email?token=abc123def456ghi789 "))
        assertEquals("xyz", AccountModel.confirmToken("/confirm-email?token=xyz"))
        assertEquals("abcdefghijklmnop-_", AccountModel.confirmToken("abcdefghijklmnop-_"))
        assertNull(AccountModel.confirmToken("https://loore.org/confirm-email"))
        assertNull(AccountModel.confirmToken("hello there"))
    }
}
