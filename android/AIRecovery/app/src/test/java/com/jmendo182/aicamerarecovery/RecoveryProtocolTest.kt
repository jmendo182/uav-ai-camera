package com.jmendo182.aicamerarecovery

import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RecoveryProtocolTest {
    @Test
    fun getStatusRequestMatchesKnownVector() {
        val key =
            ByteArray(32) { index ->
                index.toByte()
            }

        val challenge =
            byteArrayOf(
                0x00,
                0x01,
                0x02,
                0x03,
                0x04,
                0x05,
                0x06,
                0x07,
            )

        val request =
            RecoveryProtocol.buildGetStatusRequest(
                messageId = 0x2a,
                challenge = challenge,
            ) { authenticationMessage ->
                val mac =
                    Mac.getInstance("HmacSHA256")

                mac.init(
                    SecretKeySpec(
                        key,
                        "HmacSHA256",
                    )
                )

                mac.doFinal(authenticationMessage)
            }

        assertEquals(
            "012a010000010203040506076debc627f50c8915",
            request.toHex(),
        )

        assertEquals(
            RecoveryProtocol.REQUEST_LENGTH,
            request.size,
        )
    }

    @Test
    fun responseChunksAreReassembledInIndexOrder() {
        val messageId = 0x2a

        val expectedPayload =
            """{"ok":true,"boot_mode":"field"}"""
                .toByteArray(Charsets.UTF_8)

        val firstPayload =
            expectedPayload.copyOfRange(
                0,
                RecoveryProtocol.RESPONSE_PAYLOAD_LENGTH,
            )

        val secondPayload =
            expectedPayload.copyOfRange(
                RecoveryProtocol.RESPONSE_PAYLOAD_LENGTH,
                expectedPayload.size,
            )

        val firstFrame =
            byteArrayOf(
                RecoveryProtocol.VERSION.toByte(),
                messageId.toByte(),
                0,
                2,
            ) + firstPayload

        val secondFrame =
            byteArrayOf(
                RecoveryProtocol.VERSION.toByte(),
                messageId.toByte(),
                1,
                2,
            ) + secondPayload

        val assembler =
            RecoveryResponseAssembler(messageId)

        assertNull(
            assembler.accept(secondFrame)
        )

        val completed =
            assembler.accept(firstFrame)

        assertArrayEquals(
            expectedPayload,
            completed,
        )
    }

    private fun ByteArray.toHex(): String {
        return joinToString(
            separator = "",
        ) { byte ->
            (byte.toInt() and 0xff)
                .toString(16)
                .padStart(2, '0')
        }
    }
}
