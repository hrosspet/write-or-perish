package org.loore.core.feature

import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.PrefillConsent

/** The rest of the Account page: email changes, the on/off settings and "Start from your tweets". */
class AccountSettingsTest : StubbedAppTest() {
    private val userJSON = """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,
        "external_content_available":true,"external_content_enabled":true,"share_v1_available":true}}"""

    @Test
    fun aNewAddressGetsItsLinkAndShowsAsPending() = test {
        backend.stub { json(200, """{"message":"sent","email":"old@example.com","pending_email":"new@example.com","pending_email_expired":false}""") }
        val model = AccountModel(app)
        model.setEmailInput(" new@example.com ")
        model.sendEmailLink(model.state.value.emailInput)
        assertEquals("new@example.com", body("POST /api/dashboard/email")?.get("email")?.jsonPrimitive?.content)
        assertEquals("new@example.com", app.user.value?.pendingEmail)
        assertEquals("", model.state.value.emailInput)
        assertTrue(model.pendingNotice!!.startsWith("Confirmation link sent to new@example.com."))
        model.sendEmailLink("new@example.com", resend = true)
        assertEquals("New link sent. The earlier one no longer works.", model.state.value.emailMessage?.text)
    }

    @Test
    fun cancellingAndRemovingUseTheirRoutes() = test {
        backend.stub { json(200, """{"email":null,"pending_email":null}""") }
        val model = AccountModel(app)
        model.cancelPendingEmail()
        model.removeEmail()
        assertEquals(listOf("DELETE /api/dashboard/email/pending", "DELETE /api/dashboard/email"), calls)
        assertEquals("Email removed. You sign in with X.", model.state.value.emailMessage?.text)
    }

    @Test
    fun aPastedConfirmationLinkConfirmsTheAddress() = test {
        backend.stub { json(200, """{"email":"new@example.com","pending_email":null}""") }
        val model = AccountModel(app)
        model.confirmPastedLink("Open https://loore.org/confirm-email?token=abc.DEF_123-xyz")
        assertNull("a sentence around the link is not a link", body("POST /api/dashboard/email/confirm"))
        model.confirmPastedLink("https://loore.org/confirm-email?token=abc.DEF_123-xyz")
        assertEquals("abc.DEF_123-xyz", body("POST /api/dashboard/email/confirm")?.get("token")?.jsonPrimitive?.content)
        assertEquals("new@example.com is now your sign-in address.", model.state.value.emailMessage?.text)
    }

    @Test
    fun confirmationTokensAreReadFromLinksPathsAndBareTokens() {
        assertEquals("t0k3n", AccountModel.confirmToken("https://loore.org/confirm-email?token=t0k3n"))
        assertEquals("t0k3n", AccountModel.confirmToken("/confirm-email?token=t0k3n&x=1"))
        assertEquals("abcdefghijklmnop-_.~", AccountModel.confirmToken(" abcdefghijklmnop-_.~ "))
        assertNull(AccountModel.confirmToken("short"))
        assertNull(AccountModel.confirmToken("https://loore.org/confirm-email?token="))
        assertNull(AccountModel.confirmToken("two words here and more"))
        // Review B5: a stray `%` is not a link and does not crash.
        assertNull(AccountModel.confirmToken("https://loore.org/confirm-email?token=abc%"))
        assertNull(AccountModel.confirmToken("/confirm-email?token=%zz"))
    }

    /** Review B1: opening Account saves no model for an account that has none; a replaced saved model is saved. */
    @Test
    fun theDefaultModelPickersSuggestionIsSavedOnlyOverASavedModel() {
        assertTrue(!AccountModel.savesSuggestedModel(saved = null, suggested = "claude-opus-5.5"))
        assertTrue(AccountModel.savesSuggestedModel(saved = "claude-opus-4", suggested = "claude-opus-5.5"))
        assertTrue(!AccountModel.savesSuggestedModel(saved = "claude-opus-5.5", suggested = "claude-opus-5.5"))
    }

