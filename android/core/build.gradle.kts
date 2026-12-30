import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import java.time.Duration

// Plain Kotlin on the JVM: models, parsing, networking rules, the app's state
// machines. No Android imports, so its tests run without an emulator.
plugins {
    alias(libs.plugins.kotlin.jvm)
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    api(libs.kotlinx.coroutines.core)
    api(libs.kotlinx.serialization.json)
    api(libs.okhttp)
    implementation(libs.commonmark)
    implementation(libs.commonmark.gfm.tables)
    implementation(libs.commonmark.gfm.strikethrough)
    implementation(libs.commonmark.task.list.items)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.okhttp.mockwebserver)
}

// The iPhone app's captured JSON payloads are the shared fixtures of both apps
// (docs/ANDROID-APP.md §7): read in place, not copied.
val sharedFixtures = rootProject.layout.projectDirectory.dir("../ios/LooreTests/Fixtures")
// What the web's rules of a live call did (docs/LIVE-CALL.md, "Android"),
// replayed against the port of them here: a change there without one here fails.
// For now the cases of the web's rules that both apps have (../ios/CallCases): what the web
// does on a slow connection is not in the apps yet. With it, this goes back to
// "../frontend/src/call/conformance".
val callCases = rootProject.layout.projectDirectory.dir("../ios/CallCases")
tasks.withType<Test>().configureEach {
    systemProperty("loore.fixtures", sharedFixtures.asFile.absolutePath)
    inputs.dir(sharedFixtures).withPropertyName("sharedFixtures").withPathSensitivity(PathSensitivity.RELATIVE)
    systemProperty("loore.callCases", callCases.asFile.absolutePath)
    inputs.dir(callCases).withPropertyName("callCases").withPathSensitivity(PathSensitivity.RELATIVE)
    // A test that waits forever fails the run in minutes, and the log names it.
    timeout.set(Duration.ofMinutes(8))
    testLogging {
        events("started", "failed", "skipped")
        exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
    }
}
