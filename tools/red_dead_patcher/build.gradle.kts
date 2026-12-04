plugins {
    kotlin("jvm") version "2.2.21"
    application
}

group = "com.kafianet.reddead"
version = "1.0.0"

repositories {
    google()
    mavenCentral()
}

dependencies {
    implementation("io.github.reandroid:ARSCLib:1.3.5")
    implementation("com.android.tools.build:apksig:9.0.1")
}

kotlin {
    jvmToolchain(21)
}

sourceSets {
    main {
        kotlin.srcDir("../../third_party/Ka0SGFX/patcher/src/main/kotlin")
        kotlin.exclude("dev/kaos/kaosgfx/patcher/ApkSignerUtil.kt")
        resources.srcDir("../../third_party/Ka0SGFX/patcher/src/main/resources")
        resources.exclude("kaosgfx_signing.p12")
    }
}

application {
    mainClass.set("com.kafianet.reddead.cli.MainKt")
}

tasks.jar {
    archiveFileName.set("kafianet-reddead-patcher.jar")
    duplicatesStrategy = DuplicatesStrategy.EXCLUDE
    manifest {
        attributes["Main-Class"] = "com.kafianet.reddead.cli.MainKt"
    }
    from(configurations.runtimeClasspath.get().map { dependency ->
        if (dependency.isDirectory) dependency else zipTree(dependency)
    })
}

tasks.register("verifyPatcherResources") {
    doLast {
        val resources = file("../../third_party/Ka0SGFX/patcher/src/main/resources")
        val required = listOf(
            File(resources, "bootstrap.dex"),
            File(resources, "arm64-v8a/libkaosgfx_bridge.so.bin"),
            File(resources, "arm64-v8a/libbytehook.so.bin"),
            File(resources, "arm64-v8a/libshadowhook.so.bin"),
            File(resources, "arm64-v8a/libhook_impl.so.bin"),
            File(resources, "arm64-v8a/libfile_redirect_hook.so.bin"),
            File(resources, "arm64-v8a/libmain_hook.so.bin"),
            File(resources, "arm64-v8a/libgsl_alloc_hook.so.bin")
        )
        val missing = required.filterNot { it.isFile && it.length() > 0 }
        if (missing.isNotEmpty()) {
            throw GradleException("Ka0SGFX patcher build resources are missing: ${missing.joinToString()}")
        }
        logger.lifecycle("KAOSGFX_PATCHER_RESOURCES: PASS")
    }
}

tasks.jar {
    dependsOn("verifyPatcherResources")
}
