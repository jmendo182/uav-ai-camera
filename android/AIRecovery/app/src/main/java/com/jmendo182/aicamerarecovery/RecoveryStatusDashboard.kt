package com.jmendo182.aicamerarecovery

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.json.JSONObject

internal data class RecoveryAgentSnapshot(
    val pid: Int?,
    val uid: Int?,
    val protocol: Int?,
    val readOnly: Boolean?,
)

internal data class RecoveryPowerSnapshot(
    val available: Boolean?,
    val raw: String?,
    val activeUndervoltage: Boolean?,
    val undervoltageHasOccurred: Boolean?,
    val activeThrottling: Boolean?,
    val throttlingHasOccurred: Boolean?,
    val activeFrequencyCapped: Boolean?,
    val frequencyCappingHasOccurred: Boolean?,
)

internal data class RecoveryServiceSnapshot(
    val name: String,
    val enabled: String?,
    val active: String?,
    val sub: String?,
    val load: String?,
)

internal data class RecoveryStatusSnapshot(
    val state: String?,
    val accepted: Boolean?,
    val requestId: String?,
    val protocol: Int?,
    val hostname: String?,
    val mode: String?,
    val uptimeSeconds: Double?,
    val agent: RecoveryAgentSnapshot?,
    val power: RecoveryPowerSnapshot?,
    val services: List<RecoveryServiceSnapshot>,
    val rawJson: String,
)

internal object RecoveryStatusParser {
    fun parse(rawJson: String): RecoveryStatusSnapshot {
        val root = JSONObject(rawJson)
        val result = root.optJSONObject("result")

        val agentObject =
            result?.optJSONObject("agent")

        val powerObject =
            result?.optJSONObject("power")

        val servicesObject =
            result?.optJSONObject("services")

        val agent =
            agentObject?.let { objectValue ->
                RecoveryAgentSnapshot(
                    pid =
                        objectValue.intOrNull("pid"),
                    uid =
                        objectValue.intOrNull("uid"),
                    protocol =
                        objectValue.intOrNull(
                            "protocol"
                        ),
                    readOnly =
                        objectValue.booleanOrNull(
                            "read_only"
                        ),
                )
            }

        val power =
            powerObject?.let { objectValue ->
                RecoveryPowerSnapshot(
                    available =
                        objectValue.booleanOrNull(
                            "available"
                        ),
                    raw =
                        objectValue.stringOrNull(
                            "raw"
                        ),
                    activeUndervoltage =
                        objectValue.booleanOrNull(
                            "active_undervoltage"
                        ),
                    undervoltageHasOccurred =
                        objectValue.booleanOrNull(
                            "undervoltage_has_occurred"
                        ),
                    activeThrottling =
                        objectValue.booleanOrNull(
                            "active_throttling"
                        ),
                    throttlingHasOccurred =
                        objectValue.booleanOrNull(
                            "throttling_has_occurred"
                        ),
                    activeFrequencyCapped =
                        objectValue.booleanOrNull(
                            "active_frequency_capped"
                        ),
                    frequencyCappingHasOccurred =
                        objectValue.booleanOrNull(
                            "frequency_capping_has_occurred"
                        ),
                )
            }

        val services =
            mutableListOf<RecoveryServiceSnapshot>()

        if (servicesObject != null) {
            val serviceNames =
                mutableListOf<String>()

            val keys = servicesObject.keys()

            while (keys.hasNext()) {
                serviceNames += keys.next()
            }

            serviceNames
                .sorted()
                .forEach { serviceName ->
                    val serviceObject =
                        servicesObject.optJSONObject(
                            serviceName
                        )

                    services +=
                        RecoveryServiceSnapshot(
                            name = serviceName,
                            enabled =
                                serviceObject
                                    ?.stringOrNull(
                                        "enabled"
                                    ),
                            active =
                                serviceObject
                                    ?.stringOrNull(
                                        "active"
                                    ),
                            sub =
                                serviceObject
                                    ?.stringOrNull(
                                        "sub"
                                    ),
                            load =
                                serviceObject
                                    ?.stringOrNull(
                                        "load"
                                    ),
                        )
                }
        }

        return RecoveryStatusSnapshot(
            state =
                root.stringOrNull("state"),
            accepted =
                root.booleanOrNull("accepted"),
            requestId =
                root.stringOrNull("request_id"),
            protocol =
                root.intOrNull("protocol"),
            hostname =
                result?.stringOrNull("hostname"),
            mode =
                result?.stringOrNull("mode"),
            uptimeSeconds =
                result?.doubleOrNull(
                    "uptime_seconds"
                ),
            agent = agent,
            power = power,
            services = services,
            rawJson = rawJson,
        )
    }
}

