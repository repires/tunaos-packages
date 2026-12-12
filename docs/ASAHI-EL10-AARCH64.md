# Asahi EL10 aarch64 packages

This family builds the runtime pieces for Apple Silicon that CentOS Hyperscale
`packages-asahi` and EPEL10 do not ship (tunaos-packages#1117). The cell is
`asahi-el10-aarch64`. `build-order-asahi-aarch64.yml` defines the build order, and
`workers/wrangler.toml` routes `asahi/10-stream-aarch64/` to GHCR.

| Piece | Source | State |
| --- | --- | --- |
| `tiny-dfr` and `tiny-dfr.service` | `src/asahi/tiny-dfr/` | Spec sets `pkgconfig(librsvg-2.0) >= 2.50` for EL10 (`2.57.1`). It still needs the vendor archive release `tiny-dfr-vendor-<commit>`. Add it to the build order after that release exists. |
| `update-m1n1` kernel-install hook | `src/asahi/update-m1n1-hook/` | Spec installs `/usr/lib/kernel/install.d/15-update-m1n1.install` to match Fedora `asahi-scripts` and `verify-asahi-image.sh`. |
| `kernel-16k` with `apple-isp.ko` | none | Not built. See below. |

## Measurement: `apple-isp.ko`

Inspection of the `packages-asahi` filelists and `c10s-hs+asahi` sources shows:

- `kernel-16k` is 6.16.4-0.hs100.hs+asahi.el10. The 6.14.8 el10s build is
  also in the repository.
- The 6.16.4 16k kernel tree holds 1933 modules, with 31 under `apple` and no
  `apple-isp.ko` (only `ledtrig-camera.ko`).
- In `c10s-hs+asahi`, `patch-6.16-redhat.patch` includes
  `drivers/media/platform/apple/isp/` and `kernel-aarch64-16k-rhel.config` sets
  `CONFIG_VIDEO_APPLE_ISP=m`. However, `# CONFIG_V4L_PLATFORM_DRIVERS is not set`
  causes Kconfig to drop the module (`kernel-aarch64-16k-fedora.config` sets
  `CONFIG_V4L_PLATFORM_DRIVERS=y`).
- `update-m1n1` 20250426.1 owns `/usr/sbin/update-m1n1` and
  `/etc/sysconfig/update-m1n1` only, with no file under
  `/usr/lib/kernel/install.d`.

So item 3 needs a kernel rebuild with `CONFIG_V4L_PLATFORM_DRIVERS=y` and
`CONFIG_VIDEO_APPLE_ISP=m`, which this change does not add.

## Not verified

We did not run mock builds here. The vendor archive that `tiny-dfr` needs is not
yet a release asset, and no signed index exists at the publish prefix.
