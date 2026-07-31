package com.jmendo182.aicamerarecovery

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothProfile
import android.content.Context
import android.os.Handler
import android.os.Looper
import java.util.UUID

internal object RecoveryGattUuids {
    val service: UUID =
        UUID.fromString(
            "7f0a1000-5f6b-4d3f-9a31-11f5d4c10000"
        )

    val request: UUID =
        UUID.fromString(
            "7f0a1001-5f6b-4d3f-9a31-11f5d4c10000"
        )

    val response: UUID =
        UUID.fromString(
            "7f0a1002-5f6b-4d3f-9a31-11f5d4c10000"
        )

    val challenge: UUID =
        UUID.fromString(
            "7f0a1003-5f6b-4d3f-9a31-11f5d4c10000"
        )

    val clientConfiguration: UUID =
        UUID.fromString(
            "00002902-0000-1000-8000-00805f9b34fb"
        )
}

internal enum class GatewayGattPhase {
    DISCONNECTED,
    CONNECTING,
    DISCOVERING_SERVICES,
    READY,
    ERROR,
}

internal data class GatewayGattStatus(
    val phase: GatewayGattPhase =
        GatewayGattPhase.DISCONNECTED,
    val message: String =
        "Gateway is not connected.",
    val requestFound: Boolean = false,
    val responseFound: Boolean = false,
    val challengeFound: Boolean = false,
)

private enum class RecoveryRequestKind {
    STATUS,
    RESTART_SURVEILLANCE,
}

