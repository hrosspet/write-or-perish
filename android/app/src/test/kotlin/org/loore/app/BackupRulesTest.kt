package org.loore.app

import android.content.res.XmlResourceParser
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.xmlpull.v1.XmlPullParser

/** What a backup or a move to a new phone leaves out (data_extraction_rules.xml). */
@RunWith(AndroidJUnit4::class)
class BackupRulesTest {
    /** (section, domain, path) of every exclude. */
    private fun excludes(): Set<Triple<String, String, String>> {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val parser: XmlResourceParser = context.resources.getXml(R.xml.data_extraction_rules)
        val found = mutableSetOf<Triple<String, String, String>>()
        var section = ""
        while (parser.next() != XmlPullParser.END_DOCUMENT) {
            if (parser.eventType != XmlPullParser.START_TAG) continue
            when (parser.name) {
                "cloud-backup", "device-transfer" -> section = parser.name
                "exclude" -> found += Triple(
                    section,
                    parser.getAttributeValue(null, "domain") ?: "",
                    parser.getAttributeValue(null, "path") ?: "",
                )
            }
        }
        return found
    }

    @Test
    fun theWebViewsStoreAndTheDeviceKeyStayOnThePhone() {
        val rules = excludes()
        for (section in listOf("cloud-backup", "device-transfer")) {
            assertTrue("$section: app_webview/", Triple(section, "root", "app_webview/") in rules)
            assertTrue("$section: loore_device.xml", Triple(section, "sharedpref", "loore_device.xml") in rules)
        }
    }
}
