package dev.kaos.kaosgfx.patcher

import com.android.apksig.ApkSigner
import java.io.File
import java.io.FileInputStream
import java.security.KeyStore
import java.security.PrivateKey
import java.security.cert.X509Certificate

/**
 * KafiaNet desktop signer adapter.
 *
 * Unlike upstream Ka0SGFX's demo key, this adapter loads a persistent,
 * machine-local PKCS#12 key. Passwords are supplied through the process
 * environment and are never committed into the repository or packaged binary.
 */
object ApkSignerUtil {
    data class SignerCredentials(
        val privateKey: PrivateKey,
        val certificates: List<X509Certificate>
    )

    fun loadDefaultCredentials(): SignerCredentials {
        val path = System.getenv("KAFIANET_REDDEAD_KEYSTORE")
            ?.takeIf { it.isNotBlank() }
            ?: throw IllegalStateException("KAFIANET_REDDEAD_KEYSTORE is not configured")
        val password = System.getenv("KAFIANET_REDDEAD_KEYSTORE_PASSWORD")
            ?.takeIf { it.isNotBlank() }
            ?: throw IllegalStateException("KAFIANET_REDDEAD_KEYSTORE_PASSWORD is not configured")
        val alias = System.getenv("KAFIANET_REDDEAD_KEYSTORE_ALIAS")
            ?.takeIf { it.isNotBlank() }
            ?: "kafianet-red-dead"

        val file = File(path).canonicalFile
        if (!file.isFile || file.length() <= 0) {
            throw IllegalStateException("Red Dead signing keystore is missing: $file")
        }

        val keyStore = KeyStore.getInstance("PKCS12")
        FileInputStream(file).use { input ->
            keyStore.load(input, password.toCharArray())
        }
        val key = keyStore.getKey(alias, password.toCharArray()) as? PrivateKey
            ?: throw IllegalStateException("Private signing key alias '$alias' was not found")
        val chain = keyStore.getCertificateChain(alias)
            ?: throw IllegalStateException("Signing certificate chain '$alias' was not found")
        val certificates = chain.map {
            it as? X509Certificate
                ?: throw IllegalStateException("The signing chain contains a non-X509 certificate")
        }
        return SignerCredentials(key, certificates)
    }

    fun signApk(
        inputApk: File,
        outputApk: File,
        credentials: SignerCredentials = loadDefaultCredentials(),
        minSdkVersion: Int = 28
    ) {
        val signer = ApkSigner.SignerConfig.Builder(
            "kafianet-red-dead",
            credentials.privateKey,
            credentials.certificates
        ).setMinSdkVersion(minSdkVersion).build()

        outputApk.parentFile?.mkdirs()
        ApkSigner.Builder(listOf(signer))
            .setInputApk(inputApk)
            .setOutputApk(outputApk)
            .setMinSdkVersion(minSdkVersion)
            .setV1SigningEnabled(true)
            .setV2SigningEnabled(true)
            .setV3SigningEnabled(true)
            .setV4SigningEnabled(false)
            .setLibraryPageAlignmentBytes(16384)
            .build()
            .sign()
    }
}
