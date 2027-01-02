# armstat install bundle (ARM64 Linux)

This archive contains a ready-to-run install tree for ARM64 Linux:

- `usr/bin/armstat` — compiled monitor / exporter
- `usr/bin/armstat-plot` — offline plotting and HTML report entry point
- `usr/bin/armstat-mcp` — local MCP adapter
- `usr/share/armstat/` — shared Python modules, schemas, and documentation
- `usr/share/man/man8/armstat.8` — manual page
- `usr/share/doc/armstat/` — README and reference docs

## Run in place

```sh
tar xzf armstat-*-linux-aarch64.tar.gz
cd armstat-*-linux-aarch64
export PATH="$PWD/usr/bin:$PATH"
armstat --version
armstat-plot --help
```

## Install system-wide

```sh
sudo cp -a armstat-*-linux-aarch64/usr/. /usr/
```

## Requirements

- ARM64 Linux (this bundle was built on openEuler 24.03 LTS with glibc 2.38).
- Python 3 and matplotlib for `armstat-plot`, for example on openEuler:

```sh
sudo dnf install -y python3-matplotlib
```

`armstat` itself needs no Python packages. It reads Linux `/proc` and sysfs
interfaces; PMU metrics usually need root or a permissive
`perf_event_paranoid`, and hardware sensors must be exposed by the kernel.
Plotting is an offline operation over saved exports and needs no root.
