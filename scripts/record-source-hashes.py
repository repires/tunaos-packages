#!/usr/bin/env python3
"""
Download source archives for specs missing 'sources' files and compute SHA512 hashes.
Also fix stale sources entries.
"""

import re
import subprocess
import sys
import os
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path("/home/dev/workspace/tuna-os/tunaos-packages")

def parse_spec_macros(spec_path: Path) -> dict:
    """Parse a .spec file and extract macro definitions and Source URLs."""
    macros = {}
    sources = []
    
    with open(spec_path) as f:
        content = f.read()
    
    # Extract global macro definitions
    for match in re.finditer(r'%global\s+(\w+)\s+(.+)', content):
        name = match.group(1)
        value = match.group(2).strip()
        macros[name] = value
    
    # Extract Source lines
    for match in re.finditer(r'^Source\d*:\s*(.+)$', content, re.MULTILINE):
        sources.append(match.group(1).strip())
    
    # Extract Name and Version
    name_match = re.search(r'^Name:\s*(\S+)', content, re.MULTILINE)
    version_match = re.search(r'^Version:\s*(\S+)', content, re.MULTILINE)
    release_match = re.search(r'^Release:\s*(\S+)', content, re.MULTILINE)
    
    if name_match:
        macros['name'] = name_match.group(1).strip()
    if version_match:
        macros['version'] = version_match.group(1).strip()
    if release_match:
        macros['release'] = release_match.group(1).strip()
    
    return macros, sources


def expand_macros(url: str, macros: dict) -> str:
    """Expand macros in a URL string."""
    result = url
    # Handle common macros
    for name, value in macros.items():
        result = result.replace(f'%{{{name}}}', value)
        result = result.replace(f'%%{{{name}}}', value)
    
    # Handle special rpm macros
    if 'version' in macros:
        result = result.replace('%{version}', macros['version'])
        result = result.replace('%%{version}', macros['version'])
    if 'name' in macros:
        result = result.replace('%{name}', macros['name'])
        result = result.replace('%%{name}', macros['name'])
    if 'tarball_version' in macros:
        result = result.replace('%{tarball_version}', macros['tarball_version'])
        result = result.replace('%%{tarball_version}', macros['tarball_version'])
    if 'major_version' in macros:
        result = result.replace('%{major_version}', macros['major_version'])
        result = result.replace('%%{major_version}', macros['major_version'])
    
    # Handle commit macro (for git-based sources)
    if 'commit' in macros:
        result = result.replace('%{commit}', macros['commit'])
        result = result.replace('%%{commit}', macros['commit'])
    
    # Handle git archive fragments
    result = re.sub(r'#.*$', '', result)
    
    return result


def download_and_hash(url: str) -> tuple[str, str] | None:
    """Download a file and return (filename, sha512_hash)."""
    try:
        # Extract filename from URL
        parsed = urlparse(url)
        filename = os.path.basename(parsed.path)
        if not filename:
            return None
        
        # Download
        print(f"  Downloading: {url}")
        result = subprocess.run(
            ['curl', '-sL', '--max-time', '120', url],
            capture_output=True,
            timeout=180
        )
        
        if result.returncode != 0:
            print(f"  ERROR: curl failed with code {result.returncode}: {result.stderr.decode()[:200]}")
            return None
        
        if len(result.stdout) == 0:
            print(f"  ERROR: Empty download")
            return None
        
        # Compute hash
        hash_result = subprocess.run(
            ['sha512sum'],
            input=result.stdout,
            capture_output=True
        )
        
        if hash_result.returncode != 0:
            print(f"  ERROR: sha512sum failed")
            return None
        
        sha512 = hash_result.stdout.decode().strip().split()[0]
        print(f"  SHA512: {sha512}")
        return filename, sha512
        
    except subprocess.TimeoutExpired:
        print(f"  ERROR: Download timeout")
        return None
    except Exception as e:
        print(f"  ERROR: {e}")
        return None


def write_sources_file(pkg_dir: Path, filename: str, sha512: str):
    """Write or update a sources file."""
    sources_file = pkg_dir / "sources"
    line = f"SHA512 ({filename}) = {sha512}\n"
    
    if sources_file.exists():
        # Read existing content
        with open(sources_file) as f:
            content = f.read()
        
        # Check if this filename already exists
        if filename in content:
            print(f"  Updating existing entry for {filename}")
            # Replace existing line
            lines = content.splitlines()
            new_lines = []
            for l in lines:
                if filename in l and l.startswith("SHA512"):
                    new_lines.append(line.strip())
                else:
                    new_lines.append(l)
            content = '\n'.join(new_lines) + '\n'
        else:
            print(f"  Adding new entry for {filename}")
            content += line
    else:
        print(f"  Creating new sources file with {filename}")
        content = line
    
    with open(sources_file, 'w') as f:
        f.write(content)


