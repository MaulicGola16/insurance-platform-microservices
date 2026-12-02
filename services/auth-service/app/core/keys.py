"""RS256 signing key material + public JWK published at /.well-known/jwks.json."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm


@dataclass(frozen=True)
class KeyMaterial:
    private_key: rsa.RSAPrivateKey
    kid: str
    public_jwk: dict[str, Any] = field(default_factory=dict)

    @property
    def public_key(self) -> rsa.RSAPublicKey:
        return self.private_key.public_key()

    @staticmethod
    def from_pem(pem: bytes | str, kid: str) -> "KeyMaterial":
        data = pem.encode() if isinstance(pem, str) else pem
        key = serialization.load_pem_private_key(data, password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError("JWT signing key must be an RSA private key")
        jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
        jwk |= {"kid": kid, "alg": "RS256", "use": "sig"}
        return KeyMaterial(private_key=key, kid=kid, public_jwk=jwk)

    @staticmethod
    def from_file(path: str, kid: str) -> "KeyMaterial":
        try:
            pem = Path(path).read_bytes()
        except OSError as e:
            raise RuntimeError(
                f"Cannot read JWT private key at JWT_PRIVATE_KEY_PATH ({path}). "
                'Run "python -m app.keys ./keys" locally.'
            ) from e
        return KeyMaterial.from_pem(pem, kid)


def generate_private_pem() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
