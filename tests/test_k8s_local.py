"""Offline checks for the local lab bootstrap; no cluster or database changes."""
from importlib.util import find_spec, module_from_spec, spec_from_file_location
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

SPEC = spec_from_file_location("k8s_local", Path(__file__).resolve().parents[1] / "scripts/k8s-local.py")
lab = module_from_spec(SPEC)
SPEC.loader.exec_module(lab)


class ClusterGuardTests(unittest.TestCase):
    def test_refuses_non_local_cluster(self):
        with patch.object(lab.shutil, "which", return_value="kubectl"), patch.object(
            lab, "get_json", return_value={"clusters": [{"cluster": {"server": "https://example.com:6443"}}]}
        ), patch.object(lab, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "non-local"):
                lab.check_cluster()
            run.assert_not_called()


@unittest.skipUnless(find_spec("cryptography"), "Install requirements-kubernetes.txt for certificate tests")
class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.private = Path(self.temp.name) / "credentials"
        self.patch = patch.object(lab, "PRIVATE", self.private)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def create(self):
        with patch.object(lab, "get_json", return_value={"items": []}):
            lab.provision_credentials()

    def test_certificates_and_passwords_are_reused(self):
        from cryptography import x509
        self.create()
        before = {f.name: f.read_bytes() for f in self.private.iterdir()}
        lab.provision_credentials()
        self.assertEqual(before, {f.name: f.read_bytes() for f in self.private.iterdir()})
        for file in self.private.iterdir():
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        for prefix in ("mongodb", "search"):
            cert = x509.load_pem_x509_certificate(before[f"{prefix}.crt"])
            ca = x509.load_pem_x509_certificate(before["ca.crt"])
            cert.verify_directly_issued_by(ca)
            sans = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn("localhost", sans.get_values_for_type(x509.DNSName))
        uri = urlparse(lab.connection_uri(27018))
        self.assertEqual(uri.username, "vllm")
        self.assertEqual(uri.port, 27018)
        self.assertEqual(parse_qs(uri.query)["tls"], ["true"])
        self.assertEqual(parse_qs(uri.query)["tlsCAFile"], [str(self.private / "ca.crt")])
        self.assertEqual(urlparse(lab.connection_uri(27018, admin=True)).username, "lab-admin")

    def test_missing_credentials_do_not_replace_existing_cluster_secrets(self):
        with patch.object(lab, "get_json", return_value={"items": [{"kind": "Secret"}]}):
            with self.assertRaisesRegex(RuntimeError, "Restore the credentials"):
                lab.provision_credentials()
        self.assertFalse(self.private.exists())

    def test_incomplete_credentials_fail_closed(self):
        self.private.mkdir()
        (self.private / "ca.key").write_text("incomplete")
        with self.assertRaisesRegex(RuntimeError, "Incomplete"):
            lab.provision_credentials()

    def test_secrets_use_stdin_not_process_arguments(self):
        self.create()
        with patch.object(lab, "run") as run:
            lab.apply_credentials()
        args = run.call_args.args[0]
        payload = json.loads(run.call_args.kwargs["payload"])
        self.assertEqual(len(payload["items"]), 6)
        passwords = json.loads((self.private / "passwords.json").read_text())
        self.assertTrue(all(password not in " ".join(args) for password in passwords.values()))
        self.assertIn("--context", args)
        self.assertIn("docker-desktop", args)


if __name__ == "__main__":
    unittest.main()