def process_package(pkg_dir: Path) -> bool:
    """Process a single package directory."""
    print(f"\nProcessing: {pkg_dir.name}")
    
    spec_files = list(pkg_dir.glob("*.spec"))
    spec_files = [s for s in spec_files if 'bootstrap' not in s.name and 'rawhide' not in s.name]
    
    if not spec_files:
        print("  No spec file found")
        return False
    
    spec = spec_files[0]
    macros, sources = parse_spec_macros(spec)
    
    if not sources:
        print("  No Source URLs found")
        return False
    
    # For each Source URL, download and hash
    for source_url in sources:
        expanded_url = expand_macros(source_url, macros)
        print(f"  Source: {expanded_url}")
        
        result = download_and_hash(expanded_url)
        if result:
            filename, sha512 = result
            write_sources_file(pkg_dir, filename, sha512)
        else:
            print(f"  FAILED to download/hash: {expanded_url}")
            return False
    
    return True


def main():
    # Packages from the issue that need hashes
    # These are the 73 built specs across xfce-wayland, deps, gnome-49, gnome-50, gnome-51
    
    missing_packages = [
        # From xfce-wayland (34 packages)
        "exo", "garcon", "gtk-layer-shell", "gtkgreet", "libxfce4ui", "libxfce4util",
        "libxfce4windowing", "mousepad", "ristretto", "thunar", "tumbler",
        "wlr-protocols", "xfce4-appfinder", "xfce4-clipman-plugin", "xfce4-cpugraph-plugin",
        "xfce4-datetime-plugin", "xfce4-dev-tools", "xfce4-genmon-plugin", "xfce4-netload-plugin",
        "xfce4-notifyd", "xfce4-panel", "xfce4-power-manager", "xfce4-pulseaudio-plugin",
        "xfce4-screenshooter", "xfce4-sensors-plugin", "xfce4-session", "xfce4-settings",
        "xfce4-taskmanager", "xfce4-terminal", "xfce4-wayland", "xfce4-weather-plugin",
        "xfce4-whiskermenu-plugin", "xfconf", "xfdesktop", "xfwl4",
        
        # From deps (13 packages)
        "colord-gtk", "flatpak", "fprintd", "gdk-pixbuf2", "glycin", "graphene",
        "gtk4", "libepoxy", "libnotify", "librsvg", "pango", "pipewire", "tecla",
        
        # From gnome-49 (6 packages)
        "fontconfig", "gnome-desktop3", "gnome-shell", "gsettings-desktop-schemas",
        "gtk3", "libadwaita",
        
        # From gnome-50 (4 packages)
        "gdm", "gjs", "glib2", "gnome-control-center", "gnome-settings-daemon",
        "mutter", "nautilus", "xdg-desktop-portal-gnome",
        
        # From gnome-51 (1 package)
        "xdg-desktop-portal",
    ]
    
    # Stale packages (need updating)
    stale_packages = [
        ("src/deps/mozjs140", "firefox-140.13.0esr.source.tar.xz"),
        ("src/deps/fontconfig", "fontconfig-2.17.0.tar.xz"),
        ("src/deps/gi-docgen", "gi-docgen-2026.1.tar.bz2"),
        ("src/gnome-49/gnome-shell", "gnome-shell-49.5.tar.xz"),
        ("src/gnome-50/gdm", "gdm-50.0.tar.xz"),
        ("src/gnome-50/gjs", "gjs-1.88.0.tar.xz"),
        ("src/gnome-50/glib2", "glib-2.88.0.tar.xz"),
        ("src/gnome-50/gnome-control-center", "gnome-control-center-50.0.tar.xz"),
        ("src/gnome-50/gnome-settings-daemon", "gnome-settings-daemon-50.0.tar.xz"),
        ("src/gnome-50/gsettings-desktop-schemas", "gsettings-desktop-schemas-50.0.tar.xz"),
        ("src/gnome-50/libadwaita", "libadwaita-1.9.0.tar.xz"),
        ("src/gnome-50/mutter", "mutter-50.0.tar.xz"),
        ("src/gnome-50/nautilus", "nautilus-50.0.tar.xz"),
        ("src/gnome-50/xdg-desktop-portal-gnome", "xdg-desktop-portal-gnome-50.0.tar.xz"),
        ("src/gnome-51/xdg-desktop-portal", "xdg-desktop-portal-1.22.1.tar.xz"),
    ]
    
    print("=== Processing packages missing sources files ===")
    for pkg_name in missing_packages:
        # Find the package directory
        pkg_dirs = list(REPO_ROOT.glob(f"src/*/{pkg_name}"))
        if not pkg_dirs:
            print(f"WARNING: {pkg_name} not found")
            continue
        pkg_dir = pkg_dirs[0]
        process_package(pkg_dir)
    
    print("\n=== Processing stale sources entries ===")
    for pkg_rel_path, expected_filename in stale_packages:
        pkg_dir = REPO_ROOT / pkg_rel_path
        if not pkg_dir.exists():
            print(f"WARNING: {pkg_rel_path} not found")
            continue
        
        # Process this package to get the new hash
        print(f"\nUpdating stale: {pkg_dir.name}")
        process_package(pkg_dir)


if __name__ == "__main__":
    main()