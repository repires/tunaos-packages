# kernel-install hook for update-m1n1 (tunaos-packages#1117).
# CentOS Hyperscale ships update-m1n1 20250426.1 (the /usr/sbin/update-m1n1
# tool) but no kernel-install plugin, so m1n1 stage 2 is never refreshed
# when a kernel is installed. Measured 2026-12-04: no file under
# /usr/lib/kernel/install.d in packages-asahi.
Name:           update-m1n1-hook
Version:        1
Release:        2%{?dist}
Summary:        kernel-install plugin that runs update-m1n1 on Asahi systems
License:        MIT
URL:            https://github.com/tuna-os/tunaos-packages
Source0:        15-update-m1n1.install
BuildArch:      noarch
# Weak on purpose: the plugin no-ops when /usr/sbin/update-m1n1 is absent, and
# the clean-install verify runs on a stock CentOS image that cannot see the
# Hyperscale packages-asahi repo, so a hard Requires made it unresolvable.
Recommends:     update-m1n1
Requires:       systemd-udev

%description
Runs update-m1n1 after a kernel is added or removed so the m1n1 stage 2
payload on the EFI system partition matches the installed kernel and device
trees. Does nothing off Apple Silicon.

%prep
%setup -c -T
cp -p %{SOURCE0} .

%install
install -Dm0755 15-update-m1n1.install \
    %{buildroot}%{_prefix}/lib/kernel/install.d/15-update-m1n1.install

%files
%{_prefix}/lib/kernel/install.d/15-update-m1n1.install

%changelog
* Sat Dec 12 2026 TunaOS packagers <packagers@tunaos.org> - 1-2
- Install plugin as 15-update-m1n1.install to match Fedora asahi-scripts and verify-asahi-image.sh

* Fri Dec 04 2026 TunaOS packagers <packagers@tunaos.org> - 1-1
- Initial kernel-install hook (tunaos-packages#1117)