    @Test
    fun aSwitchSendsItsFieldAndAFailureSaysWhy() = test {
        app.useForTesting(USER.copy(externalContentAvailable = true, externalContentEnabled = true, shareV1Available = true))
        backend.stub { r ->
            if (r.json?.containsKey("public_sharing_enabled") == true) json(400, """{"error":"Not now."}""") else json(200, userJSON)
        }
        val model = AccountModel(app)
        assertTrue(model.shows(AccountModel.Switch.EXTERNAL_REFERENCES))
        model.saveSwitch(AccountModel.Switch.EXTERNAL_REFERENCES, on = false)
        assertEquals(false, body("PUT /api/dashboard/user")?.get("external_content_enabled")?.jsonPrimitive?.boolean)
        model.saveSwitch(AccountModel.Switch.PUBLIC_SHARING, on = true)
        assertEquals("Not now.", model.state.value.switchErrors["public_sharing_enabled"])
        assertEquals(false, model.isOn(AccountModel.Switch.PUBLIC_SHARING))
    }

    /**
     * The web's helper (`AccountPage.js`) with the iPhone's last sentence for
     * a phone with Loore in the share sheet (the Beta walk of 2026-12-12); its
     * last "References page" links to the sources. Peter, 2026-12-11, on
     * "Experimental": "It's no longer experimental, I've been using it for months".
     */
    @Test
    fun externalReferencesHelperIsTheWebs() {
        val setting = AccountModel.Switch.EXTERNAL_REFERENCES
        assertEquals(
            "Let Loore also search your saved external references (imported tweets, bookmarks and clipped web pages) " +
                "during conversations, and quote what it finds. Your own archive is always searchable; this switch " +
                "only adds references. When it is off, the Chrome clipper does not save pages, and Loore does not " +
                "index your saved references or read them for its nightly digest; they stay on your References page. " +
                "See how to save pages with the share sheet, or add bookmarks, on the References page.",
            setting.helper,
        )
        assertEquals("References page", setting.helperLink)
        assertTrue(setting.helper!!.endsWith("${setting.helperLink}."))
        assertTrue("Experimental" !in setting.helper!!)
        assertTrue("Import page" !in setting.helper!!)
    }

    @Test
    fun theTweetSeedAnswerIsSentAsChosen() = test {
        app.useForTesting(USER.copy(twitterLogin = true, twitterHandle = "seo"))
        backend.stub { json(200, userJSON) }
        val model = AccountModel(app)
        assertTrue(model.showsTweetSeed)
        model.saveTweetSeed(PrefillConsent.NO)
        assertEquals("no", body("PUT /api/dashboard/user")?.get("prefill_consent")?.jsonPrimitive?.content)
        assertTrue(AccountModel.tweetSeedHelp(USER.copy(twitterHandle = "seo")).startsWith("With Yes, Loore fills your account with your public tweets as @seo "))
    }

    /** A.202: "Fill your account from your tweets", the web's and the iPhone's words. */
    @Test
    fun theTweetSeedTextIsTheWebsText() {
        val prefilled = USER.copy(twitterLogin = true, twitterHandle = "sw", prefilledHandle = "sw_tw")
        assertEquals(
            "With Yes, Loore fills your account with your public tweets as @sw_tw from the Community " +
                "Archive, as private entries that no other user can read, and drafts your profile from them. " +
                "With No, it brings in no more of them " +
                "and leaves the ones it brought in out whenever it reads through your writing. What it " +
                "already made stays: those tweets, which you can delete, and your profile and intentions, " +
                "which Loore keeps using in replies and Glean until you edit them. Until you answer, Loore " +
                "may still bring them in.",
            AccountModel.tweetSeedHelp(prefilled),
        )
        val answered = AccountModel.tweetSeedHelp(USER.copy(twitterLogin = true, twitterHandle = "sw", prefillConsent = PrefillConsent.YES))
        assertTrue(answered.startsWith("With Yes, Loore fills your account with your public tweets as @sw "))
        assertTrue("Until you answer" !in answered)
    }
}