@Suppress("DEPRECATION")
internal class BleGatewayClient(
    context: Context,
    private val calculateHmac:
        (ByteArray) -> ByteArray,
    private val onStatusChanged:
        (GatewayGattStatus) -> Unit,
    private val onRequestStateChanged:
        (Boolean, String) -> Unit,
    private val onRecoveryStatusReceived:
        (String) -> Unit,
    private val onRecoveryCommandReceived:
        (String) -> Unit,
) {
    private val appContext =
        context.applicationContext

    private val mainHandler =
        Handler(Looper.getMainLooper())

    private var bluetoothGatt: BluetoothGatt? = null

    private var requestCharacteristic:
        BluetoothGattCharacteristic? = null

    private var responseCharacteristic:
        BluetoothGattCharacteristic? = null

    private var challengeCharacteristic:
        BluetoothGattCharacteristic? = null

    private var isReady = false
    private var nextMessageId = 1
    private var pendingMessageId: Int? = null

    private var pendingRequestKind:
        RecoveryRequestKind? = null

    private var responseAssembler:
        RecoveryResponseAssembler? = null

    private var pendingRequestBytes:
        ByteArray? = null

    private val requestTimeoutRunnable =
        Runnable {
            failRequest(
                "Timed out waiting for the recovery gateway response."
            )
        }

    @SuppressLint("MissingPermission")
    private val gattCallback =
        object : BluetoothGattCallback() {
            override fun onConnectionStateChange(
                gatt: BluetoothGatt,
                status: Int,
                newState: Int,
            ) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    resetTransportState()
                    closeGatt(gatt)

                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "GATT connection failed with status $status.",
                        )
                    )

                    failRequest(
                        "The gateway connection failed."
                    )
                    return
                }

                when (newState) {
                    BluetoothProfile.STATE_CONNECTED -> {
                        publish(
                            GatewayGattStatus(
                                phase =
                                    GatewayGattPhase
                                        .DISCOVERING_SERVICES,
                                message =
                                    "Connected. Discovering recovery services...",
                            )
                        )

                        val discoveryStarted =
                            try {
                                gatt.discoverServices()
                            } catch (_: SecurityException) {
                                false
                            }

                        if (!discoveryStarted) {
                            publish(
                                GatewayGattStatus(
                                    phase =
                                        GatewayGattPhase.ERROR,
                                    message =
                                        "Unable to start GATT service discovery.",
                                )
                            )
                        }
                    }

                    BluetoothProfile.STATE_DISCONNECTED -> {
                        resetTransportState()
                        closeGatt(gatt)

                        publish(
                            GatewayGattStatus(
                                phase =
                                    GatewayGattPhase.DISCONNECTED,
                                message =
                                    "Gateway disconnected.",
                            )
                        )

                        failRequest(
                            "Gateway disconnected."
                        )
                    }
                }
            }

            override fun onServicesDiscovered(
                gatt: BluetoothGatt,
                status: Int,
            ) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Service discovery failed with status $status.",
                        )
                    )
                    return
                }

                val service =
                    gatt.getService(
                        RecoveryGattUuids.service
                    )

                if (service == null) {
                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Recovery GATT service was not found.",
                        )
                    )
                    return
                }

                val request =
                    service.getCharacteristic(
                        RecoveryGattUuids.request
                    )

                val response =
                    service.getCharacteristic(
                        RecoveryGattUuids.response
                    )

                val challenge =
                    service.getCharacteristic(
                        RecoveryGattUuids.challenge
                    )

                val requestFound = request != null
                val responseFound = response != null
                val challengeFound = challenge != null

                val missing =
                    mutableListOf<String>()

                if (!requestFound) {
                    missing += "request"
                }

                if (!responseFound) {
                    missing += "response"
                }

                if (!challengeFound) {
                    missing += "challenge"
                }

                if (missing.isNotEmpty()) {
                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Missing GATT characteristics: " +
                                    missing.joinToString(),
                            requestFound = requestFound,
                            responseFound = responseFound,
                            challengeFound = challengeFound,
                        )
                    )
                    return
                }

                requestCharacteristic = request
                responseCharacteristic = response
                challengeCharacteristic = challenge

                val notificationsEnabled =
                    try {
                        gatt.setCharacteristicNotification(
                            response,
                            true,
                        )
                    } catch (_: SecurityException) {
                        false
                    }

                if (!notificationsEnabled) {
                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Unable to enable response notifications.",
                            requestFound = true,
                            responseFound = true,
                            challengeFound = true,
                        )
                    )
                    return
                }

                val descriptor =
                    response?.getDescriptor(
                        RecoveryGattUuids
                            .clientConfiguration
                    )

                if (descriptor == null) {
                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Response notification descriptor was not found.",
                            requestFound = true,
                            responseFound = true,
                            challengeFound = true,
                        )
                    )
                    return
                }

                descriptor.value =
                    BluetoothGattDescriptor
                        .ENABLE_NOTIFICATION_VALUE

                val descriptorWriteStarted =
                    try {
                        gatt.writeDescriptor(descriptor)
                    } catch (_: SecurityException) {
                        false
                    }

                if (!descriptorWriteStarted) {
                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Unable to configure response notifications.",
                            requestFound = true,
                            responseFound = true,
                            challengeFound = true,
                        )
                    )
                    return
                }

                publish(
                    GatewayGattStatus(
                        phase =
                            GatewayGattPhase
                                .DISCOVERING_SERVICES,
                        message =
                            "Enabling recovery response notifications...",
                        requestFound = true,
                        responseFound = true,
                        challengeFound = true,
                    )
                )
            }

            override fun onDescriptorWrite(
                gatt: BluetoothGatt,
                descriptor: BluetoothGattDescriptor,
                status: Int,
            ) {
                if (
                    descriptor.uuid !=
                    RecoveryGattUuids.clientConfiguration
                ) {
                    return
                }

                if (
                    descriptor.characteristic.uuid !=
                    RecoveryGattUuids.response
                ) {
                    return
                }

                if (status != BluetoothGatt.GATT_SUCCESS) {
                    isReady = false

                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "Notification setup failed with status $status.",
                            requestFound = true,
                            responseFound = true,
                            challengeFound = true,
                        )
                    )
                    return
                }

                isReady = true

                publish(
                    GatewayGattStatus(
                        phase = GatewayGattPhase.READY,
                        message =
                            "Recovery GATT service is ready.",
                        requestFound = true,
                        responseFound = true,
                        challengeFound = true,
                    )
                )
            }

            override fun onCharacteristicRead(
                gatt: BluetoothGatt,
                characteristic:
                    BluetoothGattCharacteristic,
                status: Int,
            ) {
                if (
                    characteristic.uuid !=
                    RecoveryGattUuids.challenge
                ) {
                    return
                }

                if (status != BluetoothGatt.GATT_SUCCESS) {
                    failRequest(
                        "Challenge read failed with status $status."
                    )
                    return
                }

                val challenge =
                    characteristic.value?.copyOf()
                        ?: ByteArray(0)

                if (
                    challenge.size !=
                    RecoveryProtocol.CHALLENGE_LENGTH
                ) {
                    challenge.fill(0)

                    failRequest(
                        "Gateway returned an invalid authentication challenge."
                    )
                    return
                }

                val messageId =
                    pendingMessageId

                val requestKind =
                    pendingRequestKind

                if (
                    messageId == null ||
                    requestKind == null
                ) {
                    challenge.fill(0)
                    return
                }

                val request =
                    try {
                        when (requestKind) {
                            RecoveryRequestKind.STATUS ->
                                RecoveryProtocol
                                    .buildGetStatusRequest(
                                        messageId =
                                            messageId,
                                        challenge =
                                            challenge,
                                        calculateHmac =
                                            calculateHmac,
                                    )

                            RecoveryRequestKind
                                .RESTART_SURVEILLANCE ->
                                RecoveryProtocol
                                    .buildRestartSurveillanceRequest(
                                        messageId =
                                            messageId,
                                        challenge =
                                            challenge,
                                        calculateHmac =
                                            calculateHmac,
                                    )
                        }
                    } catch (error: Exception) {
                        challenge.fill(0)

                        failRequest(
                            "Unable to create authenticated request: " +
                                (
                                    error.message
                                        ?: "unknown error"
                                )
                        )
                        return
                    }

                challenge.fill(0)
                val requestTarget =
                    requestCharacteristic

                if (requestTarget == null) {
                    request.fill(0)

                    failRequest(
                        "Request characteristic is unavailable."
                    )
                    return
                }

                requestTarget.writeType =
                    BluetoothGattCharacteristic
                        .WRITE_TYPE_DEFAULT

                requestTarget.value = request
                pendingRequestBytes = request

                publishRequestState(
                    true,
                    when (requestKind) {
                        RecoveryRequestKind.STATUS ->
                            "Sending authenticated status request..."

                        RecoveryRequestKind
                            .RESTART_SURVEILLANCE ->
                            "Sending authenticated restart command..."
                    },
                )

                val writeStarted =
                    try {
                        gatt.writeCharacteristic(
                            requestTarget
                        )
                    } catch (_: SecurityException) {
                        false
                    }

                if (!writeStarted) {
                    failRequest(
                        "Unable to start the authenticated request write."
                    )
                    return
                }

                mainHandler.removeCallbacks(
                    requestTimeoutRunnable
                )

                mainHandler.postDelayed(
                    requestTimeoutRunnable,
                    REQUEST_TIMEOUT_MS,
                )
            }

            override fun onCharacteristicWrite(
                gatt: BluetoothGatt,
                characteristic:
                    BluetoothGattCharacteristic,
                status: Int,
            ) {
                if (
                    characteristic.uuid !=
                    RecoveryGattUuids.request
                ) {
                    return
                }

                pendingRequestBytes?.fill(0)
                pendingRequestBytes = null

                if (status != BluetoothGatt.GATT_SUCCESS) {
                    failRequest(
                        "Authenticated request write failed with status $status."
                    )
                    return
                }

                publishRequestState(
                    true,
                    "Waiting for gateway response...",
                )
            }

            override fun onCharacteristicChanged(
                gatt: BluetoothGatt,
                characteristic:
                    BluetoothGattCharacteristic,
            ) {
                if (
                    characteristic.uuid !=
                    RecoveryGattUuids.response
                ) {
                    return
                }

                val frame =
                    characteristic.value?.copyOf()
                        ?: return

                acceptResponseFrame(frame)
            }
        }

    @SuppressLint("MissingPermission")
    fun connect(device: BluetoothDevice) {
        closeCurrentGatt()
        resetTransportState()

        publish(
            GatewayGattStatus(
                phase = GatewayGattPhase.CONNECTING,
                message =
                    "Connecting to recovery gateway...",
            )
        )

        try {
            val newGatt =
                device.connectGatt(
                    appContext,
                    false,
                    gattCallback,
                    BluetoothDevice.TRANSPORT_LE,
                )

            if (newGatt == null) {
                publish(
                    GatewayGattStatus(
                        phase = GatewayGattPhase.ERROR,
                        message =
                            "Android could not create a GATT connection.",
                    )
                )
                return
            }

            bluetoothGatt = newGatt
        } catch (_: SecurityException) {
            publish(
                GatewayGattStatus(
                    phase = GatewayGattPhase.ERROR,
                    message =
                        "Bluetooth connection permission was denied.",
                )
            )
        } catch (error: IllegalArgumentException) {
            publish(
                GatewayGattStatus(
                    phase = GatewayGattPhase.ERROR,
                    message =
                        "Invalid gateway connection: ${error.message}",
                )
            )
        }
    }

    fun requestStatus() {
        startRequest(
            RecoveryRequestKind.STATUS
        )
    }

    fun restartSurveillance() {
        startRequest(
            RecoveryRequestKind
                .RESTART_SURVEILLANCE
        )
    }

    @SuppressLint("MissingPermission")
    private fun startRequest(
        requestKind: RecoveryRequestKind,
    ) {
        val gatt = bluetoothGatt
        val challenge = challengeCharacteristic

        if (!isReady || gatt == null || challenge == null) {
            publishRequestState(
                false,
                "Connect to the recovery gateway first.",
            )
            return
        }

        if (pendingMessageId != null) {
            publishRequestState(
                true,
                "A recovery request is already in progress.",
            )
            return
        }

        val messageId = nextMessageId

        nextMessageId =
            if (nextMessageId >= 255) {
                1
            } else {
                nextMessageId + 1
            }

        pendingMessageId = messageId
        pendingRequestKind = requestKind

        responseAssembler =
            RecoveryResponseAssembler(messageId)

        publishRequestState(
            true,
            when (requestKind) {
                RecoveryRequestKind.STATUS ->
                    "Reading authentication challenge for status..."

                RecoveryRequestKind
                    .RESTART_SURVEILLANCE ->
                    "Reading authentication challenge for restart command..."
            },
        )

        val readStarted =
            try {
                gatt.readCharacteristic(challenge)
            } catch (_: SecurityException) {
                false
            }

        if (!readStarted) {
            failRequest(
                "Unable to start the challenge read."
            )
        }
    }
    @SuppressLint("MissingPermission")
    fun disconnect() {
        val gatt = bluetoothGatt
        bluetoothGatt = null

        resetTransportState()
        failRequest("Gateway disconnected.")

        if (gatt != null) {
            try {
                gatt.disconnect()
            } catch (_: SecurityException) {
                // Permission may have changed.
            } finally {
                gatt.close()
            }
        }

        publish(
            GatewayGattStatus(
                phase = GatewayGattPhase.DISCONNECTED,
                message = "Gateway disconnected.",
            )
        )
    }

    fun close() {
        mainHandler.removeCallbacksAndMessages(null)

        pendingRequestBytes?.fill(0)
        pendingRequestBytes = null

        pendingMessageId = null
        pendingRequestKind = null
        responseAssembler = null

        resetTransportState()
        closeCurrentGatt()
    }

    private fun acceptResponseFrame(
        frame: ByteArray,
    ) {
        val assembler = responseAssembler

        if (
            pendingMessageId == null ||
            assembler == null
        ) {
            return
        }

        val completedResponse =
            try {
                assembler.accept(frame)
            } catch (error: Exception) {
                failRequest(
                    "Invalid recovery response: " +
                        (
                            error.message
                                ?: "unknown error"
                        )
                )
                return
            }

        if (completedResponse == null) {
            publishRequestState(
                true,
                when (pendingRequestKind) {
                    RecoveryRequestKind.STATUS ->
                        "Receiving recovery status..."

                    RecoveryRequestKind
                        .RESTART_SURVEILLANCE ->
                        "Receiving restart command result..."

                    null ->
                        "Receiving recovery response..."
                },
            )
            return
        }

        val completedRequestKind =
            pendingRequestKind

        if (completedRequestKind == null) {
            completedResponse.fill(0)

            failRequest(
                "Recovery request state was lost."
            )
            return
        }

        mainHandler.removeCallbacks(
            requestTimeoutRunnable
        )

        pendingMessageId = null
        pendingRequestKind = null
        responseAssembler = null

        val responseText =
            completedResponse.toString(
                Charsets.UTF_8
            )

        completedResponse.fill(0)

        publishRequestState(
            false,
            when (completedRequestKind) {
                RecoveryRequestKind.STATUS ->
                    "Recovery status received."

                RecoveryRequestKind
                    .RESTART_SURVEILLANCE ->
                    "Restart command response received."
            },
        )

        mainHandler.post {
            when (completedRequestKind) {
                RecoveryRequestKind.STATUS ->
                    onRecoveryStatusReceived(
                        responseText
                    )

                RecoveryRequestKind
                    .RESTART_SURVEILLANCE ->
                    onRecoveryCommandReceived(
                        responseText
                    )
            }
        }
    }

    private fun failRequest(message: String) {
        mainHandler.removeCallbacks(
            requestTimeoutRunnable
        )

        pendingRequestBytes?.fill(0)
        pendingRequestBytes = null

        val hadPendingRequest =
            pendingMessageId != null ||
                pendingRequestKind != null ||
                responseAssembler != null

        pendingMessageId = null
        pendingRequestKind = null
        responseAssembler = null

        if (hadPendingRequest) {
            publishRequestState(
                false,
                message,
            )
        }
    }

    private fun resetTransportState() {
        isReady = false

        requestCharacteristic = null
        responseCharacteristic = null
        challengeCharacteristic = null
    }

    private fun closeGatt(gatt: BluetoothGatt) {
        if (bluetoothGatt === gatt) {
            bluetoothGatt = null
        }

        gatt.close()
    }

    private fun closeCurrentGatt() {
        val gatt = bluetoothGatt
        bluetoothGatt = null
        gatt?.close()
    }

    private fun publish(
        status: GatewayGattStatus,
    ) {
        mainHandler.post {
            onStatusChanged(status)
        }
    }

    private fun publishRequestState(
        inProgress: Boolean,
        message: String,
    ) {
        mainHandler.post {
            onRequestStateChanged(
                inProgress,
                message,
            )
        }
    }

    companion object {
        private const val REQUEST_TIMEOUT_MS =
            8_000L
    }
}
