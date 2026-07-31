package com.jmendo182.aicamerarecovery

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.json.JSONObject

internal data class RecoveryCommandSnapshot(
    val accepted: Boolean?,
    val state: String?,
    val error: String?,
    val mode: String?,
    val requestId: String?,
    val source: String?,
    val action: String?,
    val service: String?,
    val dispatch: String?,
    val cooldownSeconds: Int?,
    val rawJson: String,
)

internal object RecoveryCommandParser {
    fun parse(
        rawJson: String,
    ): RecoveryCommandSnapshot {
        val root = JSONObject(rawJson)
        val result =
            root.optJSONObject("result")

        return RecoveryCommandSnapshot(
            accepted =
                root.booleanOrNull(
                    "accepted"
                ),
            state =
                root.stringOrNull(
                    "state"
                ),
            error =
                root.stringOrNull(
                    "error"
                ),
            mode =
                root.stringOrNull(
                    "mode"
                )
                    ?: result?.stringOrNull(
                        "mode"
                    ),
            requestId =
                root.stringOrNull(
                    "request_id"
                ),
            source =
                root.stringOrNull(
                    "source"
                ),
            action =
                result?.stringOrNull(
                    "action"
                ),
            service =
                result?.stringOrNull(
                    "service"
                ),
            dispatch =
                result?.stringOrNull(
                    "dispatch"
                ),
            cooldownSeconds =
                result?.intOrNull(
                    "cooldown_seconds"
                ),
            rawJson = rawJson,
        )
    }
}

@Composable
internal fun RecoveryCommandResult(
    responseText: String?,
) {
    if (responseText == null) {
        return
    }

    val parsed =
        remember(responseText) {
            runCatching {
                RecoveryCommandParser.parse(
                    responseText
                )
            }
        }

    val snapshot = parsed.getOrNull()

    if (snapshot == null) {
        Text(
            text =
                "The command response could not be parsed.",
            color =
                MaterialTheme.colorScheme.error,
        )

        CommandRawResponse(
            responseText
        )

        return
    }

    val accepted =
        snapshot.accepted == true

    Card(
        modifier = Modifier.fillMaxWidth(),
        colors =
            CardDefaults.cardColors(
                containerColor =
                    if (accepted) {
                        MaterialTheme.colorScheme
                            .tertiaryContainer
                    } else {
                        MaterialTheme.colorScheme
                            .errorContainer
                    },
            ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement =
                Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text =
                    if (accepted) {
                        "Command accepted"
                    } else {
                        "Command rejected"
                    },
                style =
                    MaterialTheme.typography
                        .titleMedium,
                fontWeight =
                    FontWeight.Bold,
            )

            if (!accepted) {
                Text(
                    text =
                        snapshot.error
                            .commandErrorText(),
                )
            }

            CommandDetail(
                label = "State",
                value =
                    snapshot.state
                        ?: "Unknown",
            )

            snapshot.mode?.let { mode ->
                CommandDetail(
                    label = "Boot mode",
                    value = mode,
                )
            }

            snapshot.action?.let { action ->
                CommandDetail(
                    label = "Action",
                    value = action,
                )
            }

            snapshot.service?.let { service ->
                CommandDetail(
                    label = "Service",
                    value = service,
                )
            }

            snapshot.dispatch?.let { dispatch ->
                CommandDetail(
                    label = "Dispatch",
                    value = dispatch,
                )
            }

            snapshot.cooldownSeconds
                ?.let { cooldown ->
                    CommandDetail(
                        label = "Cooldown",
                        value =
                            "$cooldown seconds",
                    )
                }

            CommandDetail(
                label = "Request ID",
                value =
                    snapshot.requestId
                        ?: "Unknown",
            )

            CommandDetail(
                label = "Source",
                value =
                    snapshot.source
                        ?: "Unknown",
            )
        }
    }

    CommandRawResponse(
        snapshot.rawJson
    )
}

@Composable
private fun CommandDetail(
    label: String,
    value: String,
) {
    Column(
        verticalArrangement =
            Arrangement.spacedBy(2.dp),
    ) {
        Text(
            text = label,
            style =
                MaterialTheme.typography
                    .labelMedium,
        )

        Text(
            text = value,
            fontWeight =
                FontWeight.Medium,
        )
    }
}

@Composable
private fun CommandRawResponse(
    responseText: String,
) {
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

private fun String?.commandErrorText(): String {
    return when (this) {
        "field_mode_required" ->
            "The command is available only while the camera is running in field mode."

        "restart_cooldown" ->
            "A restart was requested recently. Wait for the command cooldown."

        "command_helper_unavailable" ->
            "The privileged command helper is unavailable."

        "restart_dispatch_failed" ->
            "The surveillance restart could not be dispatched."

        null ->
            "The command was rejected without an error description."

        else ->
            replace(
                '_',
                ' ',
            ).replaceFirstChar {
                it.uppercase()
            }
    }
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