package com.jmendo182.aicamerarecovery

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ExampleInstrumentedTest {
    private val keyStore =
        RecoveryKeyStore(TEST_KEY_ALIAS)

    @Before
    fun cleanBeforeTest() {
        keyStore.deleteKey()
    }

    @After
    fun cleanAfterTest() {
        keyStore.deleteKey()
    }

    @Test
    fun recoveryKeyCanBeImportedUsedAndDeleted() {
        assertFalse(keyStore.hasKey())

        keyStore.enrollHexKey(TEST_KEY_HEX)

        assertTrue(keyStore.hasKey())

        val actualHmac =
            keyStore.calculateHmac(
                TEST_MESSAGE.toByteArray(
                    Charsets.UTF_8
                )
            )

        val actualHmacHex =
            actualHmac.joinToString(
                separator = "",
            ) { byte ->
                (byte.toInt() and 0xff)
                    .toString(16)
                    .padStart(2, '0')
            }

        assertEquals(
            EXPECTED_HMAC_HEX,
            actualHmacHex,
        )

        keyStore.deleteKey()

        assertFalse(keyStore.hasKey())
    }

    companion object {
        private const val TEST_KEY_ALIAS =
            "ai_camera_ble_recovery_hmac_test"

        private const val TEST_KEY_HEX =
            "000102030405060708090a0b0c0d0e0f" +
                    "101112131415161718191a1b1c1d1e1f"

        private const val TEST_MESSAGE =
            "AI Camera Recovery Keystore Self Test"

        private const val EXPECTED_HMAC_HEX =
            "b885c1f125eafbaa486e99b4ba4f320d" +
                    "ada443462dbd0b8ae28709587f38724a"
    }
}