@Composable
internal fun RecoveryStatusDashboard(
    responseText: String?,
) {
    if (responseText == null) {
        return
    }

    val parseResult =
        remember(responseText) {
            runCatching {
                RecoveryStatusParser.parse(
                    responseText
                )
            }
        }

    val snapshot = parseResult.getOrNull()

    if (snapshot == null) {
        Text(
            text =
                "The gateway response could not be displayed as a dashboard.",
            color =
                MaterialTheme.colorScheme.error,
        )

        RawResponseSection(
            responseText = responseText,
            initiallyExpanded = true,
        )

        return
    }

    val powerHealthy =
        snapshot.power?.let { power ->
            power.available != false &&
                power.activeUndervoltage != true &&
                power.activeThrottling != true &&
                power.activeFrequencyCapped != true
        }

    Column(
        verticalArrangement =
            Arrangement.spacedBy(12.dp),
    ) {
        DashboardSection(
            title = "System",
        ) {
            DetailRow(
                label = "Request",
                value =
                    when (snapshot.accepted) {
                        true -> "Authenticated"
                        false -> "Rejected"
                        null -> "Unknown"
                    },
            )

            DetailRow(
                label = "State",
                value =
                    snapshot.state
                        ?.replaceFirstChar {
                            it.uppercase()
                        }
                        ?: "Unknown",
            )

            DetailRow(
                label = "Hostname",
                value =
                    snapshot.hostname
                        ?: "Unknown",
            )

            DetailRow(
                label = "Boot mode",
                value =
                    snapshot.mode
                        ?.replaceFirstChar {
                            it.uppercase()
                        }
                        ?: "Unknown",
            )

            DetailRow(
                label = "Uptime",
                value =
                    formatUptime(
                        snapshot.uptimeSeconds
                    ),
            )
        }

        DashboardSection(
            title = "Power Health",
        ) {
            DetailRow(
                label = "Status",
                value =
                    when (powerHealthy) {
                        true -> "Healthy"
                        false -> "Attention required"
                        null -> "Unavailable"
                    },
            )

            DetailRow(
                label = "Active undervoltage",
                value =
                    snapshot.power
                        ?.activeUndervoltage
                        .yesNoUnknown(),
            )

            DetailRow(
                label = "Active throttling",
                value =
                    snapshot.power
                        ?.activeThrottling
                        .yesNoUnknown(),
            )

            DetailRow(
                label = "Frequency capped",
                value =
                    snapshot.power
                        ?.activeFrequencyCapped
                        .yesNoUnknown(),
            )

            DetailRow(
                label = "Past undervoltage",
                value =
                    snapshot.power
                        ?.undervoltageHasOccurred
                        .yesNoUnknown(),
            )

            DetailRow(
                label = "Past throttling",
                value =
                    snapshot.power
                        ?.throttlingHasOccurred
                        .yesNoUnknown(),
            )

            snapshot.power
                ?.raw
                ?.let { rawValue ->
                    DetailRow(
                        label = "Firmware value",
                        value = rawValue,
                    )
                }
        }

        DashboardSection(
            title = "Recovery Agent",
        ) {
            DetailRow(
                label = "Read-only",
                value =
                    snapshot.agent
                        ?.readOnly
                        .yesNoUnknown(),
            )

            DetailRow(
                label = "Protocol",
                value =
                    snapshot.agent
                        ?.protocol
                        ?.toString()
                        ?: "Unknown",
            )

            DetailRow(
                label = "Process ID",
                value =
                    snapshot.agent
                        ?.pid
                        ?.toString()
                        ?: "Unknown",
            )

            DetailRow(
                label = "User ID",
                value =
                    snapshot.agent
                        ?.uid
                        ?.toString()
                        ?: "Unknown",
            )
        }

        DashboardSection(
            title = "Services",
        ) {
            if (snapshot.services.isEmpty()) {
                Text(
                    text =
                        "No service information was returned.",
                )
            } else {
                snapshot.services
                    .forEachIndexed {
                            index,
                            service,
                        ->
                        ServiceStatusRow(
                            service = service,
                        )

                        if (
                            index <
                            snapshot.services
                                .lastIndex
                        ) {
                            HorizontalDivider()
                        }
                    }
            }
        }

        DashboardSection(
            title = "Request Details",
        ) {
            DetailRow(
                label = "Request ID",
                value =
                    snapshot.requestId
                        ?: "Unknown",
            )

            DetailRow(
                label = "Envelope protocol",
                value =
                    snapshot.protocol
                        ?.toString()
                        ?: "Unknown",
            )
        }

        RawResponseSection(
            responseText =
                snapshot.rawJson,
        )
    }
}

