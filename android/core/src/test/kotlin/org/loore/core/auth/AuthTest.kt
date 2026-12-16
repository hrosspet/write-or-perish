package org.loore.core.auth

import kotlinx.coroutines.runBlocking
import okhttp3.Cookie
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.TestBackend
import org.loore.core.net.MemoryCookieJar
import org.loore.core.state.AppEnvironment
import java.time.Duration
import java.time.Instant
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/** Port of `CookieVaultTests` (ios/LooreTests/AuthTests.swift). */
class CookieVaultTest {
    private val day: Duration = Duration.ofDays(1)
    private val now: Instant = Instant.ofEpochSecond(1_790_000_000)

    private fun cookie(name: String, value: String, domain: String = "loore.org", expires: Instant? = null): Cookie =
        StoredCookie(name, value, domain, expires = expires, isSecure = true).toCookie(sessionOnly = expires == null)

    @Test
    fun capturesOnlyAuthCookiesForTheHost() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)
        val changed = vault.capture(
            listOf(
                cookie("session", "s1"),
                cookie("remember_token", "5|abc", expires = now.plus(day.multipliedBy(30))),
                cookie("other", "x"),
                cookie("session", "foreign", domain = "staging.loore.org"),
            ),
            now,
        )
        assertTrue(changed)
        val record = vault.load()!!
        assertEquals(listOf("remember_token", "session"), record.cookies.map { it.name })
        assertEquals("s1", record.cookie("session")?.value)
        assertEquals(now, record.signedInAt)
        assertEquals(now.plus(day.multipliedBy(30)).toEpochMilli(), record.expiresAt.toEpochMilli())
    }

    @Test
    fun noAuthCookiesMeansNoChange() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)
        assertFalse(vault.capture(listOf(cookie("other", "x")), now))
        assertNull(vault.load())
    }

    @Test
    fun restoreHonoursTheCookieExpiry() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)
        vault.capture(listOf(cookie("session", "s1"), cookie("remember_token", "5|abc", expires = now.plus(day.multipliedBy(30)))), now)
        val early = vault.cookiesToRestore(now.plus(day.multipliedBy(29)))
        assertEquals(setOf("session", "remember_token"), early.map { it.name }.toSet())
        val session = early.first { it.name == "session" }
        assertFalse("the Flask session cookie is restored as a session cookie", session.persistent)
        assertTrue(session.httpOnly)
        assertTrue(session.secure)
        // 30 days after sign-in: nothing is restored even though the server would accept the token.
        assertEquals(emptyList<Cookie>(), vault.cookiesToRestore(now.plus(day.multipliedBy(30)).plusSeconds(1)))
        assertNull("an expired record is deleted", vault.load())
    }

    @Test
    fun refreshedSessionKeepsTheSignInDate() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)
        val expiry = now.plus(day.multipliedBy(30))
        vault.capture(listOf(cookie("session", "s1"), cookie("remember_token", "5|abc", expires = expiry)), now)
        val later = now.plus(day.multipliedBy(10))
        assertTrue(vault.capture(listOf(cookie("session", "s2")), later))
        val record = vault.load()!!
        assertEquals("s2", record.cookie("session")?.value)
        assertEquals("kept from before", "5|abc", record.cookie("remember_token")?.value)
        assertEquals(now, record.signedInAt)
        assertFalse("unchanged: no write", vault.capture(listOf(cookie("session", "s2")), later))
    }

    @Test
    fun newRememberTokenIsANewSignIn() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)
        vault.capture(listOf(cookie("remember_token", "5|old", expires = now.plus(day.multipliedBy(30)))), now)
        val later = now.plus(day.multipliedBy(20))
        vault.capture(listOf(cookie("remember_token", "5|new", expires = later.plus(day.multipliedBy(30)))), later)
        assertEquals(later, vault.load()?.signedInAt)
        assertEquals(1, vault.cookiesToRestore(now.plus(day.multipliedBy(40))).size)
    }

    @Test
    fun sessionOnlySignInGetsThirtyDays() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.LOCAL, host = "10.0.2.2")
        vault.capture(listOf(cookie("session", "dev", domain = "10.0.2.2")), now)
        assertEquals(now.plus(CookieVault.FALLBACK_LIFETIME), vault.load()?.expiresAt)
        assertEquals("10.0.2.2", vault.cookiesToRestore(now.plus(day)).first().domain)
    }

    @Test
    fun environmentsAreSeparate() {
        val store = InMemorySecureStore()
        CookieVault(store, AppEnvironment.PRODUCTION).capture(listOf(cookie("session", "p")), now)
        val staging = CookieVault(store, AppEnvironment.STAGING)
        assertNull(staging.load())
        staging.capture(listOf(cookie("session", "s", domain = "staging.loore.org")), now)
        staging.clear()
        assertNotNull(CookieVault(store, AppEnvironment.PRODUCTION).load())
    }

    @Test
    fun restoredCookiesAreSentToTheBackend() {
        val vault = CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)
        vault.capture(listOf(cookie("session", "s1"), cookie("remember_token", "t", expires = Instant.now().plus(day.multipliedBy(30)))))
        val jar = MemoryCookieJar()
        vault.cookiesToRestore().forEach(jar::set)
        val names = jar.loadForRequest("https://loore.org/api/dashboard/".toHttpUrl()).map { it.name }.toSet()
        assertEquals(setOf("session", "remember_token"), names)
        assertTrue(jar.loadForRequest("https://staging.loore.org/api/dashboard/".toHttpUrl()).isEmpty())
    }

    @Test
    fun domainMatching() {
        assertTrue(CookieVault.domainMatches("loore.org", "loore.org"))
        assertTrue(CookieVault.domainMatches(".loore.org", "staging.loore.org"))
        assertTrue(CookieVault.domainMatches(".loore.org", "loore.org"))
        assertFalse(CookieVault.domainMatches("loore.org", "staging.loore.org"))
        assertFalse(CookieVault.domainMatches("evil-loore.org", "loore.org"))
    }

    @Test
    fun theRecordSurvivesItsJson() {
        val record = VaultRecord(
            listOf(StoredCookie("session", "a=b", "loore.org", expires = null, isSecure = true)),
            now, now.plus(day),
        )
        assertEquals(record.copy(cookies = record.cookies.map { it.copy(sameSite = "Lax") }), VaultRecord.parse(record.toJsonText()))
    }
}

