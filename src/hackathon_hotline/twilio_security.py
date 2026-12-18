from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Mapping


def compute_twilio_signature(url: str, params: Mapping[str, str], auth_token: str) -> str:
    """Compute Twilio X-Twilio-Signature (HMAC-SHA1 over URL + sorted form params)."""
    data = url
    for key in sorted(params.keys()):
        data += f"{key}{params[key]}"
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def validate_twilio_signature(
    url: str,
    params: Mapping[str, str],
    signature: str | None,
    auth_token: str,
) -> bool:
    if not signature or not auth_token:
        return False
    expected = compute_twilio_signature(url, params, auth_token)
    return hmac.compare_digest(expected, signature.strip())
