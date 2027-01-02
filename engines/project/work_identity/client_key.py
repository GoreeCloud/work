# SPDX-License-Identifier: AGPL-3.0-only
"""Work's own key for signing in to Identity. Identity holds only the public half, so no shared secret exists."""
import json
import os
import stat
import time
from base64 import urlsafe_b64encode
from hashlib import sha256
from secrets import token_urlsafe

import jwt
from authlib.common.urls import add_params_to_qs
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (Encoding, NoEncryption, PrivateFormat,
                                                          load_pem_private_key)
from jwt.algorithms import ECAlgorithm

ASSERTION = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
SECONDS = 50  # Identity refuses a proof that is good for more than a minute.
LONGEST = 4096


class UnusableKey(Exception):
    """The key file is missing, damaged, of another kind, or open to other accounts. Never holds key material."""


def load(path):
    """Read a P-256 key that only its owner can read."""
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as file:
            kind = os.fstat(file.fileno())
            if not stat.S_ISREG(kind.st_mode) or kind.st_mode & 0o077 or kind.st_size > LONGEST:
                raise UnusableKey("The key file must be a file that only its owner can read")
            key = load_pem_private_key(file.read(), None)
    except (OSError, ValueError, TypeError):
        raise UnusableKey("The key file cannot be used") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise UnusableKey("The key must be a P-256 key")
    return key


def _public(key):
    public = {name: value for name, value in ECAlgorithm.to_jwk(key.public_key(), as_dict=True).items() if name in ("kty", "crv", "x", "y")}
    # RFC 7638: the name follows from the key, so it cannot name another one.
    named = json.dumps(public, separators=(",", ":"), sort_keys=True).encode()
    return {**public, "kid": urlsafe_b64encode(sha256(named).digest()).decode().rstrip("="), "alg": "ES256", "use": "sig"}


def public_keys(key):
    """What to register with Identity."""
    return {"keys": [_public(key)]}


def create(path):
    """Make a key in a new file and return its public half. Never replaces a file."""
    key = ec.generate_private_key(ec.SECP256R1())
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    return public_keys(key)


def proof(key, client_id, issuer):
    """One signed statement that works once, only at this issuer, for less than a minute."""
    now = int(time.time())
    return jwt.encode({"iss": client_id, "sub": client_id, "aud": issuer, "jti": token_urlsafe(24), "iat": now, "exp": now + SECONDS},
                      key, algorithm="ES256", headers={"kid": _public(key)["kid"]})


def signer(path, issuer):
    """Signs in at the token endpoint. Reads the key each time, so a replaced key needs no restart."""
    def sign_in(client, method, uri, headers, body):
        body = add_params_to_qs(body or "", [("client_id", client.client_id), ("client_assertion_type", ASSERTION),
                                             ("client_assertion", proof(load(path), client.client_id, issuer))])
        if "Content-Length" in headers:
            headers["Content-Length"] = str(len(body))
        return uri, headers, body
    return sign_in