/** The encrypted store the sign-in record lives in (§3.6), with a software key in place of the Keystore. */
class EncryptedFileStoreTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val keys = mutableMapOf<String, SecretKey>()
    private val provider = KeyProvider { alias ->
        keys.getOrPut(alias) { KeyGenerator.getInstance("AES").apply { init(256) }.generateKey() }
    }

    @Test
    fun roundTripWithoutPlaintextOnDisk() {
        val store = EncryptedFileStore(folder.root, provider)
        val secret = """{"cookies":[{"name":"remember_token","value":"5|secret-value"}]}""".toByteArray()
        assertTrue(store.set("cookies.production", secret))
        assertArrayEquals(secret, store.data("cookies.production"))
        val onDisk = folder.root.listFiles()!!.single().readBytes()
        assertFalse(String(onDisk, Charsets.ISO_8859_1).contains("secret-value"))
        assertEquals(setOf("org.loore.app.auth.cookies.production"), keys.keys)
    }

    @Test
    fun eachEnvironmentHasItsOwnKeyAndFile() {
        val store = EncryptedFileStore(folder.root, provider)
        store.set("cookies.production", "p".toByteArray())
        store.set("cookies.staging", "s".toByteArray())
        assertEquals(2, keys.size)
        store.remove("cookies.staging")
        assertNull(store.data("cookies.staging"))
        assertArrayEquals("p".toByteArray(), store.data("cookies.production"))
    }

    @Test
    fun aChangedFileOrALostKeyReadsAsSignedOut() {
        val store = EncryptedFileStore(folder.root, provider)
        store.set("cookies.production", "value".toByteArray())
        val file = folder.root.listFiles()!!.single()
        val bytes = file.readBytes()
        bytes[bytes.size - 1] = (bytes[bytes.size - 1].toInt() xor 1).toByte()
        file.writeBytes(bytes)
        assertNull(store.data("cookies.production"))
        assertFalse("the unreadable record is deleted", file.exists())

        store.set("cookies.production", "value".toByteArray())
        keys.clear() // a new key: the old record does not decrypt
        assertNull(store.data("cookies.production"))
    }

    /** A keystore that is busy for a moment reads nothing now and keeps the sign-in. */
    @Test
    fun passingKeystoreTroubleKeepsTheRecord() {
        var busy = false
        val store = EncryptedFileStore(folder.root, KeyProvider { alias ->
            if (busy) throw java.security.KeyStoreException("busy")
            provider.key(alias)
        })
        store.set("cookies.production", "value".toByteArray())
        busy = true
        assertNull(store.data("cookies.production"))
        assertFalse(store.set("cookies.production", "other".toByteArray()))
        assertTrue("kept", folder.root.listFiles()!!.single().exists())
        busy = false
        assertArrayEquals("value".toByteArray(), store.data("cookies.production"))
    }

    /** A provider whose key fails to load while [broken]; deleting the entry makes a new one. */
    private inner class BreakingProvider(var broken: Boolean = false, val permanent: Boolean = false) : KeyProvider {
        val deleted = mutableListOf<String>()
        var loads = 0
        override fun key(alias: String): SecretKey {
            loads += 1
            if (broken) throw java.security.UnrecoverableKeyException("Failed to load key from keystore")
            return provider.key(alias)
        }

        override fun delete(alias: String) {
            deleted += alias
            keys.remove(alias)
            broken = false
        }

        override fun isPermanentlyInvalid(error: Throwable) = permanent
    }

    private val record get() = java.io.File(folder.root, "cookies.production.bin")

    /** Review B2: one failure (tried twice) keeps the sign-in; nothing is deleted. */
    @Test
    fun aKeyThatFailsInOneLaunchKeepsTheRecord() {
        val keys = BreakingProvider()
        val store = EncryptedFileStore(folder.root, keys, launchId = "first")
        store.set("cookies.production", "value".toByteArray())
        keys.broken = true
        assertNull(store.data("cookies.production"))
        assertNull(store.data("cookies.production"))
        assertTrue("kept", record.exists())
        assertTrue(keys.deleted.isEmpty())
        assertTrue("tried again at once", keys.loads >= 3)
        // The keystore is back: the record reads, and the strike goes.
        keys.broken = false
        assertArrayEquals("value".toByteArray(), store.data("cookies.production"))
        assertFalse(java.io.File(folder.root, "cookies.production.keyfail").exists())
    }

    /** A key that fails again in a later launch is replaced with its record, once, so saving works again. */
    @Test
    fun aKeyThatFailsAgainInALaterLaunchIsReplaced() {
        val keys = BreakingProvider()
        EncryptedFileStore(folder.root, keys, launchId = "first").set("cookies.production", "value".toByteArray())
        keys.broken = true
        assertNull(EncryptedFileStore(folder.root, keys, launchId = "first").data("cookies.production"))
        assertTrue(record.exists())
        val later = EncryptedFileStore(folder.root, keys, launchId = "second")
        assertNull(later.data("cookies.production"))
        assertEquals(listOf("org.loore.app.auth.cookies.production"), keys.deleted)
        assertFalse("the record sealed with the broken key is gone", record.exists())
        assertTrue(later.set("cookies.production", "new".toByteArray()))
        assertArrayEquals("new".toByteArray(), later.data("cookies.production"))
    }

    @Test
    fun aPermanentlyInvalidKeyIsReplacedAtOnce() {
        val keys = BreakingProvider(permanent = true)
        val store = EncryptedFileStore(folder.root, keys, launchId = "first")
        store.set("cookies.production", "value".toByteArray())
        keys.broken = true
        assertNull(store.data("cookies.production"))
        assertEquals(1, keys.deleted.size)
        assertFalse(record.exists())
    }

    @Test
    fun aKeyThatStaysBrokenIsNotReplacedAgainAndAgain() {
        var deletes = 0
        val broken = object : KeyProvider {
            override fun key(alias: String): SecretKey = throw java.security.UnrecoverableKeyException("bad key blob")
            override fun delete(alias: String) {
                deletes += 1
            }
        }
        assertFalse(EncryptedFileStore(folder.root, broken, launchId = "first").set("cookies.production", "value".toByteArray()))
        val later = EncryptedFileStore(folder.root, broken, launchId = "second")
        assertFalse(later.set("cookies.production", "value".toByteArray()))
        assertFalse(later.set("cookies.production", "value".toByteArray()))
        assertNull(later.data("cookies.production"))
        assertEquals(1, deletes)
    }
}

