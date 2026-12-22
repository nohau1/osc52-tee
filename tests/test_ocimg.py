from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin" / "ocimg"

_loader = importlib.machinery.SourceFileLoader("ocimg", str(BIN))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
GIF = b"GIF89a" + b"\x00" * 16
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8


def write_fake_ssh(directory: str) -> str:
    path = os.path.join(directory, "fake-ssh")
    with open(path, "w") as handle:
        handle.write(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "args = sys.argv[1:]\n"
            "log = os.environ.get('FAKE_SSH_LOG')\n"
            "if log:\n"
            "    with open(log, 'a') as f:\n"
            "        f.write(' '.join(args) + '\\n')\n"
            "for i, a in enumerate(args):\n"
            "    if a.startswith('sh -c '):\n"
            "        os.execvp('sh', ['sh', '-c', a])\n"
            "sys.exit(2)\n"
        )
    os.chmod(path, 0o755)
    return path


class MimeTests(unittest.TestCase):
    def test_detect(self) -> None:
        self.assertEqual(mod.detect_mime(PNG), "image/png")
        self.assertEqual(mod.detect_mime(JPG), "image/jpeg")
        self.assertEqual(mod.detect_mime(GIF), "image/gif")
        self.assertEqual(mod.detect_mime(WEBP), "image/webp")
        self.assertIsNone(mod.detect_mime(b"plain text"))

    def test_pick_mime(self) -> None:
        self.assertEqual(
            mod.pick_mime(["text/plain;charset=utf-8", "image/png"]), "image/png"
        )
        self.assertEqual(
            mod.pick_mime(["text/html", "image/jpeg;charset=binary"]), "image/jpeg"
        )
        self.assertIsNone(mod.pick_mime(["text/plain", "text/html"]))


class UploadTests(unittest.TestCase):
    def test_upload_and_script(self) -> None:
        script = mod.remote_script("clip-test.png")
        self.assertIn("$HOME/.cache/ocimg", script)
        self.assertIn("clip-test.png", script)
        self.assertIn("OCIMG_PATH=", script)

        with tempfile.TemporaryDirectory() as tmp:
            fake = write_fake_ssh(tmp)
            old_home = os.environ.get("HOME")
            os.environ["HOME"] = tmp
            try:
                remote_path = mod.upload(fake, "host", "clip-test.png", PNG)
            finally:
                if old_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_home
            self.assertEqual(remote_path, os.path.join(tmp, ".cache/ocimg/clip-test.png"))
            with open(remote_path, "rb") as handle:
                self.assertEqual(handle.read(), PNG)
            self.assertEqual(stat.S_IMODE(os.stat(remote_path).st_mode), 0o600)

    def test_cli_upload_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = write_fake_ssh(tmp)
            source = os.path.join(tmp, "shot.png")
            with open(source, "wb") as handle:
                handle.write(PNG)

            env = {**os.environ, "HOME": tmp}
            result = subprocess.run(
                [sys.executable, str(BIN), "--from", source, "--no-clipboard", "--ssh", fake, "host"],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            remote_path = result.stdout.strip()
            self.assertTrue(remote_path.startswith(os.path.join(tmp, ".cache/ocimg/")))
            with open(remote_path, "rb") as handle:
                self.assertEqual(handle.read(), PNG)

    def test_cli_passes_ssh_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = write_fake_ssh(tmp)
            source = os.path.join(tmp, "shot.png")
            with open(source, "wb") as handle:
                handle.write(PNG)
            log = os.path.join(tmp, "argv.log")
            env = {**os.environ, "HOME": tmp, "FAKE_SSH_LOG": log}
            result = subprocess.run(
                [
                    sys.executable,
                    str(BIN),
                    "--from",
                    source,
                    "--no-clipboard",
                    "--ssh",
                    fake,
                    "--ssh-arg=-p",
                    "--ssh-arg=2222",
                    "host",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(log) as handle:
                logged = handle.read()
            self.assertIn("-p 2222", logged)
            self.assertIn("-T host", logged)

    def test_check_without_clipboard(self) -> None:
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in ("DISPLAY", "WAYLAND_DISPLAY")
        }
        result = subprocess.run(
            [sys.executable, str(BIN), "--check"],
            capture_output=True,
            env=env,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")

    def test_cli_rejects_non_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = write_fake_ssh(tmp)
            source = os.path.join(tmp, "note.txt")
            with open(source, "w") as handle:
                handle.write("hello")

            result = subprocess.run(
                [sys.executable, str(BIN), "--from", source, "--no-clipboard", "--ssh", fake, "host"],
                capture_output=True,
                text=True,
                env={**os.environ, "HOME": tmp},
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("not a supported image", result.stderr)


if __name__ == "__main__":
    unittest.main()
