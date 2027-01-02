# armstat v1.0.0

`armstat` is a turbostat-style performance monitor and exporter for ARM64 Linux
servers. v1.0.0 includes the `armstat` CLI, the `armstat-plot` offline
plotting/HTML report tool, `armstat-mcp`, schemas, and documentation.

## Highlights

- Collects procstat, per-CPU, IRQ, PMU, cpufreq, cpuidle/LPI, hwmon power, and
  temperature telemetry; exports JSON, NDJSON, CSV, and evidence bundles.
- Offline plotting: time-series, box, histogram, CPU heatmap, ranking bar, and
  per-CPU/group distribution charts; static self-contained HTML reports with
  summary distributions and CPU heatmaps.
- Summary line charts place legends beside each multi-series panel.
- `armstat` supports probe/list metadata, structured diagnostics,
  `--require-complete`, bundles, and an MCP stdio adapter.

## Assets

- `armstat-1.0.0-1.oe2403.aarch64.rpm` — RPM for **openEuler 24.03 LTS
  (aarch64)**. Installs `armstat`, `armstat-plot`, `armstat-mcp`, Python
  modules, schemas, man page, and documentation. Declares `python3` and
  `python3-matplotlib` as dependencies.
- `armstat-1.0.0-linux-aarch64.tar.gz` — relocatable install bundle for
  compatible ARM64 Linux systems. Extracting it gives a `usr/` tree; Python 3
  and matplotlib must be installed separately for `armstat-plot`.
- `SHA256SUMS` — checksums for the two assets above.

## Install on openEuler 24.03 LTS (RPM)

```sh
sudo yum install ./armstat-1.0.0-1.oe2403.aarch64.rpm
# or: sudo dnf install ./armstat-1.0.0-1.oe2403.aarch64.rpm
armstat --version
armstat-plot --help
```

The RPM is built in an openEuler 24.03 LTS (aarch64, glibc 2.38) environment.
If the package has not been GPG-signed for the target system, use
`--nogpgcheck` if policy requires a local signature check.

## Install from the GitHub Pages yum repository (openEuler 24.03 LTS)

The RPM and repository metadata are also published to GitHub Pages:
<https://authurzpj.github.io/armstat/repo/>.

```sh
sudo curl -fsSL -o /etc/yum.repos.d/armstat.repo \
  https://authurzpj.github.io/armstat/armstat.repo
sudo yum install -y armstat
armstat --version
armstat-plot --help
```

`yum`/`dnf` resolves `python3` and `python3-matplotlib` from the enabled
openEuler repositories. The Pages yum repository is not GPG-signed yet, so
`armstat.repo` sets `gpgcheck=0`; verify against `SHA256SUMS` if required by
policy.

## Install from the tarball

```sh
tar xzf armstat-1.0.0-linux-aarch64.tar.gz -C /opt
export PATH="/opt/armstat-1.0.0-linux-aarch64/usr/bin:$PATH"
# plotting dependencies (example for openEuler / RHEL-family systems):
sudo dnf install -y python3-matplotlib
armstat --version
armstat-plot --help
```

Or extract and run directly without root:

```sh
tar xzf armstat-1.0.0-linux-aarch64.tar.gz
cd armstat-1.0.0-linux-aarch64
export PATH="$PWD/usr/bin:$PATH"
armstat -S -f json -o summary.json -i 1 -n 60
armstat-plot summary summary.json --preset busy
```

## Requirements and notes

- Target platform: ARM64 Linux. The RPM targets openEuler 24.03 LTS; the
  tarball is built in the same environment and works on compatible ARM64 Linux
  systems.
- `armstat` needs readable `/proc` and sysfs interfaces; PMU metrics usually
  require root or a permissive `perf_event_paranoid`.
- `armstat-plot` performs offline rendering over saved exports and does not
  require root or network access once Python 3 and matplotlib are installed.
- Telemetry behavior depends on the target kernel and hardware capabilities.
  Validate on the intended ARM64 hardware before full production rollout;
  container/VM runs do not prove physical sensor/PMU acceptance.
