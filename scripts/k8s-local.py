#!/usr/bin/env python3
"""Docker Desktop-only MongoDB/Search lab. Never deletes workloads or PVCs."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from urllib.parse import quote, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = "docker-desktop"
NAMESPACE = "vllm-memory-lab"
RELEASE = "vllm-mongodb-operator"
CHART_VERSION = "1.12.0"
CACHE = ROOT / ".cache" / "kubernetes"
PRIVATE = CACHE / "credentials"
MANIFESTS = ROOT / "k8s" / "local"
KUBECTL = ["kubectl", "--context", CONTEXT, "--namespace", NAMESPACE]


def run(args: list[str], *, capture: bool = False, payload: str | None = None):
    return subprocess.run(args, check=True, text=True, input=payload,
                          stdout=subprocess.PIPE if capture else None)


def get_json(args: list[str]):
    return json.loads(run(args, capture=True).stdout)


def check_cluster() -> None:
    if not shutil.which("kubectl"):
        raise RuntimeError("Install kubectl first: brew install kubectl")
    config = get_json(["kubectl", "--context", CONTEXT, "config", "view", "--minify", "-o", "json"])
    endpoint = urlparse(config["clusters"][0]["cluster"]["server"])
    if endpoint.hostname not in {"127.0.0.1", "localhost", "kubernetes.docker.internal"}:
        raise RuntimeError("Refusing a non-local Kubernetes API endpoint")
    run(KUBECTL + ["get", "nodes", "--request-timeout=10s"])


def metadata(name: str) -> dict:
    return {"name": name, "namespace": NAMESPACE,
            "labels": {"app.kubernetes.io/part-of": "vllm-metal-lab"}}


def save_private(path: Path, content: bytes) -> None:
    # Exclusive creation: never silently replace existing passwords or CA keys.
    with path.open("xb") as target:
        os.chmod(path, 0o600)
        target.write(content)


def provision_credentials() -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    expected = ["ca.key", "ca.crt", "mongodb.key", "mongodb.crt",
                "search.key", "search.crt", "passwords.json"]
    existing = [name for name in expected if (PRIVATE / name).exists()]
    if existing:
        if len(existing) != len(expected):
            raise RuntimeError("Incomplete local credentials. Restore them; do not regenerate against existing PVCs.")
        for name in ("ca.crt", "mongodb.crt", "search.crt"):
            cert = x509.load_pem_x509_certificate((PRIVATE / name).read_bytes())
            if cert.not_valid_after_utc < datetime.now(timezone.utc) + timedelta(days=7):
                raise RuntimeError("Lab certificate expires soon. Renew TLS before deployment.")
        print("Reusing existing local CA and credentials.")
        return
    # If credentials were lost, do not rotate passwords underneath an old database.
    resources = get_json(KUBECTL + ["get", "pvc,secrets", "--ignore-not-found", "-o", "json"])
    if resources["items"]:
        raise RuntimeError("Namespace already contains PVCs/secrets, but local credentials are missing. Restore the credentials first.")
    PRIVATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(PRIVATE, 0o700)
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "vllm-memory-lab local CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                         key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .sign(ca_key, hashes.SHA256()))

    def save_key(name, key):
        save_private(PRIVATE / name, key.private_bytes(serialization.Encoding.PEM,
                     serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))

    save_key("ca.key", ca_key)
    save_private(PRIVATE / "ca.crt", ca.public_bytes(serialization.Encoding.PEM))
    for name, service, pod in (("mongodb", "memory-db-svc", "memory-db-0"),
                              ("search", "memory-db-search-0-svc", "memory-db-search-0-0")):
        dns = {service, pod, "localhost"}
        for suffix in (NAMESPACE, f"{NAMESPACE}.svc", f"{NAMESPACE}.svc.cluster.local"):
            dns.update({f"{service}.{suffix}", f"{pod}.{service}.{suffix}", f"*.{service}.{suffix}"})
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, pod)]))
                .issuer_name(ca.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName(
                    [x509.DNSName(value) for value in sorted(dns)] + [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
                .sign(ca_key, hashes.SHA256()))
        save_key(f"{name}.key", key)
        save_private(PRIVATE / f"{name}.crt", cert.public_bytes(serialization.Encoding.PEM))
    save_private(PRIVATE / "passwords.json", json.dumps(
        {key: secrets.token_urlsafe(32) for key in ("admin", "app", "search")}).encode())
    print("Created private local credentials under .cache/kubernetes/credentials (git-ignored).")


def apply_credentials() -> None:
    objects = []
    passwords = json.loads((PRIVATE / "passwords.json").read_text())
    for role, name in (("admin", "memory-db-admin-password"), ("app", "memory-db-app-password"),
                       ("search", "memory-db-search-sync-source-password")):
        objects.append({"apiVersion": "v1", "kind": "Secret", "metadata": metadata(name),
                        "type": "Opaque", "data": {"password": base64.b64encode(passwords[role].encode()).decode()}})
    for file, name in (("mongodb", "memory-db-tls"), ("search", "memory-db-search-tls")):
        data = {key: base64.b64encode((PRIVATE / value).read_bytes()).decode()
                for key, value in {"tls.crt": f"{file}.crt", "tls.key": f"{file}.key", "ca.crt": "ca.crt"}.items()}
        objects.append({"apiVersion": "v1", "kind": "Secret", "metadata": metadata(name), "type": "kubernetes.io/tls", "data": data})
    ca = (PRIVATE / "ca.crt").read_text()
    objects.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": metadata("memory-db-ca"),
                    "data": {key: ca for key in ("ca-pem", "mms-ca.crt", "ca.crt")}})
    # No secret values in command-line arguments, log output or checked-in YAML.
    run(KUBECTL + ["apply", "--server-side", "--field-manager=vllm-local-lab", "-f", "-"],
        payload=json.dumps({"apiVersion": "v1", "kind": "List", "items": objects}))


def up() -> None:
    if not shutil.which("helm"):
        raise RuntimeError("Install Helm first: brew install helm")
    # Do not take over any existing MongoDB operator or its cluster-wide CRDs.
    crds = get_json(KUBECTL + ["get", "crd", "-o", "json"])
    existing_mongo = [item for item in crds["items"] if item["metadata"]["name"].endswith(".mongodb.com")]
    releases = get_json(["helm", "--kube-context", CONTEXT, "list", "-A", "-o", "json"])
    own_release = any(r["name"] == RELEASE and r["namespace"] == NAMESPACE for r in releases)
    if existing_mongo and not own_release:
        raise RuntimeError("Existing MongoDB CRDs detected. Review the existing operator installation before proceeding.")
    storage = get_json(KUBECTL + ["get", "storageclass", "-o", "json"])
    if not any(s["metadata"].get("annotations", {}).get("storageclass.kubernetes.io/is-default-class") == "true" for s in storage["items"]):
        raise RuntimeError("A default StorageClass is required for the lab PVCs.")
    namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE,
                 "labels": {"app.kubernetes.io/part-of": "vllm-metal-lab"}}}
    run(KUBECTL + ["apply", "-f", "-"], payload=json.dumps(namespace))
    provision_credentials()
    apply_credentials()
    run(["helm", "upgrade", "--install", RELEASE, "mongodb-kubernetes",
         "--repo", "https://mongodb.github.io/helm-charts", "--version", CHART_VERSION,
         "--kube-context", CONTEXT, "--namespace", NAMESPACE,
         "-f", str(MANIFESTS / "operator-values.yaml"), "--wait", "--timeout", "10m"])
    run(KUBECTL + ["apply", "-f", str(MANIFESTS / "mongodb.yaml")])
    run(KUBECTL + ["wait", "mongodbcommunity/memory-db", "--for=jsonpath={.status.phase}=Running", "--timeout=15m"])
    run(KUBECTL + ["apply", "-f", str(MANIFESTS / "search.yaml")])
    run(KUBECTL + ["wait", "mongodbsearch/memory-db", "--for=jsonpath={.status.phase}=Running", "--timeout=15m"])
    status()


def status() -> None:
    run(KUBECTL + ["get", "mongodbcommunity,mongodbsearch,pods,pvc,svc"])


def connection_uri(port: int, admin: bool = False) -> str:
    password = json.loads((PRIVATE / "passwords.json").read_text())["admin" if admin else "app"]
    user = "lab-admin" if admin else "vllm"
    query = urlencode({"authSource": "admin", "directConnection": "true", "tls": "true",
                       "tlsCAFile": str(PRIVATE / "ca.crt")})
    return f"mongodb://{user}:{quote(password, safe='')}@127.0.0.1:{port}/?{query}"


def local_app(action: str, port: int, gateway_port: int) -> None:
    env = dict(os.environ, MONGODB_URI=connection_uri(port, admin=action == "test"),
               MONGODB_DATABASE="vllm_memory", GATEWAY_HOST="127.0.0.1", GATEWAY_PORT=str(gateway_port),
               HF_HOME=str(ROOT / ".cache" / "huggingface"), HF_HUB_DISABLE_XET="1")
    python = str(ROOT / ".venv" / "bin" / "python")
    if action == "test":
        env["RUN_MONGODB_VECTOR_TESTS"] = "1"
        args = [python, "-m", "unittest", "tests.test_vector_integration", "-v"]
    else:
        args = [python, "-m", "gateway.run"]
    os.chdir(ROOT)
    os.execve(python, args, env)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "status", "forward", "gateway", "test"])
    parser.add_argument("--port", type=int, default=27018, help="Local MongoDB forwarding port")
    parser.add_argument("--gateway-port", type=int, default=18081)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.gateway_port <= 65535:
        parser.error("Ports must be between 1 and 65535")
    if args.action in {"gateway", "test"}:
        local_app(args.action, args.port, args.gateway_port)
    check_cluster()
    if args.action == "up":
        up()
    elif args.action == "status":
        status()
    elif args.action == "forward":
        os.execvp("kubectl", KUBECTL + ["port-forward", "--address=127.0.0.1", "service/memory-db-svc", f"{args.port}:27017"])


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, FileNotFoundError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
