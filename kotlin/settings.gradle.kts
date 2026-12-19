pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

rootProject.name = "imagesense-ocr-kt"

include(":core", ":cli")

// Include Android :app module when Android SDK is configured (Android Studio or ANDROID_HOME)
val hasAndroidSdk = System.getenv("ANDROID_HOME") != null ||
    System.getenv("ANDROID_SDK_ROOT") != null ||
    file("local.properties").exists()

if (hasAndroidSdk) {
    include(":app")
}
