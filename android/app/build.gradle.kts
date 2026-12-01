import java.util.Properties

plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// Upload key for Google Play: android/keystore.properties (never in git), see android/LEIA-ME.md.
val keystore = Properties().apply {
    val file = rootProject.file("keystore.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}
val pythonCommand = providers.gradleProperty("BUILD_PYTHON").getOrElse("python")

android {
    namespace = "app.financas"
    compileSdk = 36

    defaultConfig {
        applicationId = providers.gradleProperty("APP_ID").get()
        minSdk = 26
        targetSdk = 36
        versionCode = providers.gradleProperty("APP_VERSION_CODE").get().toInt()
        versionName = providers.gradleProperty("APP_VERSION_NAME").get()
        ndk {
            // 64-bit phones and the x86_64 emulator (Python 3.12 in Chaquopy has no 32-bit build);
            // Google Play delivers only the one each phone needs.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    signingConfigs {
        if (keystore.isNotEmpty()) {
            create("upload") {
                storeFile = rootProject.file(keystore.getProperty("storeFile"))
                storePassword = keystore.getProperty("storePassword")
                keyAlias = keystore.getProperty("keyAlias")
                keyPassword = keystore.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("upload")
        }
        debug {
            applicationIdSuffix = ".debug"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        resources.excludes += listOf("META-INF/*.kotlin_module", "DebugProbesKt.bin")
    }
}

chaquopy {
    defaultConfig {
        version = "3.12"
        buildPython(pythonCommand)
        pip {
            install("Django>=5.2,<6")
            // Android has no time zone files that Python can read: zoneinfo uses this package.
            install("tzdata")
        }
        // Django finds templates, static files and migrations by walking folders on disk.
        extractPackages("django", "app", "expensemanager")
    }
}

dependencies {
    implementation("androidx.activity:activity:1.10.1")
    implementation("androidx.core:core:1.17.0")
    implementation("androidx.core:core-splashscreen:1.0.1")
}

// The system's Python code (app/ and expensemanager/ of this repository) is copied into
// src/main/python by scripts/montar_android.py before every build, so the app always ships
// the same code as the site.
val montarPython by tasks.registering(Exec::class) {
    description = "Copia o código Python do sistema para o app (scripts/montar_android.py)."
    val repo = rootProject.projectDir.parentFile
    workingDir = repo
    commandLine(pythonCommand, "scripts/montar_android.py")
    environment("ANDROID_PROJECT", rootProject.projectDir.absolutePath)
    inputs.dir(File(repo, "app"))
    inputs.dir(File(repo, "expensemanager"))
    outputs.dir(layout.projectDirectory.dir("src/main/python"))
}
tasks.configureEach {
    if (name != "montarPython" && (name == "preBuild" || name.contains("Python"))) dependsOn(montarPython)
}
