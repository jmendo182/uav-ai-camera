package com.jmendo182.aicamerarecovery

import android.security.keystore.KeyProperties
import android.security.keystore.KeyProtection
import java.security.KeyStore
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.SecretKeySpec

internal class RecoveryKeyStore(
    private val keyAlias: String = PRODUCTION_KEY_ALIAS,
) {
    private val keyStore: KeyStore =
        KeyStore.getInstance(ANDROID_KEY_STORE).apply {
            load(null)
        }

    @Synchronized
    fun hasKey(): Boolean {
        return keyStore.containsAlias(keyAlias)
    }

    @Synchronized
    fun enrollHexKey(keyText: String) {
        val normalized =
            keyText.filterNot { character ->
                character.isWhitespace()
            }

        require(normalized.length == KEY_HEX_LENGTH) {
            "Recovery key must contain exactly 64 hexadecimal characters."
        }

        require(normalized.all { character ->
            character.isDigit() ||
                    character.lowercaseChar() in 'a'..'f'
        }) {
            "Recovery key contains non-hexadecimal characters."
        }

        val rawKey = ByteArray(KEY_BYTE_LENGTH)

        try {
            for (index in rawKey.indices) {
                val offset = index * 2

                rawKey[index] =
                    normalized.substring(
                        offset,
                        offset + 2,
                    ).toInt(16).toByte()
            }

            val importedKey =
                SecretKeySpec(
                    rawKey,
                    HMAC_ALGORITHM,
                )

            val protection =
                KeyProtection.Builder(
                    KeyProperties.PURPOSE_SIGN or
                            KeyProperties.PURPOSE_VERIFY
                )
                    .setDigests(
                        KeyProperties.DIGEST_SHA256
                    )
                    .build()

            keyStore.setEntry(
                keyAlias,
                KeyStore.SecretKeyEntry(importedKey),
                protection,
            )
        } finally {
            rawKey.fill(0)
        }
    }

    @Synchronized
    fun deleteKey() {
        if (keyStore.containsAlias(keyAlias)) {
            keyStore.deleteEntry(keyAlias)
        }
    }

    @Synchronized
    fun calculateHmac(message: ByteArray): ByteArray {
        val key =
            keyStore.getKey(
                keyAlias,
                null,
            ) as? SecretKey
                ?: throw IllegalStateException(
                    "Recovery key is not enrolled."
                )

        val mac =
            Mac.getInstance(HMAC_ALGORITHM)

        mac.init(key)

        return mac.doFinal(message)
    }

    companion object {
        private const val ANDROID_KEY_STORE =
            "AndroidKeyStore"

        private const val PRODUCTION_KEY_ALIAS =
            "ai_camera_ble_recovery_hmac_v1"

        private const val HMAC_ALGORITHM =
            "HmacSHA256"

        private const val KEY_BYTE_LENGTH = 32
        private const val KEY_HEX_LENGTH =
            KEY_BYTE_LENGTH * 2
    }
}