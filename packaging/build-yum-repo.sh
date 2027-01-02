#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0
# Generate the GitHub Pages yum repository from the built release assets.
set -euo pipefail

usage() {
    echo "Usage: $0 DIST_DIR PAGES_DIR [BASE_URL]" >&2
}

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    usage
    exit 2
fi

dist_dir=$(cd "$1" && pwd)
pages_arg=$2
mkdir -p "$pages_arg"
pages_dir=$(cd "$pages_arg" && pwd)
base_url=${3:-https://authurzpj.github.io/armstat/repo/}
case "$base_url" in
    */) ;;
    *) base_url="$base_url/" ;;
esac

script_dir=$(cd "$(dirname "$0")" && pwd)
source_dir=$(cd "$script_dir/.." && pwd)
if [ "$pages_dir" = "/" ] || [ "$pages_dir" = "$dist_dir" ] \
    || [ "$pages_dir" = "$source_dir" ]; then
    echo "Refusing to replace unsafe PAGES_DIR: $pages_dir" >&2
    exit 1
fi
if ! command -v createrepo_c >/dev/null 2>&1; then
    echo "Missing createrepo_c; install createrepo_c to build the yum repo." >&2
    exit 1
fi

version=$(sed -n '1p' "$source_dir/VERSION")
rpm_file=
for candidate in "$dist_dir"/armstat-*.aarch64.rpm; do
    if [ -f "$candidate" ]; then
        rpm_file=$candidate
        break
    fi
done
if [ -z "$rpm_file" ]; then
    echo "No armstat-*.aarch64.rpm found in $dist_dir" >&2
    exit 1
fi
rpm_name=$(basename "$rpm_file")

rm -rf "$pages_dir"
mkdir -p "$pages_dir/repo"
cp "$rpm_file" "$pages_dir/repo/$rpm_name"
if [ -f "$dist_dir/SHA256SUMS" ]; then
    cp "$dist_dir/SHA256SUMS" "$pages_dir/repo/SHA256SUMS"
fi
createrepo_c --database "$pages_dir/repo" >/dev/null

sed "s|@BASEURL@|$base_url|g" "$script_dir/armstat.repo.in" \
    > "$pages_dir/armstat.repo"
sed -e "s|@BASEURL@|$base_url|g" \
    -e "s|@VERSION@|$version|g" \
    -e "s|@RPM_NAME@|$rpm_name|g" \
    "$script_dir/pages-index.html" > "$pages_dir/index.html"
: > "$pages_dir/.nojekyll"

test -f "$pages_dir/repo/repodata/repomd.xml"
test -f "$pages_dir/armstat.repo"
test -f "$pages_dir/index.html"
echo "Built GitHub Pages yum repository in $pages_dir"
echo "  baseurl=$base_url"
echo "  repo file: $pages_dir/armstat.repo"
echo "  primary metadata: $pages_dir/repo/repodata/repomd.xml"
