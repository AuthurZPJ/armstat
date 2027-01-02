# Release packaging

`v1.0.0` publishes two prebuilt installable artifacts for ARM64 Linux, built in
an openEuler 24.03 LTS (aarch64, glibc 2.38) environment:

- `armstat-1.0.0-1.oe2403.aarch64.rpm` — RPM for openEuler 24.03 LTS.
  Installs `armstat`, `armstat-plot`, `armstat-mcp`, shared Python modules,
  schemas, manual page, and documentation. It declares `python3` and
  `python3-matplotlib` as dependencies, so `yum`/`dnf` installs them too.
- `armstat-1.0.0-linux-aarch64.tar.gz` — relocatable install bundle containing
  the same `usr/` tree plus `README.install.md`. Python 3 and matplotlib must be
  installed separately for plotting.
- `SHA256SUMS` — checksums for both files.

## Build locally

Run on aarch64 Linux (openEuler 24.03 LTS or compatible):

```bash
dnf install -y gcc make rpm-build tar gzip findutils
bash packaging/build-release.sh "$PWD" "$PWD/dist"
```

The script creates a source snapshot, builds the install tarball, builds the
RPM from the same snapshot, and writes `SHA256SUMS`. The RPM version is checked
against `VERSION` and `packaging/armstat.spec`.

## CI and GitHub Release

`.github/workflows/release.yml` runs on `v*` tag pushes and on manual
`workflow_dispatch`. It:

1. Builds the RPM and tarball inside a pinned
   `openeuler/openeuler:24.03-lts` container on an ARM64 runner.
2. Installs the built RPM with `yum install` in that openEuler 24.03 LTS
   environment (so `python3-matplotlib` is pulled in as a dependency) and runs
   `packaging/verify-installed.sh` (version, `--list -f json`, `armstat-plot`
   PNG/box/report rendering).
3. Extracts the tarball to `/opt`, puts the bundle's `usr/bin` first on `PATH`,
   and runs the same smoke test from the extracted tree.
4. Publishes the two artifacts and `SHA256SUMS` to the GitHub Release for the
   tag.

## `yum install armstat` by name

GitHub Release assets are downloadable files, not a yum repository. To install
without a path, either configure a yum repository containing the RPM and its
`repodata` (for example an internal HTTP repository or a GitHub Pages-hosted
repository), or enable an openEuler/official distribution repository that
contains the package. Local install remains:

```bash
sudo yum install ./armstat-1.0.0-1.oe2403.aarch64.rpm
```

A single RPM is specific to its architecture, libc/dependency baseline, and
distribution package names; Ubuntu/Debian need a `.deb`, and other RPM
distributions need their own build and dependency validation.