/** Port of `MagicLinkTests` and `InviteMismatchTests`. */
class MagicLinkTest {
    private val token = "eyJlbWFpbCI6InNlb3dyaXRlckBleGFtcGxlLmludmFsaWQifQ.aNwXYg.Qv9tKf3n2kLm8sPq1rT5uVw7xYz0AbCdEfGhIjK"

    @Test
    fun fullUrl() {
        assertEquals(token, MagicLink.extractToken("https://loore.org/auth/magic-link/verify?token=$token"))
        assertEquals(token, MagicLink.extractToken("http://localhost:5010/auth/magic-link/verify?token=$token"))
    }

    @Test
    fun urlInsideText() {
        val pasted = "Sign in to Loore:\n  https://loore.org/auth/magic-link/verify?token=$token.\nThis link expires in 15 minutes."
        assertEquals(token, MagicLink.extractToken(pasted))
        assertEquals("loore.org", MagicLink.linkHost(pasted))
    }

    @Test
    fun bareTokenAndWhitespace() {
        assertEquals(token, MagicLink.extractToken("  $token\n"))
    }

    @Test
    fun percentEncodedAndAmpersands() {
        assertEquals(token, MagicLink.extractToken("https://loore.org/auth/magic-link/verify?utm=x&amp;token=$token"))
        assertEquals(token, MagicLink.extractToken("token=$token&next=%2F"))
    }

