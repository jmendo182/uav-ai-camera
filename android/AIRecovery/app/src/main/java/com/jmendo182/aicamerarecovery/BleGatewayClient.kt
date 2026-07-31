package com.jmendo182.aicamerarecovery

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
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

internal class BleGatewayClient(
    context: Context,
    private val onStatusChanged:
        (GatewayGattStatus) -> Unit,
) {
    private val appContext =
        context.applicationContext

    private val mainHandler =
        Handler(Looper.getMainLooper())

    private var bluetoothGatt: BluetoothGatt? = null

    private val gattCallback =
        object : BluetoothGattCallback() {
            override fun onConnectionStateChange(
                gatt: BluetoothGatt,
                status: Int,
                newState: Int,
            ) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    closeGatt(gatt)

                    publish(
                        GatewayGattStatus(
                            phase = GatewayGattPhase.ERROR,
                            message =
                                "GATT connection failed with status $status.",
                        )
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
                        closeGatt(gatt)

                        publish(
                            GatewayGattStatus(
                                phase =
                                    GatewayGattPhase.DISCONNECTED,
                                message =
                                    "Gateway disconnected.",
                            )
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

                val requestFound =
                    service.getCharacteristic(
                        RecoveryGattUuids.request
                    ) != null

                val responseFound =
                    service.getCharacteristic(
                        RecoveryGattUuids.response
                    ) != null

                val challengeFound =
                    service.getCharacteristic(
                        RecoveryGattUuids.challenge
                    ) != null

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
        }
    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    fun connect(device: BluetoothDevice) {
        closeCurrentGatt()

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

    @SuppressLint("MissingPermission")
    fun disconnect() {
        val gatt = bluetoothGatt
        bluetoothGatt = null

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
        closeCurrentGatt()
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

    private fun publish(status: GatewayGattStatus) {
        mainHandler.post {
            onStatusChanged(status)
        }
    }
}