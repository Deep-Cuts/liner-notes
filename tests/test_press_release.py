"""Tests for scripts/press-release.sh tagging behavior on masters."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "press-release.sh"


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


class TestPressRelease(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="test-press-release-")
        root = Path(self.tmp.name)
        self.remote = root / "masters.git"
        self.masters = root / "masters"
        self.bin_dir = root / "bin"
        self.bin_dir.mkdir()
        self.gh_log = root / "gh.log"
        self.pack_log = root / "pack.log"

        _git(root, "init", "--bare", "-b", "main", str(self.remote))
        _git(root, "clone", str(self.remote), str(self.masters))
        _git(self.masters, "config", "user.name", "Test User")
        _git(self.masters, "config", "user.email", "test@example.com")
        (self.masters / "README.md").write_text("# Masters\n", encoding="utf-8")
        _git(self.masters, "add", "README.md")
        _git(self.masters, "commit", "-m", "initial")
        _git(self.masters, "push", "-u", "origin", "main")

        _write_exec(
            self.bin_dir / "gh",
            f"""#!/usr/bin/env bash
echo "$@" >> "{self.gh_log}"
if [[ "$1" == "release" && "$2" == "list" ]]; then
  exit 0
fi
if [[ "$1" == "release" && "$2" == "create" ]]; then
  exit 0
fi
if [[ "$1" == "release" && "$2" == "edit" ]]; then
  exit 0
fi
exit 0
""",
        )

        index_json = json.dumps({
            "tag": "2027-01",
            "files": [{"name": "nes.jsonl.gz", "system": "nes", "bytes": 100, "rows": {"items": 1}}],
        })
        _write_exec(
            self.bin_dir / "python3",
            f"""#!{sys.executable}
import os, sys
from pathlib import Path

args = sys.argv[1:]
if len(args) >= 4 and args[:3] == ["-m", "linernotes", "press"]:
    cmd = args[3]
    if cmd == "pack":
        with open({str(self.pack_log)!r}, "a", encoding="utf-8") as f:
            f.write(" ".join(args) + "\\n")
        out_dir = Path(args[5])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.json").write_text({index_json!r}, encoding="utf-8")
        (out_dir / "nes.jsonl.gz").write_bytes(b"gz")
        sys.exit(0)
    if cmd == "check":
        sys.exit(0)
os.execv({sys.executable!r}, [{sys.executable!r}] + args)
""",
        )

        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin_dir}:{self.env['PATH']}"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_release(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(SCRIPT), *args, str(self.masters)],
            env=self.env,
            capture_output=True,
            text=True,
        )

    def test_draft_does_not_tag_masters(self) -> None:
        res = self._run_release("--tag", "2027-01")
        self.assertEqual(res.returncode, 0, res.stderr)
        tags = _git(self.masters, "tag", "-l", "pressing/*")
        remote_tags = _git(self.remote, "tag", "-l", "pressing/*")
        self.assertEqual(tags, "")
        self.assertEqual(remote_tags, "")
        self.assertTrue(self.pack_log.is_file())

    def test_publish_tags_and_pushes_masters_and_refuses_collision(self) -> None:
        head = _git(self.masters, "rev-parse", "HEAD")
        res = self._run_release("--tag", "2027-01", "--publish")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(_git(self.masters, "tag", "-l", "pressing/*"), "pressing/2027-01")
        self.assertEqual(_git(self.masters, "cat-file", "-t", "pressing/2027-01"), "tag")
        self.assertEqual(_git(self.masters, "rev-parse", "pressing/2027-01^{commit}"), head)
        self.assertEqual(_git(self.remote, "rev-parse", "pressing/2027-01^{commit}"), head)
        self.assertIn("tagged ", res.stderr)

        # Collision must fail before invoking `press pack` a second time.
        before = self.pack_log.read_text(encoding="utf-8").splitlines()
        res2 = self._run_release("--tag", "2027-01", "--publish")
        self.assertNotEqual(res2.returncode, 0)
        self.assertIn("already has tag pressing/2027-01", res2.stderr)
        after = self.pack_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(after), len(before))


if __name__ == "__main__":
    unittest.main()