    @Test
    fun rejectsNonsense() {
        assertNull(MagicLink.extractToken(""))
        assertNull(MagicLink.extractToken("hello there"))
        assertNull(MagicLink.extractToken("https://loore.org/log"))
        assertNull(MagicLink.extractToken("short"))
    }

    @Test
    fun redirectOutcomes() {
        assertEquals(MagicLink.VerifyOutcome.Success, MagicLink.outcome(302, "https://loore.org/dashboard"))
        assertEquals(MagicLink.VerifyOutcome.Success, MagicLink.outcome(302, "http://localhost:3001/welcome"))
        assertEquals(
            MagicLink.VerifyOutcome.Failure("invalid_or_expired"),
            MagicLink.outcome(302, "https://loore.org/login?error=invalid_or_expired"),
        )
        assertEquals(
            MagicLink.VerifyOutcome.Failure("confirm_needs_account"),
            MagicLink.outcome(302, "/login?error=confirm_needs_account&returnUrl=%2Fconfirm-email"),
        )
        assertEquals(MagicLink.VerifyOutcome.Failure(null), MagicLink.outcome(200, null))
    }

    @Test
    fun landingPathFollowsTheLinksNextUrl() {
        assertNull(MagicLink.landingPath("https://loore.org/dashboard"))
        assertNull(MagicLink.landingPath("https://loore.org/"))
        assertNull(MagicLink.landingPath(null))
        assertEquals("/welcome", MagicLink.landingPath("http://localhost:3001/welcome"))
        assertEquals("/confirm-email?token=abc", MagicLink.landingPath("https://loore.org/confirm-email?token=abc"))
        assertEquals("/account#email", MagicLink.landingPath("/account#email"))
        assertEquals("/node/41#reply-2", MagicLink.landingPath("https://loore.org/node/41#reply-2"))
    }

    @Test
    fun messagesMatchTheWeb() {
        assertEquals("This sign-in link has already been used. Please request a new one.", MagicLink.message("link_already_used"))
        assertEquals("This sign-in link is invalid or has expired. Please request a new one.", MagicLink.message("invalid_or_expired"))
        assertEquals(MagicLink.GENERIC_FAILURE, MagicLink.message("something_new"))
        assertEquals("Sign in with X was cancelled.", MagicLink.message("x_cancelled"))
    }

