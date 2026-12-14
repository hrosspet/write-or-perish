package org.loore.core.feature

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.CurrentUser
import org.loore.core.model.LooreDate
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiEvent
import org.loore.core.state.AppEnvironment
import org.loore.core.state.Phase
import java.time.Instant

/** 2026-10-09 12:00 UTC; 30 days later is 8 November. */
private val PINNED_NOW: Instant = Instant.ofEpochSecond(1_791_547_200)

private val DELETION_INFO = buildJsonObject {
    put("grace_days", 30)
    put("username_reserve_days", 365)
    put("confirm_by_email", false)
    put("link_expires_in", 3600)
}

/** Ports of `DeleteAccountModelTests` and `ConfirmAccountDeletionModelTests` (the web's account deletion tests). */
class DeleteAccountTest : StubbedAppTest() {
    private fun signIn(fields: Map<String, kotlinx.serialization.json.JsonElement> = emptyMap()) {
        val user = JsonObject(
            mapOf(
                "id" to JsonPrimitive(5), "username" to JsonPrimitive("seowriter"), "approved" to JsonPrimitive(true),
                "terms_up_to_date" to JsonPrimitive(true), "account_deletion" to DELETION_INFO,
            ) + fields,
        )
        app.useForTesting(CurrentUser.from(user))
    }

    private fun model() = DeleteAccountModel(app) { PINNED_NOW }
    private val deleteDate get() = AccountRestoreModel.formatDate(AccountDeletionTexts.dateAfter(30, PINNED_NOW))

    @Test
    fun offeredOnlyWhenTheServerHasAccountDeletionAndTheLastAdminSeesWhy() {
        assertFalse("the fixture user has no account_deletion", DeleteAccountModel(app).isAvailable)
        signIn()
        assertTrue(DeleteAccountModel(app).isAvailable)
        signIn(
            mapOf(
                "is_admin" to JsonPrimitive(true),
                "account_deletion" to buildJsonObject {
                    put("grace_days", 30)
                    putJsonObject("refusal") {
                        put("code", "last_admin")
                        put("message", "This is the last admin account. Make another account an admin first.")
                    }
                },
            ),
        )
        assertEquals("This is the last admin account. Make another account an admin first.", model().refusal)
    }

    @Test
    fun theDialogSaysWhatHappensAndWhenInTheWebsWords() {
        signIn()
        val model = model()
        val p = model.dialogParagraphs
        assertEquals(3, p.size)
        assertEquals("Your account is deleted at once and you are signed out everywhere. Nobody can see your public writing any more.", p[0])
        assertTrue(p[1].startsWith("If you change your mind, you can still restore it by signing in until $deleteDate (30 days). After that it is deleted forever, with everything in it: your entries and recordings, the AI's replies,"))
        assertTrue(p[1].endsWith("Loore keeps a record of what your AI use cost, without your name."))
        assertEquals("Once it is deleted forever, nobody else can take your username for 365 days.", p[2])
        assertEquals("Delete my account", model.confirmTitle)
        assertEquals("Signs you out now. If you change your mind, you can still restore it until $deleteDate.", model.confirmSubtitle)
        assertEquals(
            "Deletes your account at once and signs you out everywhere. If you change your mind, you can still restore it by signing in within 30 days; after that it is deleted forever, with everything in it.",
            model.sectionText,
        )
    }

    /**
     * The Beta walk of 2026-12-12 (web and iPhone, #897 and #899): an account
     * with an email address was told "deleted at once" and then "Nothing
     * happens until you open it and confirm there". It hears only what is
     * true for it, in the dialog and in the sentence above the button.
     */
    @Test
    fun anAccountThatConfirmsByEmailIsNotToldAtOnce() {
        signIn(
            mapOf(
                "email" to JsonPrimitive("seo@example.com"),
                "account_deletion" to JsonObject(DELETION_INFO + ("confirm_by_email" to JsonPrimitive(true))),
            ),
        )
        val model = model()
        assertTrue(model.confirmsByEmail)
        val p = model.dialogParagraphs
        assertEquals(
            "Once you confirm from the link Loore emails you, your account is deleted and you are signed out " +
                "everywhere. Nobody can see your public writing any more.",
            p[0],
        )
        assertTrue(p[1].startsWith("If you change your mind, you can still restore it by signing in for 30 days after you confirm. After that it is deleted forever,"))
        assertFalse(p.joinToString(" ").contains("at once"))
        assertEquals("Email me the confirmation link", model.confirmTitle)
        assertEquals(
            "Deletes your account once you confirm from the link Loore emails you, and signs you out everywhere. " +
                "If you change your mind, you can still restore it by signing in for 30 days after you confirm; " +
                "after that it is deleted forever, with everything in it.",
            model.sectionText,
        )
    }

