#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Validate a release tag and render the GitHub Release notes."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


def read_version(root: Path) -> str:
    version_file = root / "VERSION"
    try:
        version = version_file.read_text(encoding="utf-8").splitlines()[0].strip()
    except (OSError, IndexError) as exc:
        raise SystemExit(f"Could not read VERSION: {exc}") from exc
    if not version:
        raise SystemExit("VERSION is empty")
    return version


def read_spec_version(root: Path, version: str) -> str:
    spec = root / "packaging" / "armstat.spec"
    try:
        text = spec.read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"Could not read {spec}: {exc}") from exc
    match = re.search(r"^Version:\s*(\S+)\s*$", text, re.MULTILINE)
    if not match:
        raise SystemExit(f"{spec} has no Version field")
    spec_version = match.group(1)
    if spec_version != version:
        raise SystemExit(
            f"VERSION ({version}) and armstat.spec Version ({spec_version}) "
            "differ; update both before tagging."
        )
    return spec_version


def git_output(root: Path, arguments: list[str]) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *arguments],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def changes_text(root: Path, tag: str) -> str:
    previous = git_output(
        root,
        ["describe", "--tags", "--abbrev=0", f"{tag}^{{commit}}^"],
    )
    if not previous:
        return "- Initial release."
    commits = git_output(
        root,
        [
            "log",
            "--no-merges",
            "--pretty=format:- %s (%h)",
            f"{previous}..{tag}",
        ],
    )
    return commits or "- Initial release."


def render(root: Path, tag: str, output: Path) -> None:
    version = read_version(root)
    read_spec_version(root, version)
    expected_tag = f"v{version}"
    if tag != expected_tag:
        raise SystemExit(
            f"Release tag '{tag}' does not match VERSION {version} "
            f"(expected '{expected_tag}'). Bump VERSION and "
            "packaging/armstat.spec before tagging."
        )

    template_path = root / "packaging" / "RELEASE_NOTES.md.in"
    try:
        template = template_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"Could not read {template_path}: {exc}") from exc

    replacements = {
        "@TAG@": tag,
        "@VERSION@": version,
        "@RPM_NAME@": f"armstat-{version}-1.oe2403.aarch64.rpm",
        "@TARBALL_NAME@": f"armstat-{version}-linux-aarch64.tar.gz",
        "@CHANGES@": changes_text(root, tag),
    }
    notes = template
    for placeholder, value in replacements.items():
        notes = notes.replace(placeholder, value)
    if not notes.endswith("\n"):
        notes += "\n"

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(notes, encoding="utf-8")
    print(f"Rendered release notes for {tag} to {output}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate the release tag and render GitHub Release notes."
    )
    parser.add_argument("--tag", required=True, help="Git tag being released")
    parser.add_argument("--output", required=True, help="Markdown output path")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    render(root, args.tag, Path(args.output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
