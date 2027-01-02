# Release packaging

`v1.0.0` publishes prebuilt artifacts for ARM64 Linux, built in an openEuler
24.03 LTS (aarch64, glibc 2.38) environment:

- `armstat-1.0.0-1.oe2403.aarch64.rpm` — RPM for openEuler 24.03 LTS.
  Installs `armstat`, `armstat-plot`, `armstat-mcp`, shared Python modules,
  schemas, manual page, and documentation. It declares `python3` and
  `python3-matplotlib` as dependencies, so `yum`/`dnf` installs them too.
- `armstat-1.0.0-linux-aarch64.tar.gz` — relocatable install bundle containing
  the same `usr/` tree plus `README.install.md`. Python 3 and matplotlib must be
  installed separately for plotting.
- `SHA256SUMS` — checksums for both files.

The RPM and `createrepo_c` metadata are also published as a GitHub Pages yum
repository at <https://authurzpj.github.io/armstat/repo/>, with the repo
definition at <https://authurzpj.github.io/armstat/armstat.repo>.

## Build locally

Run on aarch64 Linux (openEuler 24.03 LTS or compatible):

```bash
dnf install -y gcc make rpm-build createrepo_c tar gzip findutils
bash packaging/build-release.sh "$PWD" "$PWD/dist"
bash packaging/build-yum-repo.sh "$PWD/dist" "$PWD/dist/pages"
```

`build-release.sh` creates a source snapshot, builds the install tarball and
RPM from the same snapshot, and writes `SHA256SUMS`. The RPM version is checked
against `VERSION` and `packaging/armstat.spec`. `build-yum-repo.sh` copies the
RPM into `pages/repo/`, generates `repodata`, and writes `pages/armstat.repo`
and `pages/index.html`. The Release `SHA256SUMS` covers the RPM and tarball;
the Pages `repo/SHA256SUMS` lists only the RPM hosted in that repository.

`render_release_notes.py --tag vX.Y.Z --output FILE` validates that the tag is
exactly `v$(cat VERSION)` and that `packaging/armstat.spec` has the same
`Version`, then renders `packaging/RELEASE_NOTES.md.in` with the exact asset
names and the commit list since the previous tag. No hand-edited
`RELEASE_NOTES.md` is needed for a version bump.

## CI and GitHub Release

`.github/workflows/release.yml` runs on `v*` tag pushes and on manual
`workflow_dispatch`. Before building it validates the tag against `VERSION` and
the RPM spec, then renders the release notes. It:

1. Builds the RPM, tarball, and Pages yum repository inside a pinned
   `openeuler/openeuler:24.03-lts` container on an ARM64 runner, with
   `python3-matplotlib` available for the installed plotting smoke test.
2. Installs the built RPM with `yum install` in that openEuler 24.03 LTS
   environment and runs `packaging/verify-installed.sh` (version,
   `--list -f json`, `armstat-plot` PNG/box/report rendering); it also checks
   that the RPM metadata declares `python3-matplotlib`.
3. Extracts the tarball to `/opt`, puts the bundle's `usr/bin` first on `PATH`,
   and runs the same smoke test from the extracted tree.
4. Publishes the RPM, tarball, and `SHA256SUMS` to the GitHub Release for the
   tag.
5. Force-pushes the generated `pages/` tree to the `gh-pages` branch. GitHub
   Pages must be enabled once for the repository with source branch `gh-pages`
   and folder `/`; the published URL is
   <https://authurzpj.github.io/armstat/>.

## Install

```bash
sudo curl -fsSL -o /etc/yum.repos.d/armstat.repo \
  https://authurzpj.github.io/armstat/armstat.repo
sudo yum install -y armstat
armstat --version
armstat-plot --help
```

`armstat.repo` uses `baseurl=https://authurzpj.github.io/armstat/repo/` and
`gpgcheck=0` (the repository is unsigned for now). `yum`/`dnf` resolves
`python3` and `python3-matplotlib` from the enabled openEuler repositories.
Local install without a repository also works:

```bash
sudo yum install ./armstat-1.0.0-1.oe2403.aarch64.rpm
```

A single RPM is specific to its architecture, libc/dependency baseline, and
distribution package names; Ubuntu/Debian need a `.deb`, and other RPM
distributions need their own build and dependency validation.
