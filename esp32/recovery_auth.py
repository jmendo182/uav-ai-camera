"""Authentication primitives for the AI Camera BLE gateway."""

try:
    import hashlib
except ImportError:
    import uhashlib as hashlib


KEY_BYTES = 32
HEADER_BYTES = 4
CHALLENGE_BYTES = 8
TAG_BYTES = 8

SHA256_BLOCK_BYTES = 64

AUTH_DOMAIN = b"AI-CAMERA-BLE-AUTH-V1\x00"


def _sha256(data):
    digest = hashlib.sha256()
    digest.update(data)
    return digest.digest()


def hmac_sha256(key, message):
    """Return an RFC 2104 HMAC-SHA256 digest."""

    key = bytes(key)
    message = bytes(message)

    if len(key) > SHA256_BLOCK_BYTES:
        key = _sha256(key)

    if len(key) < SHA256_BLOCK_BYTES:
        key += b"\x00" * (
            SHA256_BLOCK_BYTES - len(key)
        )

    inner_pad = bytes(
        value ^ 0x36
        for value in key
    )
    outer_pad = bytes(
        value ^ 0x5C
        for value in key
    )

    inner = hashlib.sha256()
    inner.update(inner_pad)
    inner.update(message)

    outer = hashlib.sha256()
    outer.update(outer_pad)
    outer.update(inner.digest())

    return outer.digest()


def build_auth_tag(key, header, challenge):
    """Build the fixed-width BLE request authentication tag."""

    key = bytes(key)
    header = bytes(header)
    challenge = bytes(challenge)

    if len(key) != KEY_BYTES:
        raise ValueError("invalid_key_length")

    if len(header) != HEADER_BYTES:
        raise ValueError("invalid_header_length")

    if len(challenge) != CHALLENGE_BYTES:
        raise ValueError("invalid_challenge_length")

    digest = hmac_sha256(
        key,
        AUTH_DOMAIN + header + challenge,
    )

    return digest[:TAG_BYTES]


def constant_time_equal(left, right):
    """Compare equal-length byte strings without early exit."""

    left = bytes(left)
    right = bytes(right)

    if len(left) != len(right):
        return False

    difference = 0

    for left_byte, right_byte in zip(left, right):
        difference |= left_byte ^ right_byte

    return difference == 0


def load_key(path="recovery.key"):
    """Load and validate a raw 32-byte recovery key."""

    with open(path, "rb") as key_file:
        key = key_file.read()

    if len(key) != KEY_BYTES:
        raise ValueError("invalid_key_length")

    return key
