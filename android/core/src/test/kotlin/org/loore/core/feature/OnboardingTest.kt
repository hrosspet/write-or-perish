package org.loore.core.feature

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrefillConsent
import org.loore.core.model.StartingPoint
import org.loore.core.nav.AppTab
import org.loore.core.nav.WorkspaceDocument

/** Ports of `StartingPointTests` (#698) and the prefill consent card. */
class OnboardingTest : StubbedAppTest() {
    private fun signIn(fields: Map<String, JsonElement> = emptyMap()) {
        val user = JsonObject(
            mapOf(
                "id" to JsonPrimitive(5), "username" to JsonPrimitive("seowriter"), "approved" to JsonPrimitive(false),
                "terms_up_to_date" to JsonPrimitive(true), "twitter_login" to JsonPrimitive(true),
            ) + fields,
        )
        app.useForTesting(CurrentUser.from(user))
    }

    @Test
    fun theUserCarriesTheStartingPoint() {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing"); put("done", 3); put("total", 7) }))
        assertEquals(StartingPoint("preparing", 3, 7), app.user.value?.startingPoint)
        assertTrue(app.user.value?.startingPoint?.isUnderWay == true)
        signIn(mapOf("starting_point" to JsonNull))
        assertNull(app.user.value?.startingPoint)
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "ready") }))
        assertFalse(app.user.value?.startingPoint?.isUnderWay == true)
    }

    @Test
    fun whenReadyThePersonIsLetInAndTheProfileOpens() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing") }))
        backend.stub { r ->
            when (r.path) {
                "/api/dashboard/starting-point" -> json(200, """{"starting_point":{"status":"ready","done":7,"total":7},"approved":true}""")
                else -> json(200, """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true}}""")
            }
        }
        app.router.select(AppTab.REFLECT)
        app.router.workspace.value = WorkspaceDocument.Todo
        val model = StartingPointModel(app, "preparing")
        assertFalse(model.checkOnce())
        assertEquals("ready", model.status.value)
        assertEquals("who-am-I reloaded: the app leaves the waitlist", true, app.user.value?.approved)
        assertTrue(calls.contains("GET /api/dashboard/"))
        assertEquals(AppTab.ARTIFACTS, app.router.selectedTab.value)
        assertEquals("their profile opens", WorkspaceDocument.Profile, app.router.workspace.value)
    }

    @Test
    fun whileLoadingItKeepsAskingAndANothingStops() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "checking") }))
        backend.stub { json(200, """{"starting_point":{"status":"preparing"},"approved":false}""") }
        val model = StartingPointModel(app, "checking")
        assertTrue(model.checkOnce())
        assertEquals("preparing", model.status.value)
        backend.stub { json(200, """{"starting_point":null,"approved":false}""") }
        assertFalse("no material: nothing more to wait for", model.checkOnce())
        assertEquals("none", model.status.value)
        backend.stub { json(500, """{"error":"down"}""") }
        val retried = StartingPointModel(app, "preparing")
        assertTrue("a missed check is retried", retried.checkOnce())
        assertEquals("preparing", retried.status.value)
        backend.stub { json(200, """{"starting_point":{"status":"failed"},"approved":false}""") }
        val failed = StartingPointModel(app, "preparing")
        assertFalse(failed.checkOnce())
        assertEquals("Your starting point isn't ready yet.", StartingPointModel.title(failed.status.value))
        assertEquals(false, app.user.value?.approved)
        assertEquals(
            "Your public tweets and the profile drafted from them are on their way into your Loore. This can take a few minutes; your profile opens here when it's ready.",
            StartingPointModel.text("preparing"),
        )
        assertEquals("Something went wrong while bringing it in. We've been alerted and will set it up for you.", StartingPointModel.text("failed"))
    }

    @Test
    fun theCardAsksXSignInsOnceAndSavesTheAnswer() = test {
        signIn()
        val model = PrefillConsentModel(app)
        assertTrue(model.shows(app.user.value!!))
        backend.stub { json(200, """{"user":{"id":5,"username":"seowriter","approved":false,"twitter_login":true,"prefill_consent":"yes"}}""") }
        model.answer(PrefillConsent.YES)
        assertEquals("yes", body("PUT /api/dashboard/user")?.get("prefill_consent")?.jsonPrimitive?.content)
        assertEquals(PrefillConsent.YES, model.state.value.answered)
        assertTrue("the card stays to say what the answer does", model.shows(app.user.value!!))
        assertEquals(
            "Noted. We'll seed your Loore from your public tweets and have first drafts of your artifacts — like your profile and intentions — waiting when you come in.",
            PrefillConsentModel.noted(app.user.value!!, PrefillConsent.YES),
        )
        signIn(mapOf("twitter_login" to JsonPrimitive(false)))
        assertFalse("an email sign-in is not asked here", PrefillConsentModel(app).shows(app.user.value!!))
        assertEquals(
            "Noted. You'll start from a blank page — you can always seed from your tweets later, from Settings.",
            PrefillConsentModel.noted(app.user.value!!, PrefillConsent.NO),
        )
    }
}
