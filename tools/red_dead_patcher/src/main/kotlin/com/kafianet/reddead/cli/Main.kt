package com.kafianet.reddead.cli

import com.android.apksig.ApkVerifier
import com.reandroid.apk.ApkModule
import dev.kaos.kaosgfx.patcher.ApkPatcherEngine
import dev.kaos.kaosgfx.patcher.ApkSignerUtil
import java.io.File
import java.security.MessageDigest

private data class Request(
    val base: File,
    val splits: List<File>,
    val output: File,
    val expectedPackage: String
)

private fun parseArgs(args: Array<String>): Request {
    if (args.isEmpty() || args[0] != "patch") {
        throw IllegalArgumentException(
            "Usage: patch --base <base.apk> --split <split.apk>... --out <directory> --package <applicationId>"
        )
    }
    var base: File? = null
    var output: File? = null
    var expectedPackage: String? = null
    val splits = mutableListOf<File>()
    var index = 1
    while (index < args.size) {
        when (val flag = args[index]) {
            "--base" -> {
                index++
                base = File(args.getOrNull(index) ?: error("Missing value for --base"))
            }
            "--split" -> {
                index++
                splits.add(File(args.getOrNull(index) ?: error("Missing value for --split")))
            }
            "--out" -> {
                index++
                output = File(args.getOrNull(index) ?: error("Missing value for --out"))
            }
            "--package" -> {
                index++
                expectedPackage = args.getOrNull(index) ?: error("Missing value for --package")
            }
            else -> throw IllegalArgumentException("Unknown argument: $flag")
        }
        index++
    }
    val resolvedBase = base?.canonicalFile ?: error("--base is required")
    val resolvedOutput = output?.canonicalFile ?: error("--out is required")
    val packageName = expectedPackage?.takeIf { it.isNotBlank() }
        ?: error("--package is required")
    return Request(
        base = resolvedBase,
        splits = splits.map { it.canonicalFile },
        output = resolvedOutput,
        expectedPackage = packageName
    )
}

private fun packageNameOf(apk: File): String {
    val module = ApkModule.loadApkFile(apk)
    return try {
        module.packageName ?: error("Android package name is missing in ${apk.name}")
    } finally {
        module.close()
    }
}

private fun verifyApk(apk: File, expectedPackage: String) {
    if (!apk.isFile || apk.length() <= 0L) error("APK is missing or empty: $apk")
    val packageName = packageNameOf(apk)
    if (packageName != expectedPackage) {
        error("Package ID mismatch in ${apk.name}: expected $expectedPackage, found $packageName")
    }
    val verification = ApkVerifier.Builder(apk).build().verify()
    if (!verification.isVerified) {
        error(
            "APK signature verification failed for ${apk.name}: " +
                verification.errors.joinToString { it.toString() }
        )
    }
}

private fun certificateSha256(apk: File): String {
    val verification = ApkVerifier.Builder(apk).build().verify()
    val certificates = verification.signerCertificates
    if (certificates.isEmpty()) error("No APK signer certificate found in ${apk.name}")
    return MessageDigest.getInstance("SHA-256")
        .digest(certificates.first().encoded)
        .joinToString("") { "%02X".format(it) }
}

fun main(args: Array<String>) {
    try {
        val request = parseArgs(args)
        if (!request.base.isFile) error("Base APK is missing: ${request.base}")
        if (request.splits.size > 31) error("Too many split APKs (maximum 31)")
        val allInputs = listOf(request.base) + request.splits
        allInputs.forEach { verifyApk(it, request.expectedPackage) }

        val credentials = ApkSignerUtil.loadDefaultCredentials()
        val patcher = ApkPatcherEngine(credentials)
        request.output.mkdirs()
        val patchedBase = File(request.output, "base.apk")
        if (patchedBase.exists()) patchedBase.delete()
        val summary = patcher.patchBaseApk(request.base, patchedBase)
        verifyApk(patchedBase, request.expectedPackage)

        val outputSplits = mutableListOf<File>()
        request.splits.forEachIndexed { index, split ->
            val output = File(
                request.output,
                "split_%03d_%s".format(index + 1, split.name.replace(Regex("[^A-Za-z0-9._-]"), "_"))
            )
            if (output.exists()) output.delete()
            patcher.reSignSplitApk(split, output)
            verifyApk(output, request.expectedPackage)
            outputSplits.add(output)
        }

        val outputCerts = (listOf(patchedBase) + outputSplits).map { certificateSha256(it) }.distinct()
        if (outputCerts.size != 1) {
            error("Patched base/splits do not share one signing certificate: $outputCerts")
        }

        val manifest = File(request.output, "red_dead_patch_manifest.json")
        manifest.writeText(
            buildString {
                append("{\\n")
                append("  \\"package\\": \\"").append(request.expectedPackage).append("\\",\\n")
                append("  \\"base\\": \\"").append(patchedBase.name).append("\\",\\n")
                append("  \\"splits\\": [")
                append(outputSplits.joinToString(", ") { "\\"$it.name\\"" })
                append("],\\n")
                append("  \\"signerSha256\\": \\"").append(outputCerts.single()).append("\\",\\n")
                append("  \\"injectedDex\\": \\"").append(summary.injectedDexName).append("\\",\\n")
                append("  \\"injectedLibraries\\": [")
                append(summary.injectedLibs.joinToString(", ") { "\\"$it\\"" })
                append("]\\n")
                append("}\\n")
            },
            Charsets.UTF_8
        )
        println("RED_DEAD_PATCH_OK")
        println("PACKAGE=${request.expectedPackage}")
        println("BASE=${patchedBase.absolutePath}")
        outputSplits.forEach { println("SPLIT=${it.absolutePath}") }
        println("SIGNER_SHA256=${outputCerts.single()}")
        println("MANIFEST=${manifest.absolutePath}")
    } catch (failure: Throwable) {
        System.err.println("RED_DEAD_PATCH_FAILED: ${failure.message ?: failure.javaClass.name}")
        failure.printStackTrace(System.err)
        kotlin.system.exitProcess(2)
    }
}
