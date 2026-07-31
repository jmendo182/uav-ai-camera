package com.jmendo182.aicamerarecovery

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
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
    val controlModel: String?,
    val allowedActions: List<String>,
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
        val agentObject = result?.optJSONObject("agent")
        val powerObject = result?.optJSONObject("power")
        val servicesObject = result?.optJSONObject("services")

        val agent =
            agentObject?.let { value ->
                RecoveryAgentSnapshot(
                    pid = value.intOrNull("pid"),
                    uid = value.intOrNull("uid"),
                    protocol =
                        value.intOrNull("protocol"),
                    readOnly =
                        value.booleanOrNull(
                            "read_only"
                        ),
                    controlModel =
                        value.stringOrNull(
                            "control_model"
                        ),
                    allowedActions =
                        value.stringList(
                            "allowed_actions"
                        ),
                )
            }

        val power =
            powerObject?.let { value ->
                RecoveryPowerSnapshot(
                    available =
                        value.booleanOrNull(
                            "available"
                        ),
                    raw =
                        value.stringOrNull("raw"),
                    activeUndervoltage =
                        value.booleanOrNull(
                            "active_undervoltage"
                        ),
                    undervoltageHasOccurred =
                        value.booleanOrNull(
                            "undervoltage_has_occurred"
                        ),
                    activeThrottling =
                        value.booleanOrNull(
                            "active_throttling"
                        ),
                    throttlingHasOccurred =
                        value.booleanOrNull(
                            "throttling_has_occurred"
                        ),
                    activeFrequencyCapped =
                        value.booleanOrNull(
                            "active_frequency_capped"
                        ),
                    frequencyCappingHasOccurred =
                        value.booleanOrNull(
                            "frequency_capping_has_occurred"
                        ),
                )
            }

        val services =
            mutableListOf<RecoveryServiceSnapshot>()

        if (servicesObject != null) {
            val names = mutableListOf<String>()
            val keys = servicesObject.keys()

            while (keys.hasNext()) {
                names += keys.next()
            }

            names.sorted().forEach { name ->
                val value =
                    servicesObject.optJSONObject(name)

                services +=
                    RecoveryServiceSnapshot(
                        name = name,
                        enabled =
                            value?.stringOrNull(
                                "enabled"
                            ),
                        active =
                            value?.stringOrNull(
                                "active"
                            ),
                        sub =
                            value?.stringOrNull(
                                "sub"
                            ),
                        load =
                            value?.stringOrNull(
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

private enum class IndicatorTone {
    POSITIVE,
    WARNING,
    NEGATIVE,
    NEUTRAL,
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
        StatusPill(
            text = "Response format error",
            tone = IndicatorTone.NEGATIVE,
        )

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

    val hasActivePowerProblem =
        snapshot.power?.let { power ->
            power.available == false ||
                power.activeUndervoltage == true ||
                power.activeThrottling == true ||
                power.activeFrequencyCapped == true
        }

    val hasHistoricalPowerEvent =
        snapshot.power?.let { power ->
            power.undervoltageHasOccurred == true ||
                power.throttlingHasOccurred == true ||
                power.frequencyCappingHasOccurred == true
        }

    val powerStatus =
        when {
            snapshot.power == null ->
                "Unavailable"

            hasActivePowerProblem == true ->
                "Attention required"

            hasHistoricalPowerEvent == true ->
                "Healthy now · past event"

            else ->
                "Healthy"
        }

    val powerTone =
        when {
            snapshot.power == null ->
                IndicatorTone.NEUTRAL

            hasActivePowerProblem == true ->
                IndicatorTone.NEGATIVE

            hasHistoricalPowerEvent == true ->
                IndicatorTone.WARNING

            else ->
                IndicatorTone.POSITIVE
        }

    Column(
        verticalArrangement =
            Arrangement.spacedBy(12.dp),
    ) {
        DashboardSection(
            title = "System",
        ) {
            StatusLine(
                label = "Authentication",
                value =
                    when (snapshot.accepted) {
                        true -> "Authenticated"
                        false -> "Rejected"
                        null -> "Unknown"
                    },
                tone =
                    when (snapshot.accepted) {
                        true ->
                            IndicatorTone.POSITIVE

                        false ->
                            IndicatorTone.NEGATIVE

                        null ->
                            IndicatorTone.NEUTRAL
                    },
            )

            AdaptiveDetailRow(
                label = "State",
                value =
                    snapshot.state
                        .displayValue(),
            )

            AdaptiveDetailRow(
                label = "Hostname",
                value =
                    snapshot.hostname
                        ?: "Unknown",
            )

            AdaptiveDetailRow(
                label = "Boot mode",
                value =
                    snapshot.mode
                        .displayValue(),
            )

            AdaptiveDetailRow(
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
            StatusLine(
                label = "Status",
                value = powerStatus,
                tone = powerTone,
            )

            AdaptiveDetailRow(
                label = "Active undervoltage",
                value =
                    snapshot.power
                        ?.activeUndervoltage
                        .yesNoUnknown(),
            )

            AdaptiveDetailRow(
                label = "Active throttling",
                value =
                    snapshot.power
                        ?.activeThrottling
                        .yesNoUnknown(),
            )

            AdaptiveDetailRow(
                label = "Frequency capped",
                value =
                    snapshot.power
                        ?.activeFrequencyCapped
                        .yesNoUnknown(),
            )

            AdaptiveDetailRow(
                label = "Past undervoltage",
                value =
                    snapshot.power
                        ?.undervoltageHasOccurred
                        .yesNoUnknown(),
            )

            AdaptiveDetailRow(
                label = "Past throttling",
                value =
                    snapshot.power
                        ?.throttlingHasOccurred
                        .yesNoUnknown(),
            )

            AdaptiveDetailRow(
                label = "Past frequency cap",
                value =
                    snapshot.power
                        ?.frequencyCappingHasOccurred
                        .yesNoUnknown(),
            )

            snapshot.power?.raw?.let { raw ->
                AdaptiveDetailRow(
                    label = "Firmware value",
                    value = raw,
                )
            }
        }

        DashboardSection(
            title = "Recovery Agent",
        ) {
            StatusLine(
                label = "Access",
                value =
                    when {
                        snapshot.agent
                            ?.controlModel ==
                            "allowlisted" ->
                            "Allowlisted control"

                        snapshot.agent
                            ?.readOnly == true ->
                            "Read-only"

                        snapshot.agent
                            ?.readOnly == false ->
                            "Writable"

                        else ->
                            "Unknown"
                    },
                tone =
                    when {
                        snapshot.agent
                            ?.controlModel ==
                            "allowlisted" ->
                            IndicatorTone.POSITIVE

                        snapshot.agent
                            ?.readOnly == true ->
                            IndicatorTone.POSITIVE

                        snapshot.agent
                            ?.readOnly == false ->
                            IndicatorTone.WARNING

                        else ->
                            IndicatorTone.NEUTRAL
                    },
            )

            AdaptiveDetailRow(
                label = "Allowed actions",
                value =
                    snapshot.agent
                        ?.allowedActions
                        ?.joinToString()
                        ?.ifBlank {
                            "None reported"
                        }
                        ?: "Unknown",
            )
            AdaptiveDetailRow(
                label = "Protocol",
                value =
                    snapshot.agent
                        ?.protocol
                        ?.toString()
                        ?: "Unknown",
            )

            AdaptiveDetailRow(
                label = "Process ID",
                value =
                    snapshot.agent
                        ?.pid
                        ?.toString()
                        ?: "Unknown",
            )

            AdaptiveDetailRow(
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
                            snapshot.services.lastIndex
                        ) {
                            HorizontalDivider()
                        }
                    }
            }
        }

        DashboardSection(
            title = "Request Details",
        ) {
            AdaptiveDetailRow(
                label = "Request ID",
                value =
                    snapshot.requestId
                        ?: "Unknown",
            )

            AdaptiveDetailRow(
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
                        .copy(alpha = 0.62f),
            ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement =
                Arrangement.spacedBy(12.dp),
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
private fun AdaptiveDetailRow(
    label: String,
    value: String,
) {
    BoxWithConstraints(
        modifier = Modifier.fillMaxWidth(),
    ) {
        if (maxWidth < 330.dp) {
            Column(
                modifier =
                    Modifier.fillMaxWidth(),
                verticalArrangement =
                    Arrangement.spacedBy(3.dp),
            ) {
                Text(
                    text = label,
                    style =
                        MaterialTheme.typography
                            .bodySmall,
                    color =
                        MaterialTheme.colorScheme
                            .onSurfaceVariant,
                )

                Text(
                    text = value,
                    fontWeight =
                        FontWeight.Medium,
                )
            }
        } else {
            Row(
                modifier =
                    Modifier.fillMaxWidth(),
                horizontalArrangement =
                    Arrangement.spacedBy(16.dp),
                verticalAlignment =
                    Alignment.Top,
            ) {
                Text(
                    modifier =
                        Modifier.weight(1f),
                    text = label,
                    color =
                        MaterialTheme.colorScheme
                            .onSurfaceVariant,
                )

                Text(
                    modifier =
                        Modifier.weight(1f),
                    text = value,
                    fontWeight =
                        FontWeight.Medium,
                )
            }
        }
    }
}

@Composable
private fun StatusLine(
    label: String,
    value: String,
    tone: IndicatorTone,
) {
    BoxWithConstraints(
        modifier = Modifier.fillMaxWidth(),
    ) {
        if (maxWidth < 330.dp) {
            Column(
                verticalArrangement =
                    Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = label,
                    color =
                        MaterialTheme.colorScheme
                            .onSurfaceVariant,
                )

                StatusPill(
                    text = value,
                    tone = tone,
                )
            }
        } else {
            Row(
                modifier =
                    Modifier.fillMaxWidth(),
                horizontalArrangement =
                    Arrangement.SpaceBetween,
                verticalAlignment =
                    Alignment.CenterVertically,
            ) {
                Text(
                    text = label,
                    color =
                        MaterialTheme.colorScheme
                            .onSurfaceVariant,
                )

                StatusPill(
                    text = value,
                    tone = tone,
                )
            }
        }
    }
}

@Composable
private fun StatusPill(
    text: String,
    tone: IndicatorTone,
) {
    val containerColor =
        when (tone) {
            IndicatorTone.POSITIVE ->
                MaterialTheme.colorScheme
                    .tertiaryContainer

            IndicatorTone.WARNING ->
                MaterialTheme.colorScheme
                    .secondaryContainer

            IndicatorTone.NEGATIVE ->
                MaterialTheme.colorScheme
                    .errorContainer

            IndicatorTone.NEUTRAL ->
                MaterialTheme.colorScheme
                    .surfaceVariant
        }

    val contentColor =
        when (tone) {
            IndicatorTone.POSITIVE ->
                MaterialTheme.colorScheme
                    .onTertiaryContainer

            IndicatorTone.WARNING ->
                MaterialTheme.colorScheme
                    .onSecondaryContainer

            IndicatorTone.NEGATIVE ->
                MaterialTheme.colorScheme
                    .onErrorContainer

            IndicatorTone.NEUTRAL ->
                MaterialTheme.colorScheme
                    .onSurfaceVariant
        }

    Surface(
        color = containerColor,
        contentColor = contentColor,
        shape =
            MaterialTheme.shapes.large,
    ) {
        Text(
            modifier =
                Modifier.padding(
                    horizontal = 12.dp,
                    vertical = 6.dp,
                ),
            text = text,
            style =
                MaterialTheme.typography
                    .labelLarge,
            fontWeight = FontWeight.SemiBold,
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

    val activeText =
        service.active
            ?.replaceFirstChar {
                it.uppercase()
            }
            ?: "Unknown"

    val tone =
        when (service.active) {
            "active" ->
                IndicatorTone.POSITIVE

            "failed" ->
                IndicatorTone.NEGATIVE

            "activating",
            "deactivating" ->
                IndicatorTone.WARNING

            else ->
                IndicatorTone.NEUTRAL
        }

    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement =
            Arrangement.spacedBy(7.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement =
                Arrangement.spacedBy(12.dp),
            verticalAlignment =
                Alignment.CenterVertically,
        ) {
            Text(
                modifier = Modifier.weight(1f),
                text = displayName,
                fontWeight = FontWeight.Medium,
            )

            StatusPill(
                text = activeText,
                tone = tone,
            )
        }

        Text(
            text =
                listOfNotNull(
                    service.enabled,
                    service.sub,
                    service.load,
                ).joinToString(" · ")
                    .ifBlank {
                        "Service details unavailable"
                    },
            style =
                MaterialTheme.typography
                    .bodySmall,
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
            Card(
                modifier =
                    Modifier.fillMaxWidth(),
            ) {
                Text(
                    modifier =
                        Modifier.padding(12.dp),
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
}

private fun Boolean?.yesNoUnknown(): String {
    return when (this) {
        true -> "Yes"
        false -> "No"
        null -> "Unknown"
    }
}

private fun String?.displayValue(): String {
    return this
        ?.replaceFirstChar {
            it.uppercase()
        }
        ?: "Unknown"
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

    if (
        days == 0L &&
        hours == 0L &&
        minutes == 0L
    ) {
        return "<1m"
    }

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

private fun JSONObject.stringList(
    key: String,
): List<String> {
    val values = optJSONArray(key)
        ?: return emptyList()

    return buildList {
        for (index in 0 until values.length()) {
            val value =
                values.optString(
                    index,
                    "",
                )

            if (value.isNotBlank()) {
                add(value)
            }
        }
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
