package com.jmendo182.aicamerarecovery

internal object RecoveryProtocol {
    const val VERSION = 1
    const val GET_STATUS_OPCODE = 1
    const val RESTART_SURVEILLANCE_OPCODE = 2

    const val CHALLENGE_LENGTH = 8
    const val AUTH_TAG_LENGTH = 8
    const val REQUEST_LENGTH = 20

    const val RESPONSE_HEADER_LENGTH = 4
    const val RESPONSE_PAYLOAD_LENGTH = 16
    const val MAX_RESPONSE_FRAME_LENGTH = 20

    private val authenticationDomain =
        "AI-CAMERA-BLE-AUTH-V1\u0000"
            .toByteArray(Charsets.US_ASCII)

    fun buildGetStatusRequest(
        messageId: Int,
        challenge: ByteArray,
        calculateHmac: (ByteArray) -> ByteArray,
    ): ByteArray {
        return buildAuthenticatedRequest(
            messageId = messageId,
            opcode = GET_STATUS_OPCODE,
            challenge = challenge,
            calculateHmac = calculateHmac,
        )
    }

    fun buildRestartSurveillanceRequest(
        messageId: Int,
        challenge: ByteArray,
        calculateHmac: (ByteArray) -> ByteArray,
    ): ByteArray {
        return buildAuthenticatedRequest(
            messageId = messageId,
            opcode =
                RESTART_SURVEILLANCE_OPCODE,
            challenge = challenge,
            calculateHmac = calculateHmac,
        )
    }

    private fun buildAuthenticatedRequest(
        messageId: Int,
        opcode: Int,
        challenge: ByteArray,
        calculateHmac: (ByteArray) -> ByteArray,
    ): ByteArray {
        require(messageId in 0..255) {
            "Message ID must fit in one byte."
        }

        require(opcode in 0..255) {
            "Opcode must fit in one byte."
        }

        require(challenge.size == CHALLENGE_LENGTH) {
            "Challenge must contain exactly $CHALLENGE_LENGTH bytes."
        }

        val header =
            byteArrayOf(
                VERSION.toByte(),
                messageId.toByte(),
                opcode.toByte(),
                0,
            )

        val authenticationMessage =
            ByteArray(
                authenticationDomain.size +
                    header.size +
                    challenge.size
            )

        authenticationDomain.copyInto(
            authenticationMessage,
            destinationOffset = 0,
        )

        header.copyInto(
            authenticationMessage,
            destinationOffset =
                authenticationDomain.size,
        )

        challenge.copyInto(
            authenticationMessage,
            destinationOffset =
                authenticationDomain.size +
                    header.size,
        )

        val fullHmac =
            calculateHmac(authenticationMessage)

        try {
            require(fullHmac.size >= AUTH_TAG_LENGTH) {
                "HMAC result is too short."
            }

            val request =
                ByteArray(REQUEST_LENGTH)

            header.copyInto(
                request,
                destinationOffset = 0,
            )

            challenge.copyInto(
                request,
                destinationOffset = header.size,
            )

            fullHmac.copyInto(
                request,
                destinationOffset =
                    header.size + challenge.size,
                startIndex = 0,
                endIndex = AUTH_TAG_LENGTH,
            )

            return request
        } finally {
            authenticationMessage.fill(0)
            fullHmac.fill(0)
        }
    }}

internal class RecoveryResponseAssembler(
    private val expectedMessageId: Int,
) {
    private var expectedChunkCount: Int? = null

    private val chunks =
        mutableMapOf<Int, ByteArray>()

    init {
        require(expectedMessageId in 0..255) {
            "Expected message ID must fit in one byte."
        }
    }

    fun accept(frame: ByteArray): ByteArray? {
        require(
            frame.size in
                RecoveryProtocol.RESPONSE_HEADER_LENGTH..
                RecoveryProtocol.MAX_RESPONSE_FRAME_LENGTH
        ) {
            "Invalid response frame length: ${frame.size}."
        }

        val version =
            frame[0].toInt() and 0xff

        val messageId =
            frame[1].toInt() and 0xff

        val chunkIndex =
            frame[2].toInt() and 0xff

        val chunkCount =
            frame[3].toInt() and 0xff

        require(version == RecoveryProtocol.VERSION) {
            "Unsupported response version: $version."
        }

        require(messageId == expectedMessageId) {
            "Unexpected response message ID: $messageId."
        }

        require(chunkCount > 0) {
            "Response chunk count cannot be zero."
        }

        require(chunkIndex < chunkCount) {
            "Response chunk index is outside the chunk count."
        }

        val establishedChunkCount =
            expectedChunkCount

        if (establishedChunkCount == null) {
            expectedChunkCount = chunkCount
        } else {
            require(
                establishedChunkCount == chunkCount
            ) {
                "Response chunk count changed during transfer."
            }
        }

        val payload =
            frame.copyOfRange(
                RecoveryProtocol.RESPONSE_HEADER_LENGTH,
                frame.size,
            )

        val existingPayload =
            chunks[chunkIndex]

        require(
            existingPayload == null ||
                existingPayload.contentEquals(payload)
        ) {
            "Conflicting duplicate response chunk."
        }

        chunks[chunkIndex] = payload

        if (chunks.size != chunkCount) {
            return null
        }

        val totalLength =
            (0 until chunkCount).sumOf { index ->
                chunks[index]?.size
                    ?: throw IllegalStateException(
                        "Response chunk $index is missing."
                    )
            }

        val completedResponse =
            ByteArray(totalLength)

        var destinationOffset = 0

        for (index in 0 until chunkCount) {
            val chunk =
                chunks[index]
                    ?: throw IllegalStateException(
                        "Response chunk $index is missing."
                    )

            chunk.copyInto(
                completedResponse,
                destinationOffset =
                    destinationOffset,
            )

            destinationOffset += chunk.size
        }

        return completedResponse
    }
}