    @Test
    fun theHeldSignInIsNeitherASuccessNorAFailure() {
        assertEquals(MagicLink.VerifyOutcome.InviteMismatch("x"), MagicLink.outcome(302, "https://loore.org/invite-mismatch?for=x"))
        assertEquals(MagicLink.VerifyOutcome.InviteMismatch("email"), MagicLink.outcome(302, "http://localhost:3001/invite-mismatch?for=email"))
        assertEquals(MagicLink.VerifyOutcome.InviteMismatch(null), MagicLink.outcome(302, "/invite-mismatch"))
    }

    @Test
    fun theNoticeNamesTheKindNeverWhom() {
        assertEquals(
            "This invitation was made for a different email address or X account. It was made for an X account. If it was meant for you, sign in with that one. You can also continue without the invitation.",
            MagicLink.inviteMismatchText("x"),
        )
        assertEquals(
            "This invitation was made for a different email address or X account. It was made for an email address. If it was meant for you, sign in with that one. You can also continue without the invitation.",
            InviteMismatch("email").text,
        )
        for (kind in listOf("x", "email", null)) {
            val text = MagicLink.inviteMismatchText(kind)
            assertFalse(text.contains("@"))
            for (word in listOf("pay", "subscri", "$", "web", "Settings")) assertFalse(word, text.contains(word))
        }
    }
}

/** The sign-in calls against a test server: send, verify (the 302 and its cookies), the invite question, sign-out. */
class AuthServiceTest {
    private val backend = TestBackend()
    private val token = "eyJlbWFpbCI6InNlb3dyaXRlciJ9.aNwXYg.Qv9tKf3n2kLm8sPq1rT5uVw7xYz0"

    @After
    fun close() = backend.close()

    @Test
    fun theCalmMessageIsWhatTheScreenShows() = runBlocking {
        val wait = "If you asked a moment ago, the email is on its way. Please check your inbox, or try again in a few minutes."
        backend.enqueue(backend.json(429, """{"error":"$wait"}"""))
        try {
            backend.auth.sendMagicLink("someone@example.com")
            fail("a 429 is not a sent link")
        } catch (e: AuthFailure) {
            assertEquals(wait, e.message)
        }
        assertEquals("/auth/magic-link/send", backend.take().path)
    }

    @Test
    fun theSentAnswerIsTheSameForEveryAddress() = runBlocking {
        backend.enqueue(backend.json(200, """{"message":"If that email is associated with an account, you'll receive a sign-in link shortly."}"""))
        val answer = backend.auth.sendMagicLink(" someone@example.com ")
        assertTrue(answer.startsWith("If that email"))
        assertEquals("""{"email":"someone@example.com"}""", backend.take().body.readUtf8())
    }

    @Test
    fun aVerifiedLinkSignsInFromThe302sCookies() = runBlocking {
        backend.auth.startObservingCookies()
        backend.enqueue(
            MockResponse().setResponseCode(302)
                .addHeader("Location", "https://loore.org/welcome")
                .addHeader("Set-Cookie", "session=s1; Path=/; HttpOnly")
                .addHeader("Set-Cookie", "remember_token=5|abc; Path=/; Max-Age=2592000; HttpOnly"),
        )
        val landing = backend.auth.verifyMagicLink("Sign in: https://loore.org/auth/magic-link/verify?token=$token")
        assertEquals("/welcome", landing)
        val request = backend.take()
        assertEquals("/auth/magic-link/verify?token=$token", request.path)
        assertTrue(backend.auth.hasAuthCookies)
        assertEquals(setOf("remember_token", "session"), backend.vault.load()?.cookies?.map { it.name }?.toSet())
        // Nothing followed the redirect.
        assertEquals(1, backend.server.requestCount)
    }

