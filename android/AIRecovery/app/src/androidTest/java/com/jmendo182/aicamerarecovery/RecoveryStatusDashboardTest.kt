package com.jmendo182.aicamerarecovery

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class RecoveryStatusDashboardTest {
    @Test
    fun recoveryResponseIsParsedForDashboard() {
        val snapshot =
            RecoveryStatusParser.parse(
                SAMPLE_RESPONSE
            )

        assertTrue(
            snapshot.accepted == true
        )

        assertEquals(
            "completed",
            snapshot.state,
        )

        assertEquals(
            "raspberrypi",
            snapshot.hostname,
        )

        assertEquals(
            "maintenance",
            snapshot.mode,
        )

        assertTrue(
            snapshot.agent?.readOnly == true
        )

        assertEquals(
            1,
            snapshot.agent?.protocol,
        )

        assertFalse(
            snapshot.power
                ?.activeUndervoltage
                ?: true
        )

        assertEquals(
            2,
            snapshot.services.size,
        )

        assertEquals(
            "active",
            snapshot.services
                .first {
                    it.name ==
                        "ai-camera-mode-select.service"
                }
                .active,
        )
    }

    companion object {
        private val SAMPLE_RESPONSE =
            """
            {
              "state": "completed",
              "accepted": true,
              "result": {
                "agent": {
                  "pid": 738,
                  "read_only": true,
                  "uid": 1000,
                  "protocol": 1
                },
                "uptime_seconds": 6659.1,
                "power": {
                  "available": true,
                  "raw": "throttled=0x0",
                  "active_undervoltage": false,
                  "undervoltage_has_occurred": false,
                  "active_throttling": false,
                  "throttling_has_occurred": false,
                  "active_frequency_capped": false,
                  "frequency_capping_has_occurred": false
                },
                "mode": "maintenance",
                "hostname": "raspberrypi",
                "services": {
                  "ai-camera-parking.service": {
                    "enabled": "disabled",
                    "active": "inactive",
                    "sub": "dead",
                    "load": "loaded"
                  },
                  "ai-camera-mode-select.service": {
                    "enabled": "enabled",
                    "active": "active",
                    "sub": "exited",
                    "load": "loaded"
                  }
                }
              },
              "request_id": "ble-1-test",
              "protocol": 1
            }
            """.trimIndent()
    }
}
