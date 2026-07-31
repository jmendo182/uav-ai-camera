package com.jmendo182.aicamerarecovery

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test

class RecoveryCommandProtocolTest {
    @Test
    fun restartRequestUsesAuthenticatedOpcodeTwo() {
        val challenge =
            byteArrayOf(
                1, 2, 3, 4,
                5, 6, 7, 8,
            )

        var authenticatedMessage:
            ByteArray? = null

        val request =
            RecoveryProtocol
                .buildRestartSurveillanceRequest(
                    messageId = 42,
                    challenge = challenge,
                    calculateHmac = { message ->
                        authenticatedMessage =
                            message.copyOf()

                        ByteArray(32) {
                            0x5a.toByte()
                        }
                    },
                )

        assertEquals(
            RecoveryProtocol.REQUEST_LENGTH,
            request.size,
        )

        assertEquals(
            RecoveryProtocol.VERSION,
            request[0].toInt() and 0xff,
        )

        assertEquals(
            42,
            request[1].toInt() and 0xff,
        )

        assertEquals(
            RecoveryProtocol
                .RESTART_SURVEILLANCE_OPCODE,
            request[2].toInt() and 0xff,
        )

        assertEquals(
            0,
            request[3].toInt() and 0xff,
        )

        assertArrayEquals(
            challenge,
            request.copyOfRange(
                4,
                12,
            ),
        )

        assertArrayEquals(
            ByteArray(8) {
                0x5a.toByte()
            },
            request.copyOfRange(
                12,
                20,
            ),
        )

        val authenticationInput =
            authenticatedMessage

        assertNotNull(
            authenticationInput
        )

        val headerStart =
            authenticationInput!!.size -
                4 -
                challenge.size

        assertEquals(
            RecoveryProtocol
                .RESTART_SURVEILLANCE_OPCODE,
            authenticationInput[
                headerStart + 2
            ].toInt() and 0xff,
        )

        assertArrayEquals(
            challenge,
            authenticationInput
                .copyOfRange(
                    headerStart + 4,
                    authenticationInput.size,
                ),
        )
    }

    @Test
    fun statusRequestStillUsesOpcodeOne() {
        val request =
            RecoveryProtocol
                .buildGetStatusRequest(
                    messageId = 9,
                    challenge =
                        ByteArray(
                            RecoveryProtocol
                                .CHALLENGE_LENGTH
                        ),
                    calculateHmac = {
                        ByteArray(32)
                    },
                )

        assertEquals(
            RecoveryProtocol
                .GET_STATUS_OPCODE,
            request[2].toInt() and 0xff,
        )
    }
}