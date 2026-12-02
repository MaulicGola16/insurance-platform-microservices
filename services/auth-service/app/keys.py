"""Generate an RSA-2048 key pair for local JWT signing.

Usage: python -m app.keys [outDir]   (default ./keys — git-ignored). Never commit the output.
"""

import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization

from app.core.keys import generate_private_pem


def main(argv: list[str]) -> int:
    out_dir = Path(argv[1] if len(argv) > 1 else "keys").resolve()
    private_path = out_dir / "dev-private.pem"
    if private_path.exists():
        print(f"Key already exists at {private_path} — leaving it unchanged.")
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    pem = generate_private_pem()
    private_path.write_bytes(pem)
    os.chmod(private_path, 0o600)
    key = serialization.load_pem_private_key(pem, password=None)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    (out_dir / "dev-public.pem").write_bytes(public)
    print(f"Wrote {private_path} and dev-public.pem")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
