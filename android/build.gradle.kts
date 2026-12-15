// The Kotlin plugins declared here also choose the Kotlin version of the app
// module's built-in Kotlin (AGP 9 aligns to the highest one on the classpath).
plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.kotlin.jvm) apply false
    alias(libs.plugins.kotlin.compose) apply false
}
