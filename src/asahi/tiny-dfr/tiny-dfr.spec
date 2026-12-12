# tiny-dfr for EL10 aarch64 Asahi images (tunaos-packages#1117).
# Neither CentOS Hyperscale packages-asahi nor EPEL10 aarch64 ships it.
# Pin and vendor archive are the ones packaging/tiny-dfr/package.yaml names;
# keep the three values below in step with it.
%global commit 6267754535c16bd2c1006b946aa032561d8432b3

Name:           tiny-dfr
Version:        0.3.7
Release:        2%{?dist}
Summary:        Apple Silicon and T2 Touch Bar function-row daemon

License:        MIT AND Apache-2.0
URL:            https://github.com/AsahiLinux/tiny-dfr
Source0:        %{url}/archive/%{commit}/tiny-dfr-%{commit}.tar.gz
# Offline crate set (cargo vendor) plus the .cargo/config.toml that points at it.
Source1:        https://github.com/tuna-os/tunaos-packages/releases/download/tiny-dfr-vendor-%{commit}/tiny-dfr-vendor.tar.gz

ExclusiveArch:  aarch64

BuildRequires:  cargo
BuildRequires:  rust
BuildRequires:  gcc
BuildRequires:  pkgconfig(cairo)
BuildRequires:  pkgconfig(libinput)
BuildRequires:  pkgconfig(freetype2)
BuildRequires:  pkgconfig(fontconfig)
# EL10 AppStream ships librsvg2-devel 2.57.1; tiny-dfr 0.3.7 uses
# librsvg-rebind-sys 0.1.0 without the v2_58 feature, which only needs >= 2.50.
BuildRequires:  pkgconfig(librsvg-2.0) >= 2.50
BuildRequires:  pkgconfig(libudev)
BuildRequires:  pkgconfig(libdrm)
BuildRequires:  systemd-rpm-macros
Requires:       systemd-udev
%{?systemd_requires}

%description
tiny-dfr draws the Touch Bar function row on Apple Silicon and T2 Macs
through DRM and libinput. It ships its systemd unit, backlight units and
udev rules.

%prep
%autosetup -n tiny-dfr-%{commit}
tar -xzf %{SOURCE1}

%build
export CARGO_NET_OFFLINE=true
test -s .cargo/config.toml && test -d vendor
cargo build --release --locked --offline

%install
install -Dm0755 target/release/tiny-dfr %{buildroot}%{_bindir}/tiny-dfr
install -d %{buildroot}%{_datadir}/tiny-dfr %{buildroot}%{_unitdir} %{buildroot}%{_udevrulesdir}
cp -a share/tiny-dfr/. %{buildroot}%{_datadir}/tiny-dfr/
cp -a etc/systemd/system/. %{buildroot}%{_unitdir}/
cp -a etc/udev/rules.d/. %{buildroot}%{_udevrulesdir}/

%post
%systemd_post tiny-dfr.service

%preun
%systemd_preun tiny-dfr.service

%postun
%systemd_postun_with_restart tiny-dfr.service

%files
%license LICENSE LICENSE.material
%{_bindir}/tiny-dfr
%{_datadir}/tiny-dfr/
%{_unitdir}/tiny-dfr.service
%{_unitdir}/systemd-backlight@backlight:*.service
%{_udevrulesdir}/99-touchbar-seat.rules
%{_udevrulesdir}/99-touchbar-tiny-dfr.rules

%changelog
* Sat Dec 12 2026 TunaOS packagers <packagers@tunaos.org> - 0.3.7-2
- Lower librsvg-2.0 BuildRequires floor to 2.50 for EL10 (AppStream ships 2.57.1)

* Fri Dec 04 2026 TunaOS packagers <packagers@tunaos.org> - 0.3.7-1
- Initial EL10 aarch64 build for Asahi images (tunaos-packages#1117)
