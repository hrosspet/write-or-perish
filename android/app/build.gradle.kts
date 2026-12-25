import java.time.Duration

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "org.loore.app"
    // Android 17 with its second minor release (37.2): the Compose BOM's
    // libraries ask for at least 37.1.
    compileSdk {
        version = release(37) {
            minorApiLevel = 2
        }
    }

    defaultConfig {
        applicationId = "org.loore.app"
        minSdk = 31
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        getByName("release") {
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
        }
    }

    lint {
        abortOnError = true
        warningsAsErrors = false
        checkDependencies = false
    }
}

/**
 * Copies files shared with the iPhone app into a generated source directory,
 * so both apps ship the same files from one place: the fonts (as `res/font`,
 * renamed to resource names) and their SIL OFL licences (as assets).
 */
abstract class SharedFilesTask : DefaultTask() {
    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val sourceDir: DirectoryProperty

    @get:Input
    abstract val extension: Property<String>

    /** Subdirectory of the output ("font" for resources, "licenses" for assets). */
    @get:Input
    abstract val subdirectory: Property<String>

    @get:Input
    abstract val resourceNames: Property<Boolean>

    @get:OutputDirectory
    abstract val outputDir: DirectoryProperty

    @TaskAction
    fun copy() {
        val target = outputDir.get().asFile.resolve(subdirectory.get())
        target.deleteRecursively()
        target.mkdirs()
        val files = sourceDir.get().asFile.listFiles { f -> f.extension == extension.get() }.orEmpty()
        check(files.isNotEmpty()) { "No .${extension.get()} files in ${sourceDir.get().asFile}" }
        for (file in files) {
            val name = if (resourceNames.get()) resourceName(file.name) else file.name
            file.copyTo(target.resolve(name), overwrite = true)
        }
    }

    /** "CormorantGaramond-Italic-VF.ttf" -> "cormorant_garamond_italic_vf.ttf". */
    private fun resourceName(fileName: String): String {
        val base = fileName.substringBeforeLast('.')
        val ext = fileName.substringAfterLast('.')
        val snake = base.replace(Regex("([a-z0-9])([A-Z])"), "$1_$2")
            .replace('-', '_')
            .lowercase()
            .replace(Regex("_+"), "_")
        return "$snake.$ext"
    }
}

val sharedFonts = rootProject.layout.projectDirectory.dir("../ios/Loore/Resources/Fonts")

val copySharedFonts = tasks.register<SharedFilesTask>("copySharedFonts") {
    sourceDir.set(sharedFonts)
    extension.set("ttf")
    subdirectory.set("font")
    resourceNames.set(true)
    outputDir.set(layout.buildDirectory.dir("generated/shared/res"))
}

val copyFontLicences = tasks.register<SharedFilesTask>("copyFontLicences") {
    sourceDir.set(sharedFonts)
    extension.set("txt")
    subdirectory.set("licenses")
    resourceNames.set(false)
    outputDir.set(layout.buildDirectory.dir("generated/shared/assets"))
}

androidComponents {
    onVariants { variant ->
        variant.sources.res?.addGeneratedSourceDirectory(copySharedFonts, SharedFilesTask::outputDir)
        variant.sources.assets?.addGeneratedSourceDirectory(copyFontLicences, SharedFilesTask::outputDir)
    }
}

// The iPhone app's captured JSON payloads, shared with :core's tests.
val sharedFixtures = rootProject.layout.projectDirectory.dir("../ios/LooreTests/Fixtures")
tasks.withType<Test>().configureEach {
    systemProperty("loore.fixtures", sharedFixtures.asFile.absolutePath)
    timeout.set(Duration.ofMinutes(10))
    testLogging {
        events("started", "failed", "skipped")
        exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
    }
}

dependencies {
    implementation(project(":core"))
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.process)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.androidx.browser)
    implementation(libs.androidx.work.runtime)
    implementation(libs.androidx.media3.exoplayer)
    implementation(libs.androidx.media3.datasource.okhttp)
    implementation(libs.androidx.media3.session)
    // Images in markdown (§3.24, §6), on the app's OkHttp client so /media requests carry the sign-in.
    implementation(libs.coil.compose)
    implementation(libs.coil.network.okhttp)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.foundation)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.ui.tooling.preview)
    debugImplementation(libs.androidx.compose.ui.tooling)
    debugImplementation(libs.androidx.compose.ui.test.manifest)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.androidx.test.ext.junit)
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
}