    @Test
    fun aRefusedLinkSaysWhyAndNamesAnotherEnvironmentsHost() = runBlocking {
        backend.enqueue(MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/login?error=link_already_used"))
        try {
            backend.auth.verifyMagicLink("https://staging.loore.org/auth/magic-link/verify?token=$token")
            fail()
        } catch (e: AuthFailure) {
            assertEquals(
                "This sign-in link has already been used. Please request a new one. (This link is for staging.loore.org; the app is using Production.)",
                e.message,
            )
        }
        assertFalse(backend.auth.hasAuthCookies)
    }

    @Test
    fun notALinkIsRefusedWithoutACall() = runBlocking {
        try {
            backend.auth.verifyMagicLink("hello")
            fail()
        } catch (e: AuthFailure) {
            assertEquals(MagicLink.NOT_A_LINK, e.message)
        }
        assertEquals(0, backend.server.requestCount)
    }

    @Test
    fun theAcceptedLinkWithoutACookieSaysSo() = runBlocking {
        backend.enqueue(MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/dashboard"))
        try {
            backend.auth.verifyMagicLink(token)
            fail()
        } catch (e: AuthFailure) {
            assertEquals("Loore accepted the link but the sign-in cookie didn't arrive. Please try again.", e.message)
        }
    }

    @Test
    fun anInviteForSomeoneElseAsksAndContinues() = runBlocking {
        backend.auth.startObservingCookies()
        backend.enqueue(
            MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/invite-mismatch?for=x")
                .addHeader("Set-Cookie", "session=held; Path=/; HttpOnly"),
        )
        try {
            backend.auth.verifyMagicLink(token)
            fail()
        } catch (e: InviteMismatch) {
            assertEquals("x", e.kind)
        }
        backend.enqueue(backend.json(200, """{"redirect":"/welcome"}""", "Set-Cookie" to "session=signed-in; Path=/; HttpOnly"))
        assertEquals("/welcome", backend.auth.continueWithoutInvite())
        backend.take()
        val continued = backend.take()
        assertEquals("/auth/invite-choice/continue", continued.path)
        assertEquals("session=held", continued.getHeader("Cookie"))
        assertEquals("signed-in", backend.vault.load()?.cookie("session")?.value)
    }

    /** Review finding 3: a cookie arriving after Logout does not store the sign-in again; the next sign-in does. */
    @Test
    fun aCookieArrivingAfterLogoutIsNotStored() = runBlocking {
        backend.auth.startObservingCookies()
        backend.auth.signOut()
        backend.enqueue(backend.json(200, "{}", "Set-Cookie" to "remember_token=5|late; Path=/; Max-Age=2592000"))
        backend.client.get("/api/payments") { it }
        assertFalse("the late answer stores nothing", backend.vault.hasRecord)
        assertFalse("nor does the jar keep it for this process", backend.auth.hasAuthCookies)

        backend.enqueue(
            MockResponse().setResponseCode(302)
                .addHeader("Location", "https://loore.org/welcome")
                .addHeader("Set-Cookie", "session=s2; Path=/; HttpOnly")
                .addHeader("Set-Cookie", "remember_token=5|new; Path=/; Max-Age=2592000; HttpOnly"),
        )
        backend.auth.verifyMagicLink("https://loore.org/auth/magic-link/verify?token=$token")
        assertTrue("the next sign-in is stored", backend.vault.hasRecord)
    }

    /** A pasted link starts from an empty jar: a cookie left from before the sign-out is not carried into it. */
    @Test
    fun aSignInStartsFromAnEmptyJar() = runBlocking {
        backend.auth.startObservingCookies()
        backend.auth.signOut()
        backend.client.cookieJar.set(
            Cookie.Builder().name("remember_token").value("5|stale").hostOnlyDomain("127.0.0.1").path("/").build(),
        )
        backend.enqueue(
            MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/welcome")
                .addHeader("Set-Cookie", "session=s3; Path=/; HttpOnly"),
        )
        backend.auth.verifyMagicLink(token)
        assertEquals(null, backend.take().getHeader("Cookie"))
        assertEquals(setOf("session"), backend.vault.load()?.cookies?.map { it.name }?.toSet())
    }

    /** A refused link or a failed invite choice leaves no sign-in cookie, in the jar or stored, and later ones are refused. */
    @Test
    fun aFailedSignInAttemptLeavesNoSignInCookie() = runBlocking {
        backend.auth.startObservingCookies()
        backend.auth.signOut()
        backend.enqueue(
            MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/login?error=link_expired")
                .addHeader("Set-Cookie", "session=flash; Path=/; HttpOnly"),
        )
        try {
            backend.auth.verifyMagicLink(token)
            fail()
        } catch (e: AuthFailure) {
            // expected
        }
        assertFalse(backend.auth.hasAuthCookies)
        assertFalse(backend.vault.hasRecord)
        backend.enqueue(backend.json(200, "{}", "Set-Cookie" to "remember_token=5|late; Path=/; Max-Age=2592000"))
        backend.client.get("/api/x") { it }
        assertFalse(backend.auth.hasAuthCookies)

        // The invite choice: the held sign-in is kept for it, and goes when continuing fails.
        backend.enqueue(
            MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/invite-mismatch?for=x")
                .addHeader("Set-Cookie", "session=held; Path=/; HttpOnly"),
        )
        try {
            backend.auth.verifyMagicLink(token)
            fail()
        } catch (e: InviteMismatch) {
            assertTrue("held for the choice", backend.auth.hasAuthCookies)
        }
        backend.enqueue(backend.json(410, """{"error":"This sign-in has expired."}"""))
        try {
            backend.auth.continueWithoutInvite()
            fail()
        } catch (e: AuthFailure) {
            assertEquals("This sign-in has expired.", e.message)
        }
        assertFalse(backend.auth.hasAuthCookies)
        assertFalse(backend.vault.hasRecord)
    }

    /**
     * Review 3, finding 7: a stored record this launch could not read (kept by
     * the store for a later launch) survives a failed sign-in attempt; nothing
     * is stored while an attempt is on its way.
     */
    @Test
    fun aFailedAttemptLeavesTheStoredRecordAlone() = runBlocking {
        backend.auth.startObservingCookies()
        // A record an earlier launch stored.
        backend.vault.capture(
            listOf(Cookie.Builder().name("remember_token").value("5|kept").hostOnlyDomain("127.0.0.1").path("/").build()),
        )
        assertTrue(backend.vault.hasRecord)
        backend.enqueue(
            MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/login?error=link_expired")
                .addHeader("Set-Cookie", "session=flash; Path=/; HttpOnly"),
        )
        try {
            backend.auth.verifyMagicLink(token)
            fail()
        } catch (e: AuthFailure) {
            // expected
        }
        assertEquals("the kept record stays as it was", "5|kept", backend.vault.load()?.cookie("remember_token")?.value)
        assertFalse(backend.vault.load()?.cookies.orEmpty().any { it.name == "session" })
    }

    /** A debug session cookie signs this process in and is never stored, nor is anything collected after it. */
    @Test
    fun anInjectedSessionCookieIsNeverStored() = runBlocking {
        backend.auth.startObservingCookies()
        backend.auth.injectSessionCookie("debug-session")
        assertTrue(backend.auth.hasAuthCookies)
        assertFalse(backend.vault.hasRecord)
        backend.enqueue(backend.json(200, "{}", "Set-Cookie" to "remember_token=5|abc; Path=/; Max-Age=2592000"))
        backend.client.get("/api/x") { it }
        assertTrue(backend.auth.hasAuthCookies)
        assertFalse("a later cookie does not store the sign-in", backend.vault.hasRecord)
    }

    @Test
    fun signOutCallsLogoutAndForgetsEverything() = runBlocking {
        backend.auth.startObservingCookies()
        backend.enqueue(backend.json(200, "{}", "Set-Cookie" to "remember_token=5|abc; Path=/; Max-Age=2592000"))
        backend.client.get("/api/x") { it }
        assertTrue(backend.vault.hasRecord)
        backend.enqueue(MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/"))
        backend.auth.signOut()
        backend.take()
        val logout = backend.take()
        assertEquals("/auth/logout", logout.path)
        assertFalse(backend.vault.hasRecord)
        assertFalse(backend.auth.hasAuthCookies)
        // Signed out already: no logout call.
        backend.auth.signOut()
        assertEquals(2, backend.server.requestCount)
    }
}
