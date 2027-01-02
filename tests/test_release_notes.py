#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Tests for release tag validation and generated release notes."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging" / "render_release_notes.py"


def run_render(tag: str, output: Path):
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--tag",
            tag,
            "--output",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").splitlines()[0].strip()
    tag = f"v{version}"
    with tempfile.TemporaryDirectory() as tmpdir:
        output = Path(tmpdir) / "notes.md"
        result = run_render(tag, output)
        assert result.returncode == 0, result.stderr
        text = output.read_text(encoding="utf-8")
        for phrase in (
            f"# armstat {tag}",
            f"This release is version {version}",
            "## Changes",
            "## Highlights",
            "## Assets",
            f"armstat-{version}-1.oe2403.aarch64.rpm",
            f"armstat-{version}-linux-aarch64.tar.gz",
            "https://authurzpj.github.io/armstat/armstat.repo",
            "sudo yum install -y armstat",
        ):
            assert phrase in text, phrase
        assert "@TAG@" not in text
        assert "@VERSION@" not in text
        assert "@RPM_NAME@" not in text
        assert "@TARBALL_NAME@" not in text
        assert "@CHANGES@" not in text

        mismatch = Path(tmpdir) / "mismatch.md"
        bad_tag = f"v{version}-mismatch"
        result = run_render(bad_tag, mismatch)
        assert result.returncode != 0
        assert "does not match VERSION" in result.stderr
        assert not mismatch.exists()

    print("release notes tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