    /** The deletion date reads "November 8, 2026", month first (the web's `formatDeletionDate` in an en-US browser; Peter, 2026-12-14). */
    @Test
    fun theDeletionDateIsWrittenDayFirst() {
        assertEquals("November 8, 2026", deleteDate)
        assertEquals("January 10, 2027", AccountRestoreModel.formatDate(Instant.parse("2027-01-10T12:00:00Z"), java.time.ZoneOffset.UTC))
        assertEquals("", AccountRestoreModel.formatDate(null))
    }

    @Test
    fun aWaitingWritingDeletionAndXAreMentioned() {
        signIn(
            mapOf(
                "data_deletion" to buildJsonObject {
                    put("status", "scheduled")
                    put("purge_at", "2026-10-20T08:00:00Z")
                    put("x_connected", true)
                },
            ),
        )
        val p = model().dialogParagraphs
        assertEquals(5, p.size)
        assertEquals(
            "This replaces your request to delete all your content: everything is deleted forever on $deleteDate instead. If you restore your account, your content comes back too.",
            p[3],
        )
        assertTrue(p[4].startsWith("Loore also forgets your X connection for bookmarks and removes its access on X. If X still lists Loore afterwards, remove it yourself: on X, open Settings and privacy"))
        signIn(mapOf("data_deletion" to buildJsonObject { put("status", "done"); put("x_connected", false) }))
        assertEquals("a finished writing deletion is not replaced", 3, model().dialogParagraphs.size)
        val steps = AccountDeletionTexts.X_REMOVE_ACCESS_STEPS
        signIn(mapOf("account_deletion" to buildJsonObject { put("x_sign_in", true); put("x_sign_in_revocable", true) }))
        assertEquals(
            "Loore also removes the access to your X account that signing in with X gave it. If X still lists Loore afterwards, remove it yourself: $steps",
            model().dialogParagraphs.last(),
        )
        signIn(mapOf("account_deletion" to buildJsonObject { put("x_sign_in", true); put("x_sign_in_revocable", false) }))
        assertEquals("You sign in with X, so X may list Loore as an app with access to your account. To remove it: $steps", model().dialogParagraphs.last())
        assertNull(AccountDeletionTexts.xNote(false, AccountDeletionInfo()))
    }

    @Test
    fun theDeleteButtonWaitsForTheUsername() = test {
        signIn()
        val model = model()
        assertFalse(model.canConfirm)
        model.setTyped("seowrite")
        assertFalse(model.requestDeletion())
        assertTrue("nothing is sent until the username matches", calls.isEmpty())
        model.setTyped("  SeoWriter ")
        assertTrue("case and surrounding spaces do not matter, as on the web", model.canConfirm)
    }

    @Test
    fun anAccountWithoutEmailIsScheduledAndSignedOut() = test {
        signIn()
        backend.stub { json(202, """{"status":"scheduled","delete_on":"2026-11-08T12:00:00Z","grace_days":30}""") }
        val model = model()
        model.setTyped("seowriter")
        assertTrue(model.requestDeletion())
        assertEquals(listOf("POST /api/account/delete"), calls)
        assertEquals("seowriter", body("POST /api/account/delete")?.get("confirm")?.jsonPrimitive?.content)
        val deleteOn = LooreDate.parse("2026-11-08T12:00:00Z")
        assertEquals(Phase.AccountDeleted(deleteOn), app.phase.value)
        assertNull(app.user.value)
        // Answers still in flight from the signed-out session change nothing.
        app.handle(ApiEvent.Unauthorized())
        assertEquals(Phase.AccountDeleted(deleteOn), app.phase.value)
        app.leaveAccountDeletionScreen()
        assertEquals(Phase.SignedOut, app.phase.value)
    }

    @Test
    fun anEmailAccountGetsTheLinkAndStaysSignedIn() = test {
        signIn(
            mapOf(
                "email" to JsonPrimitive("a@example.com"),
                "account_deletion" to buildJsonObject { put("grace_days", 30); put("confirm_by_email", true); put("link_expires_in", 3600) },
            ),
        )
        val model = model()
        assertEquals("Email me the confirmation link", model.confirmTitle)
        assertEquals("Nothing changes until you confirm from the link.", model.confirmSubtitle)
        backend.stub { json(202, """{"status":"confirm_email","expires_in":3600}""") }
        model.setTyped("seowriter")
        assertTrue(model.requestDeletion())
        assertTrue(model.state.value.linkSent)
        assertEquals(Phase.SignedIn, app.phase.value)
        assertEquals(
            "Check your email: Loore sent a confirmation link to a@example.com. Nothing changes until you open it and confirm there. The link works for 60 minutes.",
            model.linkSentText,
        )
    }

