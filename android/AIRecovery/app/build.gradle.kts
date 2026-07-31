plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

val releaseKeystoreFile =
    providers.environmentVariable(
        "AICR_KEYSTORE_FILE"
    )

val releaseKeystorePassword =
    providers.environmentVariable(
        "AICR_KEYSTORE_PASSWORD"
    )

val releaseKeyAlias =
    providers.environmentVariable(
        "AICR_KEY_ALIAS"
    )

val releaseKeyPassword =
    providers.environmentVariable(
        "AICR_KEY_PASSWORD"
    )

val releaseSigningAvailable =
    listOf(
        releaseKeystoreFile,
        releaseKeystorePassword,
        releaseKeyAlias,
        releaseKeyPassword,
    ).all { value ->
        value.isPresent
    }

android {
    namespace =
        "com.jmendo182.aicamerarecovery"

    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId =
            "com.jmendo182.aicamerarecovery"

        minSdk = 31
        targetSdk = 37

        versionCode = 1
        versionName = "1.0"

        testInstrumentationRunner =
            "androidx.test.runner.AndroidJUnitRunner"
    }

    signingConfigs {
        if (releaseSigningAvailable) {
            create("release") {
                storeFile =
                    file(
                        releaseKeystoreFile.get()
                    )

                storePassword =
                    releaseKeystorePassword.get()

                keyAlias =
                    releaseKeyAlias.get()

                keyPassword =
                    releaseKeyPassword.get()
            }
        }
    }

    buildTypes {
        release {
            signingConfig =
                signingConfigs.findByName(
                    "release"
                )

            optimization {
                enable = false
            }
        }
    }

    compileOptions {
        sourceCompatibility =
            JavaVersion.VERSION_11

        targetCompatibility =
            JavaVersion.VERSION_11
    }

    buildFeatures {
        compose = true
    }
}

dependencies {
    implementation(
        platform(
            libs.androidx.compose.bom
        )
    )

    implementation(
        libs.androidx.activity.compose
    )

    implementation(
        libs.androidx.compose.material3
    )

    implementation(
        libs.androidx.compose.ui
    )

    implementation(
        libs.androidx.compose.ui.graphics
    )

    implementation(
        libs.androidx.compose.ui.tooling.preview
    )

    implementation(
        libs.androidx.core.ktx
    )

    implementation(
        libs.androidx.lifecycle.runtime.ktx
    )

    testImplementation(
        libs.junit
    )

    androidTestImplementation(
        platform(
            libs.androidx.compose.bom
        )
    )

    androidTestImplementation(
        libs.androidx.compose.ui.test.junit4
    )

    androidTestImplementation(
        libs.androidx.espresso.core
    )

    androidTestImplementation(
        libs.androidx.junit
    )

    debugImplementation(
        libs.androidx.compose.ui.test.manifest
    )

    debugImplementation(
        libs.androidx.compose.ui.tooling
    )
}
