#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0
# Build the aarch64 install tarball and openEuler 24.03 LTS RPM.
set -euo pipefail

usage() {
    echo "Usage: $0 SRC_DIR [OUT_DIR]" >&2
}

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    usage
    exit 2
fi

src_dir=$(cd "$1" && pwd)
out_dir=${2:-"$src_dir/dist"}
mkdir -p "$out_dir"
out_dir=$(cd "$out_dir" && pwd)

version=$(sed -n '1p' "$src_dir/VERSION")
if [ -z "$version" ]; then
    echo "VERSION is empty" >&2
    exit 1
fi
arch=$(uname -m)
if [ "$arch" != "aarch64" ]; then
    echo "Release packages must be built on aarch64 Linux (got $arch)." >&2
    exit 1
fi
for tool in gcc make rpmbuild tar gzip sha256sum; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Missing release build tool: $tool" >&2
        exit 1
    fi
done

spec="$src_dir/packaging/armstat.spec"
spec_version=$(awk '/^Version:/ {print $2; exit}' "$spec")
if [ "$spec_version" != "$version" ]; then
    echo "VERSION ($version) and armstat.spec Version ($spec_version) differ." >&2
    exit 1
fi

rm -f "$out_dir"/armstat-*.rpm "$out_dir"/armstat-*.tar.gz \
    "$out_dir"/SHA256SUMS

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Take a source snapshot that matches the tree being packaged. A clean git
# checkout uses git archive; a dirty working tree (local testing) falls back
# to an explicit tar snapshot.
source_parent="$work/source"
mkdir -p "$source_parent/armstat-$version"
if command -v git >/dev/null 2>&1 \
    && git -C "$src_dir" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    && [ -z "$(git -C "$src_dir" status --porcelain 2>/dev/null)" ]; then
    git -C "$src_dir" archive --format=tar \
        --prefix="armstat-$version/" HEAD \
        | tar -C "$source_parent" -xf -
else
    tar -C "$src_dir" \
        --exclude=.git --exclude=dist --exclude=rpmbuild \
        --exclude='.armstat-*' --exclude='__pycache__' \
        --exclude='*.pyc' --exclude='*.o' --exclude='*.d' \
        --exclude='./armstat' \
        -cf - . | tar -C "$source_parent/armstat-$version" -xf -
fi
source_dir="$source_parent/armstat-$version"
test -f "$source_dir/Makefile"
test -f "$source_dir/VERSION"

# Build once and stage the relocatable install tarball.
(
    cd "$source_dir"
    make -j"$(nproc 2>/dev/null || echo 2)"
    make install DESTDIR="$work/stage" PREFIX=/usr
)

release_name="armstat-$version-linux-$arch"
bundle_dir="$work/bundle/$release_name"
mkdir -p "$bundle_dir"
cp -a "$work/stage/usr" "$bundle_dir/usr"
cp "$src_dir/packaging/TARBALL_README.md" "$bundle_dir/README.install.md"
tar -C "$work/bundle" -czf "$out_dir/$release_name.tar.gz" "$release_name"

# Build the openEuler 24.03 LTS RPM from the same source snapshot.
topdir="$work/rpmbuild"
mkdir -p "$topdir"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
tar -C "$source_parent" -czf \
    "$topdir/SOURCES/armstat-$version.tar.gz" "armstat-$version"
cp "$spec" "$topdir/SPECS/armstat.spec"
if ! rpmbuild --define "_topdir $topdir" -ba \
    "$topdir/SPECS/armstat.spec" >"$work/rpmbuild.log" 2>&1; then
    tail -100 "$work/rpmbuild.log" >&2
    exit 1
fi
rpm_file=$(find "$topdir/RPMS" -type f -name '*.rpm' | sort | head -n 1)
if [ -z "$rpm_file" ]; then
    echo "rpmbuild did not produce an RPM" >&2
    exit 1
fi
rpm_name=$(basename "$rpm_file")
cp "$rpm_file" "$out_dir/$rpm_name"

(
    cd "$out_dir"
    sha256sum "$rpm_name" "$release_name.tar.gz" > SHA256SUMS
)

echo "Built release packages:"
ls -lh "$out_dir/$rpm_name" "$out_dir/$release_name.tar.gz" \
    "$out_dir/SHA256SUMS"
