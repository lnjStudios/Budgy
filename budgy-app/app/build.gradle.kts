plugins {
    id("com.android.application")
}

// Both live in ~/.gradle/gradle.properties, never here. Without them only debug builds are signed.
val signingFile = providers.gradleProperty("BUDGY_KEYSTORE").orNull
val signingPassword = providers.gradleProperty("BUDGY_KEY_PASSWORD").orNull

android {
    namespace = "com.lnjstudios.budgy"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.lnjstudios.budgy"   // registered with Google: never change it
        minSdk = 26
        targetSdk = 36
        versionCode = providers.gradleProperty("code").getOrElse("14").toInt()   // -Pcode only to test updating
        versionName = "0.13"
        // Tests send to a stand-in: -PtelegramApi=http://10.0.2.2:18999
        buildConfigField("String", "TELEGRAM", "\"${providers.gradleProperty("telegramApi").getOrElse("https://api.telegram.org")}\"")
    }

    buildFeatures { buildConfig = true }

    signingConfigs {
        if (signingFile != null && signingPassword != null) {
            create("release") {
                storeFile = file(signingFile)
                storePassword = signingPassword
                keyAlias = "budgy"
                keyPassword = signingPassword
            }
        }
    }

    buildTypes {
        debug {
            buildConfigField("String", "UPDATES", "\"${providers.gradleProperty("updatesAt").getOrElse("")}\"")   // tests: -PupdatesAt=http://10.0.2.2:18998
            applicationIdSuffix = ".debug"   // sits beside the real app, signed with the debug key
        }
        release {
            buildConfigField("String", "UPDATES", "\"https://raw.githubusercontent.com/lnjStudios/Budgy/app-release\"")   // ./run.sh release puts them there
            signingConfig = signingConfigs.findByName("release")
        }
    }
}

dependencies {
    implementation("com.google.zxing:core:3.6.0")   // reads Budgy's QR; plain Java, nothing leaves the phone
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")   // Android's own is only a stub in unit tests
}
