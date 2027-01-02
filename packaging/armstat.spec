# SPDX-License-Identifier: GPL-2.0
# RPM package for openEuler 24.03 LTS (aarch64).
%global debug_package %{nil}

Name:           armstat
Version:        1.0.0
Release:        1.oe2403
Summary:        ARM64 Linux server performance monitor and plotting tools
License:        GPL-2.0-only
URL:            https://github.com/AuthurZPJ/armstat
Source0:        %{name}-%{version}.tar.gz
ExclusiveArch:  aarch64

BuildRequires:  gcc
BuildRequires:  make
BuildRequires:  python3
Requires:       python3
Requires:       python3-matplotlib

%description
armstat is a turbostat-style monitor and exporter for ARM64 Linux servers.
It reads /proc, sysfs, hwmon, cpufreq, cpuidle, and perf interfaces through a
collect, aggregate, and format pipeline.

This package installs the armstat CLI, the armstat-plot offline plotting and
HTML report entry point, armstat-mcp, shared Python modules, schemas, the
manual page, and documentation. The armstat-plot command requires Python 3 and
matplotlib, which are installed as package dependencies.

%prep
%setup -q -n %{name}-%{version}

%build
make %{?_smp_mflags}

%install
make install DESTDIR=%{buildroot} PREFIX=/usr

%check
%{buildroot}%{_bindir}/armstat --version
%{buildroot}%{_bindir}/armstat-plot --help >/dev/null

%files
%{_bindir}/armstat
%{_bindir}/armstat-plot
%{_bindir}/armstat-mcp
%{_datadir}/armstat
%{_mandir}/man8/armstat.8*
%{_docdir}/armstat

%changelog
* Sat Jan 02 2027 armstat maintainers <noreply@example.invalid> - 1.0.0-1.oe2403
- Initial armstat 1.0.0 package for openEuler 24.03 LTS (aarch64)