    @Test
    fun aRefusalShowsTheServersReasonAndNoAnswerTheWebsFallback() = test {
        signIn(mapOf("is_admin" to JsonPrimitive(true)))
        backend.stub { json(409, """{"error":"This is the last admin account. Make another account an admin first.","code":"last_admin"}""") }
        val model = model()
        model.setTyped("seowriter")
        assertFalse(model.requestDeletion())
        assertEquals("This is the last admin account. Make another account an admin first.", model.state.value.error)
        assertEquals(Phase.SignedIn, app.phase.value)
        assertFalse(model.state.value.busy)
        backend.server.shutdown() // no answer
        model.requestDeletion()
        assertEquals(DeleteAccountModel.REQUEST_FAILED, model.state.value.error)
        model.dialogOpened()
        assertNull(model.state.value.error)
        assertEquals("the dialog opens empty", "", model.state.value.typed)
    }

    @Test
    fun confirmingTheLinkPostsTheTokenAndSignsOut() = test {
        signIn(mapOf("email" to JsonPrimitive("a@example.com")))
        backend.stub { json(202, """{"status":"scheduled","delete_on":"2026-11-08T12:00:00Z","grace_days":30}""") }
        val model = ConfirmAccountDeletionModel(app, "tok123") { PINNED_NOW }
        assertEquals("Delete @seowriter?", model.heading)
        assertEquals(
            "When you confirm, your account is deleted and you are signed out everywhere. If you change your mind, you can still restore it by signing in until $deleteDate; after that it is deleted forever, with everything in it.",
            model.message,
        )
        assertTrue("showing the question sends nothing", calls.isEmpty())
        model.confirm()
        assertEquals(listOf("POST /api/account/delete/confirm"), calls)
        assertEquals("tok123", body("POST /api/account/delete/confirm")?.get("token")?.jsonPrimitive?.content)
        assertEquals(Phase.AccountDeleted(LooreDate.parse("2026-11-08T12:00:00Z")), app.phase.value)
    }

    @Test
    fun theLinksFailuresAndAMissingToken() = test {
        signIn(
            mapOf(
                "email" to JsonPrimitive("a@example.com"),
                "data_deletion" to buildJsonObject { put("status", "scheduled"); put("purge_at", "2026-11-01T08:00:00Z"); put("restorable", true) },
            ),
        )
        val restoring = ConfirmAccountDeletionModel(app, "tok") { PINNED_NOW }
        assertTrue(restoring.message.endsWith("with everything in it. If you restore your account, the content you deleted comes back too."))
        backend.stub { json(403, """{"error":"This link was sent for a different Loore account. Sign in to that account to use it.","reason":"other_account"}""") }
        restoring.confirm()
        assertEquals(
            "This link was sent for a different Loore account. Sign in to that account to use it. You are signed in as @seowriter.",
            restoring.failureText,
        )
        assertTrue(restoring.offersSignOut)
        assertEquals(Phase.SignedIn, app.phase.value)
        backend.stub { json(400, """{"error":"This confirmation link is no longer valid. Ask for the deletion again on the Account page.","reason":"invalid_or_expired"}""") }
        val expired = ConfirmAccountDeletionModel(app, "tok")
        expired.confirm()
        assertEquals("This confirmation link is no longer valid. Ask for the deletion again on the Account page.", expired.failureText)
        assertFalse(expired.offersSignOut)
        val before = calls.size
        val empty = ConfirmAccountDeletionModel(app, "")
        assertEquals("This link is incomplete", empty.heading)
        assertEquals("Open the link from the email again, or ask for the deletion again on the Account page.", empty.message)
        empty.confirm()
        assertEquals(before, calls.size)
    }

    @Test
    fun pastedLinkParsingAndTheRoute() {
        val t = AccountDeletionTexts::token
        assertEquals("abc.DEF-ghi_789", t(" https://loore.org/confirm-account-deletion?token=abc.DEF-ghi_789 "))
        assertEquals("abc", t("https://staging.loore.org/confirm-account-deletion?token=abc&amp;x=1."))
        assertEquals("xyz", t("Open https://loore.org/confirm-account-deletion?token=xyz to confirm"))
        assertEquals("xyz", t("/confirm-account-deletion?token=xyz"))
        assertEquals("eyJ1c2VyX2lkIjo1fQ.ZwX1aQ.sig-nature_x", t("eyJ1c2VyX2lkIjo1fQ.ZwX1aQ.sig-nature_x"))
        assertNull(t("https://loore.org/confirm-account-deletion"))
        assertNull("a sign-in link is not a deletion link", t("https://loore.org/auth/magic-link/verify?token=abcdefghijklmnop"))
        assertNull(t("https://loore.org/confirm-email?token=abcdefghijklmnop"))
        assertNull(t("hello there"))
        assertNull(t(""))
        assertEquals(
            AppRoute.ConfirmAccountDeletion("abc"),
            AppRoute.parse("https://loore.org/confirm-account-deletion?token=abc", AppEnvironment.PRODUCTION),
        )
        assertEquals(AppTab.MORE, AppRoute.parse("/confirm-account-deletion?token=abc", AppEnvironment.PRODUCTION)?.preferredTab)
    }
}
