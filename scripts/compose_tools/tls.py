import ipaddress
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .secrets import private_bytes, save_private


def ensure_certificates(directory: Path) -> None:
    names = ("ca.crt", "ca.key", "backend.crt", "backend.key", "localhost.crt", "localhost.key")
    exists = [(directory / name).exists() for name in names]
    if all(exists):
        return
    if any(exists):
        raise SystemExit("Неполный комплект TLS. Существующие ключи автоматически не заменяются.")
    now = datetime.now(UTC)
    authority_key = ec.generate_private_key(ec.SECP256R1())
    authority_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MobaChess Local CA")])
    authority = (
        x509.CertificateBuilder()
        .subject_name(authority_name)
        .issuer_name(authority_name)
        .public_key(authority_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False),
            critical=True,
        )
        .sign(authority_key, hashes.SHA256())
    )
    save_private(directory / "ca.key", private_bytes(authority_key))
    save_private(directory / "ca.crt", authority.public_bytes(serialization.Encoding.PEM))
    for name, hosts in (("backend", ("backend", "localhost")), ("localhost", ("localhost",))):
        key = ec.generate_private_key(ec.SECP256R1())
        alternative = [x509.DNSName(host) for host in hosts]
        if name == "localhost":
            alternative += [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
        leaf = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])]))
            .issuer_name(authority_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName(alternative), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(authority_key, hashes.SHA256())
        )
        save_private(directory / f"{name}.key", private_bytes(key))
        save_private(directory / f"{name}.crt", leaf.public_bytes(serialization.Encoding.PEM))


def ensure_client_truststore(java_home: Path, ca_file: Path, truststore: Path) -> None:
    keytool = java_home / "bin" / ("keytool.exe" if os.name == "nt" else "keytool")
    if not truststore.exists():
        subprocess.run(
            [
                str(keytool),
                "-importcert",
                "-noprompt",
                "-alias",
                "mobachess-local-ca",
                "-file",
                str(ca_file),
                "-keystore",
                str(truststore),
                "-storetype",
                "PKCS12",
                "-storepass",
                "changeit",
            ],
            check=True,
            capture_output=True,
        )
