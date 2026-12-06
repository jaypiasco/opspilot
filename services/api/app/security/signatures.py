import hashlib
import hmac
import time


def verify_slack_signature(
    signing_secret: str,
    timestamp: str,
    raw_body: bytes,
    signature: str,
    max_age_seconds: int = 300,
) -> bool:
    """Verify Slack Events API HMAC-SHA256 signature with replay-attack window."""
    if not signing_secret or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False

    if abs(time.time() - ts) > max_age_seconds:
        return False

    basestring = f"v0:{timestamp}:".encode("utf-8") + raw_body
    expected = "v0=" + hmac.new(
        signing_secret.encode("utf-8"),
        basestring,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_telegram_secret(expected_secret: str, header_token: str | None) -> bool:
    if not expected_secret or not header_token:
        return False
    return hmac.compare_digest(expected_secret, header_token)


def verify_hmac_signature(secret: str, raw_body: bytes, signature: str | None) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature.removeprefix("sha256=")
    return hmac.compare_digest(expected, provided)
