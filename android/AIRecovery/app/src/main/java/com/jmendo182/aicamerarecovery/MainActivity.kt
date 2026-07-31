package com.jmendo182.aicamerarecovery

import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.TextButton
import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.enableEdgeToEdge
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.jmendo182.aicamerarecovery.ui.theme.AICRTheme

private const val GATEWAY_NAME = "AI-Camera-Recovery"
private const val SCAN_TIMEOUT_MS = 10_000L

private val RECOVERY_SERVICE_UUID: ParcelUuid =
    ParcelUuid.fromString(
        "7f0a1000-5f6b-4d3f-9a31-11f5d4c10000"
    )

private val BLE_PERMISSIONS = arrayOf(
    Manifest.permission.BLUETOOTH_SCAN,
    Manifest.permission.BLUETOOTH_CONNECT,
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        enableEdgeToEdge()

        setContent {
            AICRTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background,
                ) {
                    RecoveryDiscoveryScreen()
                }
            }
        }
    }
}

private fun hasBlePermissions(context: Context): Boolean {
    return BLE_PERMISSIONS.all { permission ->
        context.checkSelfPermission(permission) ==
                PackageManager.PERMISSION_GRANTED
    }
}

@SuppressLint("MissingPermission")
@Composable
private fun RecoveryDiscoveryScreen() {
    val context = LocalContext.current

    val recoveryKeyStore = remember {
        RecoveryKeyStore()
    }

    var recoveryKeyText by remember {
        mutableStateOf("")
    }

    var recoveryKeyEnrolled by remember {
        mutableStateOf(
            runCatching {
                recoveryKeyStore.hasKey()
            }.getOrDefault(false)
        )
    }

    var recoveryKeyMessage by remember {
        mutableStateOf(
            if (recoveryKeyEnrolled) {
                "A recovery key is enrolled."
            } else {
                "No recovery key is enrolled."
            }
        )
    }

    var showDeleteKeyConfirmation by remember {
        mutableStateOf(false)
    }

    var showRestartConfirmation by remember {
        mutableStateOf(false)
    }

    var recoveryCommandJson by remember {
        mutableStateOf<String?>(null)
    }

    var recoveryRequestInProgress by remember {
        mutableStateOf(false)
    }

    var recoveryRequestMessage by remember {
        mutableStateOf(
            "No recovery status request has been sent."
        )
    }

    var recoveryStatusJson by remember {
        mutableStateOf<String?>(null)
    }

    val bluetoothManager = remember {
        context.getSystemService(BluetoothManager::class.java)
    }

    val bluetoothAdapter = remember {
        bluetoothManager?.adapter
    }

    val mainHandler = remember {
        Handler(Looper.getMainLooper())
    }

    var permissionsGranted by remember {
        mutableStateOf(hasBlePermissions(context))
    }

    var activeScanner by remember {
        mutableStateOf<BluetoothLeScanner?>(null)
    }

    var isScanning by remember {
        mutableStateOf(false)
    }

    var gatewayName by remember {
        mutableStateOf<String?>(null)
    }

    var gatewayAddress by remember {
        mutableStateOf<String?>(null)
    }

    var gatewayDevice by remember {
        mutableStateOf<BluetoothDevice?>(null)
    }

    var gattStatus by remember {
        mutableStateOf(GatewayGattStatus())
    }

    var statusMessage by remember {
        mutableStateOf(
            if (permissionsGranted) {
                "Ready to scan for the recovery gateway."
            } else {
                "Nearby devices permission is required."
            }
        )
    }

    val gatewayClient =
        remember(
            context,
            recoveryKeyStore,
        ) {
            BleGatewayClient(
                context = context,
                calculateHmac =
                    recoveryKeyStore::calculateHmac,
                onStatusChanged = { newStatus ->
                    gattStatus = newStatus
                    statusMessage =
                        newStatus.message
                },
                onRequestStateChanged = {
                        inProgress,
                        message,
                    ->
                    recoveryRequestInProgress =
                        inProgress

                    recoveryRequestMessage =
                        message
                },
                onRecoveryStatusReceived = {
                        responseText,
                    ->
                    recoveryStatusJson =
                        responseText
                },
                onRecoveryCommandReceived = {
                        responseText,
                    ->
                    recoveryCommandJson =
                        responseText
                },
            )
        }

    val scanCallback = remember {
        object : ScanCallback() {
            override fun onScanResult(
                callbackType: Int,
                result: ScanResult,
            ) {
                mainHandler.removeCallbacksAndMessages(null)

                try {
                    activeScanner?.stopScan(this)
                } catch (_: SecurityException) {
                    // Permission may have changed while scanning.
                }

                isScanning = false

                gatewayName =
                    result.scanRecord?.deviceName
                        ?: GATEWAY_NAME

                gatewayAddress = result.device.address
                gatewayDevice = result.device
                gattStatus = GatewayGattStatus()

                statusMessage =
                    "Recovery gateway discovered."
            }

            override fun onScanFailed(errorCode: Int) {
                mainHandler.removeCallbacksAndMessages(null)

                isScanning = false
                statusMessage =
                    "BLE scan failed with code $errorCode."
            }
        }
    }

    fun stopScanForTimeout() {
        if (!isScanning) {
            return
        }

        try {
            activeScanner?.stopScan(scanCallback)
        } catch (_: SecurityException) {
            // Permission may have changed while scanning.
        }

        isScanning = false
        statusMessage =
            "No recovery gateway was found. Check that the ESP32 is powered and nearby."
    }

    fun startGatewayScan() {
        gatewayClient.disconnect()

        gatewayName = null
        gatewayAddress = null
        gatewayDevice = null
        gattStatus = GatewayGattStatus()

        if (!hasBlePermissions(context)) {
            permissionsGranted = false
            statusMessage =
                "Nearby devices permission is required."
            return
        }

        permissionsGranted = true

        if (bluetoothAdapter == null) {
            statusMessage =
                "This phone does not support Bluetooth."
            return
        }

        if (!bluetoothAdapter.isEnabled) {
            statusMessage =
                "Bluetooth must be enabled before scanning."
            return
        }

        val scanner = bluetoothAdapter.bluetoothLeScanner

        if (scanner == null) {
            statusMessage =
                "The Bluetooth LE scanner is unavailable."
            return
        }

        val filter = ScanFilter.Builder()
            .setServiceUuid(RECOVERY_SERVICE_UUID)
            .build()

        val settings = ScanSettings.Builder()
            .setScanMode(
                ScanSettings.SCAN_MODE_LOW_LATENCY
            )
            .build()

        activeScanner = scanner
        isScanning = true
        statusMessage =
            "Scanning for $GATEWAY_NAME..."

        try {
            scanner.startScan(
                listOf(filter),
                settings,
                scanCallback,
            )
        } catch (error: SecurityException) {
            isScanning = false
            permissionsGranted = false
            statusMessage =
                "Bluetooth permission was denied."
            return
        } catch (error: IllegalStateException) {
            isScanning = false
            statusMessage =
                "Bluetooth is not ready: ${error.message}"
            return
        }

        mainHandler.removeCallbacksAndMessages(null)
        mainHandler.postDelayed(
            { stopScanForTimeout() },
            SCAN_TIMEOUT_MS,
        )
    }

    val permissionLauncher =
        rememberLauncherForActivityResult(
            contract =
                ActivityResultContracts
                    .RequestMultiplePermissions(),
        ) { results ->
            permissionsGranted =
                BLE_PERMISSIONS.all { permission ->
                    results[permission] == true
                }

            statusMessage =
                if (permissionsGranted) {
                    "Permission granted. Tap Scan Gateway."
                } else {
                    "Nearby devices permission was denied."
                }
        }

    val enableBluetoothLauncher =
        rememberLauncherForActivityResult(
            contract =
                ActivityResultContracts
                    .StartActivityForResult(),
        ) {
            statusMessage =
                if (bluetoothAdapter?.isEnabled == true) {
                    "Bluetooth enabled. Tap Scan Gateway."
                } else {
                    "Bluetooth remains disabled."
                }
        }

    DisposableEffect(gatewayClient) {
        onDispose {
            mainHandler.removeCallbacksAndMessages(null)

            try {
                activeScanner?.stopScan(scanCallback)
            } catch (_: SecurityException) {
                // Activity is closing.
            }
            gatewayClient.close()
        }
    }

    if (showDeleteKeyConfirmation) {
        AlertDialog(
            onDismissRequest = {
                showDeleteKeyConfirmation = false
            },
            title = {
                Text("Delete recovery key?")
            },
            text = {
                Text(
                    "The app will no longer be able to authenticate recovery requests until the key is enrolled again."
                )
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        try {
                            recoveryKeyStore.deleteKey()

                            recoveryKeyText = ""
                            recoveryKeyEnrolled = false
                            recoveryStatusJson = null
                            recoveryKeyMessage =
                                "Recovery key was deleted."
                        } catch (error: Exception) {
                            recoveryKeyMessage =
                                "Key deletion failed: " +
                                    (
                                        error.message
                                            ?: "unknown error"
                                    )
                        } finally {
                            showDeleteKeyConfirmation =
                                false
                        }
                    },
                ) {
                    Text("Delete")
                }
            },
            dismissButton = {
                TextButton(
                    onClick = {
                        showDeleteKeyConfirmation =
                            false
                    },
                ) {
                    Text("Cancel")
                }
            },
        )
    }
    if (showRestartConfirmation) {
        AlertDialog(
            onDismissRequest = {
                showRestartConfirmation = false
            },
            title = {
                Text("Restart surveillance?")
            },
            text = {
                Text(
                    "This restarts only the fixed field-surveillance service. " +
                        "Recording may be interrupted briefly. " +
                        "The command cannot change the boot mode."
                )
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        showRestartConfirmation =
                            false

                        recoveryCommandJson = null

                        gatewayClient
                            .restartSurveillance()
                    },
                ) {
                    Text("Restart")
                }
            },
            dismissButton = {
                TextButton(
                    onClick = {
                        showRestartConfirmation =
                            false
                    },
                ) {
                    Text("Cancel")
                }
            },
        )
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(
                    rememberScrollState()
                )
                .padding(innerPadding)
                .navigationBarsPadding()
                .padding(24.dp)
                .padding(bottom = 32.dp),
            verticalArrangement =
                Arrangement.spacedBy(16.dp),
        ) {
            Text(
                text = "AI Camera Recovery",
                style =
                    MaterialTheme.typography.headlineMedium,
                fontWeight = FontWeight.Bold,
            )

            Text(
                text = statusMessage,
                style =
                    MaterialTheme.typography.bodyLarge,
            )

            Card(
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement =
                        Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "Recovery Transport",
                        fontWeight = FontWeight.Bold,
                    )

                    Text(
                        text =
                            "Nearby permission: " +
                                    if (permissionsGranted) {
                                        "Granted"
                                    } else {
                                        "Not granted"
                                    },
                    )

                    Text(
                        text =
                            "Bluetooth: " +
                                    when {
                                        bluetoothAdapter == null ->
                                            "Unavailable"

                                        !permissionsGranted ->
                                            "Permission required"

                                        bluetoothAdapter.isEnabled ->
                                            "Enabled"

                                        else ->
                                            "Disabled"
                                    },
                    )

                    Text(
                        text =
                            "Gateway: " +
                                    (gatewayName
                                        ?: "Not discovered"),
                    )

                    gatewayAddress?.let { address ->
                        Text(
                            text = "Address: $address",
                        )
                    }
                }
            }
            Card(
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement =
                        Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "GATT Connection",
                        fontWeight = FontWeight.Bold,
                    )

                    Text(
                        text =
                            "State: " +
                                    when (gattStatus.phase) {
                                        GatewayGattPhase.DISCONNECTED ->
                                            "Disconnected"

                                        GatewayGattPhase.CONNECTING ->
                                            "Connecting"

                                        GatewayGattPhase.DISCOVERING_SERVICES ->
                                            "Discovering services"

                                        GatewayGattPhase.READY ->
                                            "Ready"

                                        GatewayGattPhase.ERROR ->
                                            "Error"
                                    },
                    )

                    Text(
                        text = gattStatus.message,
                    )

                    Text(
                        text =
                            "Request characteristic: " +
                                    if (gattStatus.requestFound) {
                                        "Found"
                                    } else {
                                        "Not verified"
                                    },
                    )

                    Text(
                        text =
                            "Response characteristic: " +
                                    if (gattStatus.responseFound) {
                                        "Found"
                                    } else {
                                        "Not verified"
                                    },
                    )

                    Text(
                        text =
                            "Challenge characteristic: " +
                                    if (gattStatus.challengeFound) {
                                        "Found"
                                    } else {
                                        "Not verified"
                                    },
                    )
                }
            }

            Card(
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement =
                        Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        text = "Recovery Authentication",
                        fontWeight = FontWeight.Bold,
                    )

                    Text(
                        text =
                            "Key status: " +
                                    if (recoveryKeyEnrolled) {
                                        "Enrolled"
                                    } else {
                                        "Not enrolled"
                                    },
                    )

                    Text(
                        text = recoveryKeyMessage,
                    )

                    if (!recoveryKeyEnrolled) {
                        OutlinedTextField(
                            modifier = Modifier.fillMaxWidth(),
                            value = recoveryKeyText,
                            onValueChange = { newValue ->
                                recoveryKeyText =
                                    newValue
                                        .filter { character ->
                                            character.isDigit() ||
                                                    character
                                                        .lowercaseChar() in
                                                    'a'..'f'
                                        }
                                        .take(64)
                            },
                            label = {
                                Text("64-character recovery key")
                            },
                            supportingText = {
                                Text(
                                    "${recoveryKeyText.length}/64 hexadecimal characters"
                                )
                            },
                            singleLine = true,
                            visualTransformation =
                                PasswordVisualTransformation(),
                            keyboardOptions =
                                KeyboardOptions(
                                    keyboardType =
                                        KeyboardType.Ascii,
                                ),
                        )

                        Button(
                            modifier = Modifier.fillMaxWidth(),
                            enabled =
                                recoveryKeyText.length == 64,
                            onClick = {
                                try {
                                    recoveryKeyStore.enrollHexKey(
                                        recoveryKeyText
                                    )

                                    recoveryKeyText = ""
                                    recoveryKeyEnrolled = true
                                    recoveryKeyMessage =
                                        "Recovery key was stored in Android Keystore."
                                } catch (error: Exception) {
                                    recoveryKeyText = ""
                                    recoveryKeyEnrolled = false
                                    recoveryKeyMessage =
                                        "Key enrollment failed: " +
                                                (
                                                        error.message
                                                            ?: "unknown error"
                                                        )
                                }
                            },
                        ) {
                            Text("Enroll Recovery Key")
                        }
                    } else {
                        Button(
                            modifier = Modifier.fillMaxWidth(),
                            onClick = {
                                showDeleteKeyConfirmation = true
                            },
                        ) {
                            Text("Delete Recovery Key")
                        }
                    }
                }
            }

            Card(
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier =
                        Modifier.padding(16.dp),
                    verticalArrangement =
                        Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        text = "Recovery Status",
                        fontWeight =
                            FontWeight.Bold,
                    )

                    Text(
                        text =
                            recoveryRequestMessage,
                    )

                    Button(
                        modifier =
                            Modifier.fillMaxWidth(),
                        enabled =
                            gattStatus.phase ==
                                GatewayGattPhase.READY &&
                                recoveryKeyEnrolled &&
                                !recoveryRequestInProgress,
                        onClick = {
                            recoveryStatusJson =
                                null

                            gatewayClient
                                .requestStatus()
                        },
                    ) {
                        if (
                            recoveryRequestInProgress
                        ) {
                            Row(
                                verticalAlignment =
                                    Alignment
                                        .CenterVertically,
                                horizontalArrangement =
                                    Arrangement
                                        .spacedBy(12.dp),
                            ) {
                                CircularProgressIndicator(
                                    modifier =
                                        Modifier.size(
                                            22.dp
                                        ),
                                    strokeWidth = 3.dp,
                                )

                                Text(
                                    "Request in Progress"
                                )
                            }
                        } else {
                            Text(
                                "Get Recovery Status"
                            )
                        }
                    }

                    if (!recoveryKeyEnrolled) {
                        Text(
                            text =
                                "Enroll the recovery key before requesting status.",
                        )
                    }

                    RecoveryStatusDashboard(
                        responseText =
                            recoveryStatusJson,
                    )
                }
            }
            Card(
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier =
                        Modifier.padding(16.dp),
                    verticalArrangement =
                        Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        text = "Field Commands",
                        fontWeight =
                            FontWeight.Bold,
                    )

                    Text(
                        text =
                            "Only fixed, allowlisted commands are available. " +
                                "Remote boot-mode changes and arbitrary commands are not supported.",
                    )

                    Button(
                        modifier =
                            Modifier.fillMaxWidth(),
                        enabled =
                            gattStatus.phase ==
                                GatewayGattPhase.READY &&
                                recoveryKeyEnrolled &&
                                !recoveryRequestInProgress,
                        onClick = {
                            showRestartConfirmation =
                                true
                        },
                    ) {
                        if (
                            recoveryRequestInProgress
                        ) {
                            Row(
                                verticalAlignment =
                                    Alignment
                                        .CenterVertically,
                                horizontalArrangement =
                                    Arrangement
                                        .spacedBy(12.dp),
                            ) {
                                CircularProgressIndicator(
                                    modifier =
                                        Modifier.size(
                                            22.dp
                                        ),
                                    strokeWidth = 3.dp,
                                )

                                Text(
                                    "Request in Progress"
                                )
                            }
                        } else {
                            Text(
                                "Restart Surveillance"
                            )
                        }
                    }

                    if (!recoveryKeyEnrolled) {
                        Text(
                            text =
                                "Enroll the recovery key before running field commands.",
                        )
                    }

                    RecoveryCommandResult(
                        responseText =
                            recoveryCommandJson,
                    )
                }
            }

            when {
                !permissionsGranted -> {
                    Button(
                        modifier =
                            Modifier.fillMaxWidth(),
                        onClick = {
                            permissionLauncher.launch(
                                BLE_PERMISSIONS
                            )
                        },
                    ) {
                        Text("Allow Nearby Devices")
                    }
                }

                bluetoothAdapter?.isEnabled == false -> {
                    Button(
                        modifier =
                            Modifier.fillMaxWidth(),
                        onClick = {
                            enableBluetoothLauncher.launch(
                                Intent(
                                    BluetoothAdapter
                                        .ACTION_REQUEST_ENABLE
                                )
                            )
                        },
                    ) {
                        Text("Enable Bluetooth")
                    }
                }

                else -> {
                    Button(
                        modifier =
                            Modifier.fillMaxWidth(),
                        enabled = !isScanning,
                        onClick = {
                            startGatewayScan()
                        },
                    ) {
                        if (isScanning) {
                            Row(
                                verticalAlignment =
                                    Alignment.CenterVertically,
                                horizontalArrangement =
                                    Arrangement.spacedBy(
                                        12.dp
                                    ),
                            ) {
                                CircularProgressIndicator(
                                    modifier =
                                        Modifier.size(22.dp),
                                    strokeWidth = 3.dp,
                                )

                                Text("Scanning")
                            }
                        } else {
                            Text("Scan Gateway")
                        }
                    }
                }
            }

            gatewayDevice?.let { device ->
                when (gattStatus.phase) {
                    GatewayGattPhase.CONNECTING,
                    GatewayGattPhase.DISCOVERING_SERVICES -> {
                        Button(
                            modifier = Modifier.fillMaxWidth(),
                            enabled = false,
                            onClick = {},
                        ) {
                            Row(
                                verticalAlignment =
                                    Alignment.CenterVertically,
                                horizontalArrangement =
                                    Arrangement.spacedBy(12.dp),
                            ) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(22.dp),
                                    strokeWidth = 3.dp,
                                )

                                Text("Connecting")
                            }
                        }
                    }

                    GatewayGattPhase.READY -> {
                        Button(
                            modifier = Modifier.fillMaxWidth(),
                            onClick = {
                                gatewayClient.disconnect()
                            },
                        ) {
                            Text("Disconnect Gateway")
                        }
                    }

                    else -> {
                        Button(
                            modifier = Modifier.fillMaxWidth(),
                            enabled = !isScanning,
                            onClick = {
                                gatewayClient.connect(device)
                            },
                        ) {
                            Text("Connect Gateway")
                        }
                    }
                }
            }

            if (gatewayAddress != null) {
                Spacer(
                    modifier = Modifier.height(4.dp),
                )

                Text(
                    text =
                        "Authenticated allowlisted recovery channel is available.",
                    color =
                        MaterialTheme.colorScheme.primary,
                    fontWeight = FontWeight.Medium,
                )
            }
        }
    }
}