@Composable
private fun DashboardSection(
    title: String,
    content: @Composable () -> Unit,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors =
            CardDefaults.cardColors(
                containerColor =
                    MaterialTheme.colorScheme
                        .surfaceVariant
                        .copy(alpha = 0.55f),
            ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement =
                Arrangement.spacedBy(10.dp),
        ) {
            Text(
                text = title,
                style =
                    MaterialTheme.typography
                        .titleMedium,
                fontWeight = FontWeight.Bold,
            )

            content()
        }
    }
}

@Composable
private fun DetailRow(
    label: String,
    value: String,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement =
            Arrangement.spacedBy(12.dp),
        verticalAlignment =
            Alignment.Top,
    ) {
        Text(
            modifier = Modifier.weight(1f),
            text = label,
            color =
                MaterialTheme.colorScheme
                    .onSurfaceVariant,
        )

        Text(
            modifier = Modifier.weight(1f),
            text = value,
            fontWeight = FontWeight.Medium,
        )
    }
}

@Composable
private fun ServiceStatusRow(
    service: RecoveryServiceSnapshot,
) {
    val displayName =
        service.name
            .removePrefix("ai-camera-")
            .removeSuffix(".service")
            .replace('-', ' ')
            .replaceFirstChar {
                it.uppercase()
            }

    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement =
            Arrangement.spacedBy(4.dp),
    ) {
        Text(
            text = displayName,
            fontWeight = FontWeight.Medium,
        )

        Text(
            text =
                listOfNotNull(
                    service.active,
                    service.enabled,
                    service.sub,
                ).joinToString(" · ")
                    .ifBlank {
                        "State unavailable"
                    },
            style =
                MaterialTheme.typography.bodySmall,
            color =
                MaterialTheme.colorScheme
                    .onSurfaceVariant,
        )
    }
}

@Composable
private fun RawResponseSection(
    responseText: String,
    initiallyExpanded: Boolean = false,
) {
    var expanded by
        remember(responseText) {
            mutableStateOf(
                initiallyExpanded
            )
        }

    Column(
        modifier = Modifier.fillMaxWidth(),
    ) {
        TextButton(
            onClick = {
                expanded = !expanded
            },
        ) {
            Text(
                if (expanded) {
                    "Hide Raw Response"
                } else {
                    "Show Raw Response"
                }
            )
        }

        if (expanded) {
            Text(
                text = responseText,
                style =
                    MaterialTheme.typography
                        .bodySmall,
                fontFamily =
                    FontFamily.Monospace,
            )
        }
    }
}

private fun Boolean?.yesNoUnknown(): String {
    return when (this) {
        true -> "Yes"
        false -> "No"
        null -> "Unknown"
    }
}

private fun formatUptime(
    seconds: Double?,
): String {
    if (seconds == null) {
        return "Unknown"
    }

    var remaining =
        seconds.toLong().coerceAtLeast(0)

    val days = remaining / 86_400
    remaining %= 86_400

    val hours = remaining / 3_600
    remaining %= 3_600

    val minutes = remaining / 60

    val parts =
        mutableListOf<String>()

    if (days > 0) {
        parts += "${days}d"
    }

    if (hours > 0 || days > 0) {
        parts += "${hours}h"
    }

    parts += "${minutes}m"

    return parts.joinToString(" ")
}

private fun JSONObject.stringOrNull(
    key: String,
): String? {
    return if (has(key) && !isNull(key)) {
        getString(key)
    } else {
        null
    }
}

private fun JSONObject.booleanOrNull(
    key: String,
): Boolean? {
    return if (has(key) && !isNull(key)) {
        getBoolean(key)
    } else {
        null
    }
}

private fun JSONObject.intOrNull(
    key: String,
): Int? {
    return if (has(key) && !isNull(key)) {
        getInt(key)
    } else {
        null
    }
}

private fun JSONObject.doubleOrNull(
    key: String,
): Double? {
    return if (has(key) && !isNull(key)) {
        getDouble(key)
    } else {
        null
    }
}
