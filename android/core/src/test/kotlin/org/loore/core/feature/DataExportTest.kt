package org.loore.core.feature

import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.StubbedAppTest
import org.loore.core.net.ApiError
import java.io.File
import java.time.Instant

/** The data export: streamed into the share folder under the web's name; an earlier export goes; a failure leaves nothing. */
class DataExportTest : StubbedAppTest() {
    @get:Rule
    val tmp = TemporaryFolder()

    private val now = Instant.parse("2026-12-10T12:00:00Z")

    @Test
    fun theExportIsStreamedToTodaysFileAndReplacesAnEarlierOne() = test {
        val dir = File(tmp.root, ShareFiles.DIR)
        dir.mkdirs()
        File(dir, "loore-export-2026-12-01.txt").writeText("old")
        val text = "# Thread\n" + "line\n".repeat(20_000)
        backend.stub { MockResponse().setResponseCode(200).setHeader("Content-Type", "text/plain").setBody(text) }
        val file = DataExport.download(app.api, dir, now)
        assertTrue(file.name.startsWith("loore-export-2026-12-"))
        assertEquals(text, file.readText())
        assertEquals(listOf(file.name), dir.list()!!.toList())
        assertEquals("GET /api/export/threads", calls.single())
    }

    @Test
    fun aFailedExportLeavesNoFile() = test {
        val dir = File(tmp.root, ShareFiles.DIR)
        backend.stub { json(500, """{"error":"Export failed"}""") }
        try {
            DataExport.download(app.api, dir, now)
            fail("expected an error")
        } catch (e: ApiError) {
            assertEquals(500, e.status)
        }
        assertTrue(dir.list()!!.isEmpty())
        File(dir, "x.txt").writeText("shared")
        ShareFiles.clear(dir)
        assertFalse(File(dir, "x.txt").exists())
    }
}
