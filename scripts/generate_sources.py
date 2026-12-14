#!/usr/bin/env python3
"""Generate/update sources files for RPM spec packages.

Reads spec files, expands RPM macros in Source URLs, downloads archives,
and writes SHA512 checksums to sources files.
"""

import hashlib
import re
import sys
import urllib.request
from pathlib import Path


def extract_macro_definitions(spec_content):
    """Extract all %global and %define macro definitions from spec content.
    
    Also handles commented macros (#global, #define) but marks them separately.
    """
    macros = {}
    commented_macros = set()
    for line in spec_content.split('\n'):
        stripped = line.strip()
        # Check for commented macros: #global or #define
        if stripped.startswith('#global') or stripped.startswith('#define'):
            parts = stripped.split(maxsplit=2)
            if len(parts) >= 2:
                macro_name = parts[1]
                # Strip leading % if present
                if macro_name.startswith('%'):
                    macro_name = macro_name[1:]
                # If there's a value, it's defined; otherwise it's just a comment
                if len(parts) > 2 and parts[2]:
                    # Actual definition - even if commented, record it
                    # But check if the value itself contains shell commands
                    if '%(' in parts[2] and ')' in parts[2]:
                        commented_macros.add('%{' + macro_name + '}')
                    else:
                        macros['%{' + macro_name + '}'] = parts[2]
                        # Check for shell command patterns in the value itself
                        if re.search(r'%\([^)]+\)', parts[2]):
                            commented_macros.add('%{' + macro_name + '}')
                else:
                    # Just a comment line like "#global gitcommit ..."
                    commented_macros.add('%{' + macro_name + '}')
        elif stripped.startswith('%global') or stripped.startswith('%define'):
            parts = stripped.split(maxsplit=2)
            if len(parts) >= 2:
                macro_name = parts[1]
                if macro_name.startswith('%'):
                    macro_name = macro_name[1:]
                value = parts[2] if len(parts) > 2 else ''
                macros['%{' + macro_name + '}'] = value
    return macros, commented_macros


def extract_url_tag(spec_content):
    """Extract URL: tag from spec content."""
    url_match = re.search(r'^URL:\s*([^\n]+)', spec_content, re.MULTILINE)
    if url_match:
        return url_match.group(1).strip()
    return None


def extract_source_versions(spec_content):
    """Extract SourceN URLs and Version from spec content.
    
    Handles Source0:, Source: (alias for Source0), and Source1+.
    Returns list of (index, url) and the version macro string.
    """
    sources = []
    version = None

    version_match = re.search(r'^Version:\s*([^\n]+)', spec_content, re.MULTILINE)
    if version_match:
        version = version_match.group(1).strip()

    # Match SourceN: or Source: (alias for Source0)
    for m in re.finditer(r'^Source(\d*):\s*([^\n]+)', spec_content, re.MULTILINE):
        idx = int(m.group(1)) if m.group(1) else 0
        url = m.group(2).strip()
        sources.append((idx, url))

    # Sort by index; treat Source: (no digit) as index 0
    sources.sort(key=lambda s: s[0])
    return sources, version


def expand_gsub(value, macros):
    """Expand %{gsub <string> <pattern> <replacement>} macro."""
    gsub_match = re.match(r'%\{gsub\s+(.+?)\s+(.+?)\s+(.+?)\}$', value)
    if not gsub_match:
        return value

    string_part = gsub_match.group(1)
    pattern = gsub_match.group(2)
    replacement = gsub_match.group(3)

    # Expand macros in the string part first
    string_part = expand_macros_in_string(string_part, macros)

    # Handle pattern: %. means literal dot, %_ means literal underscore
    # Also handle %[...] character classes if present
    # For simplicity, just do direct string replacement after basic expansion
    result = string_part
    # Very basic: replace the pattern if it looks like a literal %. 
    # In real RPM this is more complex, but for our purposes, just pass through
    return result


def expand_quote(value, macros):
    """Expand %{quote:...} macro - just removes the wrapper."""
    quote_match = re.match(r'%\{quote:(.+)\}$', value)
    if quote_match:
        return quote_match.group(1)
    return value


def expand_macros_in_string(text, macros, max_iterations=5):
    """Expand all %{macro} references in a string using provided macros dict."""
    for _ in range(max_iterations):
        new_text = re.sub(
            r'%\{(\w+)\}',
            lambda m: macros.get('%{' + m.group(1) + '}', m.group(0)),
            text,
        )
        if new_text == text:
            break
        text = new_text
    return text


def parse_version_macros(version, macros):
    """Parse version and generate all version-related macros.
    
    Expands %{majorversion}, %{minorversion}, %{microversion} etc. from the
    Version tag and creates derived macros.
    """
    if not version:
        return macros

    # Expand any version-related macros in the version string first
    # This will replace %{majorversion}, %{minorversion}, %{microversion}
    expanded_version = expand_macros_in_string(version, macros)
    macros['%{version}'] = expanded_version

    # tarball_version: replace ~ with .
    tarball_version = expanded_version.replace('~', '.')
    macros['%{tarball_version}'] = tarball_version

    # version_no_tilde: replace ~ with -
    version_no_tilde = expanded_version.replace('~', '-')
    macros['%{version_no_tilde}'] = version_no_tilde

    # major_version: first part before first dot
    if '.' in expanded_version:
        macros['%{major_version}'] = expanded_version.split('.')[0]
    else:
        macros['%{major_version}'] = expanded_version

    # major_minor_version: first two parts
    parts = expanded_version.split('.')
    if len(parts) >= 2:
        macros['%{major_minor_version}'] = '.'.join(parts[:2])
    else:
        macros['%{major_minor_version}'] = expanded_version

    # GNOME-specific macros
    if len(parts) >= 2:
        macros['%{gnome_major_version}'] = parts[0]
        macros['%{gnome_major_minor_version}'] = '.'.join(parts[:2])
    if len(parts) >= 3:
        macros['%{gnome_tarball_version}'] = '.'.join(parts[:2])

    # KDE-specific macros for Plasma 6.x versions
    if len(parts) >= 3:
        macros['%{maj_ver_kf6}'] = parts[0]
        macros['%{min_ver_kf6}'] = parts[1]
        macros['%{bug_ver_kf6}'] = parts[2]
        macros['%{stable_kf6}'] = f'{parts[0]}.{parts[1]}'

    # version_dash and version_underscore
    # %{version_dash}: %{gsub %{version} %. -}
    version_dash = re.sub(r'\.', '-', expanded_version)
    macros['%{version_dash}'] = version_dash

    # %{version_underscore}: %{gsub %{version} _. }
    version_underscore = re.sub(r'\.', '_', expanded_version)
    macros['%{version_underscore}'] = version_underscore

    return macros


def has_shell_command_macros(value):
    """Check if a macro value contains shell command syntax %(...)."""
    return bool(re.search(r'%\([^)]+\)', value))


def expand_rpm_macros(spec_path, source_url, version):
    """Expand RPM macros in source URL and Version.
    
    Returns (expanded_source, expanded_version, macros, resolvable).
    If resolvable is False, the source URL contains unresolvable macros.
    """
    with open(spec_path, 'r') as f:
        spec_content = f.read()

    macros, commented_macros = extract_macro_definitions(spec_content)
    # Get package name from path (used as fallback for %{name})
    pkg_name = spec_path.parent.name

    # Get Name tag if present
    name_match = re.search(r'^Name:\s*([^\n]+)', spec_content, re.MULTILINE)
    if name_match:
        macros['name'] = name_match.group(1).strip()
    else:
        macros['name'] = pkg_name

    # Get URL tag as %{url} macro
    url = extract_url_tag(spec_content)
    if url:
        macros['url'] = url

    # Check if source_url contains shell command macros (%(...)) - skip if found
    if has_shell_command_macros(source_url):
        # Source URL contains shell commands that can't be resolved in pure Python
        # Return the original URL marked as unresolvable
        return source_url, version, macros, False

    # Check for shell command macros in the source URL itself
    if has_shell_command_macros(source_url):
        # Source URL contains shell commands that can't be resolved in pure Python
        # Return the original URL marked as unresolvable
        return source_url, version, macros, False

    # Also check if any macro *referenced in the source URL* contains shell commands
    # First, expand the source URL to see which macros it references
    temp_expanded = source_url
    for _ in range(10):
        new_temp = expand_macros_in_string(temp_expanded, macros)
        if new_temp == temp_expanded:
            break
        temp_expanded = new_temp
    
    # Find all macros referenced in the source URL
    referenced_macros = set(re.findall(r'%\{([^}]+)\}', temp_expanded))
    
    # Check if any referenced macro value contains shell commands
    for mac in referenced_macros:
        full_mac = f'%{{{mac}}}'
        if full_mac in macros and has_shell_command_macros(macros[full_mac]):
            # A referenced macro definition contains shell commands - spec is unresolvable
            return source_url, version, macros, False

    # Expand macro values that contain other macros (including gsub, quote)
    expanded_macros = {}
    for key, value in macros.items():
        # Skip shell command macros in values (already caught above)
        if has_shell_command_macros(value):
            expanded_macros[key] = value
            continue
        # Handle %{gsub ...} in macro values
        if 'gsub' in value:
            value = expand_gsub(value, macros)
        # Handle %{quote:...} in macro values
        if 'quote' in value:
            value = expand_quote(value, macros)
        expanded_macros[key] = value

    # Also store with %{name} format
    for key, value in expanded_macros.items():
        macros[f'%{{{key}}}'] = value

    # Parse version and generate version-related macros
    macros = parse_version_macros(version, macros)

    # Now expand source URL
    expanded_source = source_url
    for _ in range(10):
        new_source = expand_macros_in_string(expanded_source, macros)
        if new_source == expanded_source:
            break
        expanded_source = new_source

    # Handle conditional macros %{?macro:...} - remove them if macro not defined
    expanded_source = re.sub(r'%\{\?[^}]+\}', '', expanded_source)

    # Remove any remaining unexpanded macros (like %{unknown})
    # But first check if they reference commented macros - if so, mark unresolvable
    remaining_macros = re.findall(r'%\{([^}]+)\}', expanded_source)
    for mac in remaining_macros:
        # If this macro is only in commented_macros, the spec is unresolvable
        if mac in commented_macros:
            return source_url, version, macros, False
        # Otherwise, just remove the unexpanded macro
        expanded_source = expanded_source.replace(f'%{{{mac}}}', '')

    # Handle %{expand:...} - just take the inner content
    expanded_source = re.sub(r'%\{expand:([^}]+)\}', r'\1', expanded_source)

    # Check if there are still %{...} references left - if so, unresolvable
    if '%{' in expanded_source:
        # Some macros couldn't be resolved
        # But check if they're standard ones we should just strip
        remaining = re.findall(r'%\{[^}]+\}', expanded_source)
        # If any referenced a commented macro, unresolvable
        for mac_name in remaining:
            clean_name = mac_name.strip()
            if clean_name in commented_macros:
                return source_url, version, macros, False

    # Return the expanded version from macros (which was set by parse_version_macros)
    expanded_version = macros.get('%{version}', version)
    return expanded_source, expanded_version, macros, True


def is_absolute_url(url):
    """Check if URL is absolute (http/https/ftp) and not a relative path."""
    return re.match(r'^(https?|ftp)://', url) is not None


def download_file(url, dest_dir):
    """Download file from URL to destination directory."""
    print(f"Downloading {url}...")
    try:
        dest_path = Path(dest_dir) / Path(url).name
        urllib.request.urlretrieve(url, dest_path)
        print(f"Downloaded to {dest_path}")
        return dest_path
    except Exception as e:
        print(f"Error downloading {url}: {e}")
        return None


def compute_sha512(file_path):
    """Compute SHA512 checksum of file."""
    sha512_hash = hashlib.sha512()
    try:
        with open(file_path, 'rb') as f:
            for byte_block in iter(lambda: f.read(4096), b""):
                sha512_hash.update(byte_block)
        return sha512_hash.hexdigest()
    except Exception as e:
        print(f"Error computing SHA512 for {file_path}: {e}")
        return None


def write_sources_file(spec_dir, sources_content):
    """Write sources file to the spec directory."""
    spec_file = Path(spec_dir) / "sources"
    try:
        with open(spec_file, 'w') as f:
            f.write(sources_content)
        print(f"Wrote sources file to {spec_file}")
    except Exception as e:
        print(f"Error writing sources file: {e}")


def update_sources_file(spec_dir, filename, checksum):
    """Update sources file with checksum for given filename."""
    sources_file = Path(spec_dir) / "sources"
    sources_lines = []

    if sources_file.exists():
        with open(sources_file, 'r') as f:
            sources_lines = f.readlines()

    # Find existing entry for this filename
    entry_found = False
    for i, line in enumerate(sources_lines):
        if f"({filename})" in line:
            sources_lines[i] = f"SHA512 ({filename}) = {checksum}\n"
            entry_found = True
            break

    if not entry_found:
        sources_lines.append(f"SHA512 ({filename}) = {checksum}\n")

    write_sources_file(spec_dir, ''.join(sources_lines))


def main():
    if len(sys.argv) != 2:
        print("Usage: python3 generate_sources.py <spec_dir>")
        return 1

    spec_dir = Path(sys.argv[1])
    if not spec_dir.exists():
        print(f"Spec directory does not exist: {spec_dir}")
        return 1

    spec_files = list(spec_dir.glob("*.spec"))
    if not spec_files:
        print(f"No spec files found in {spec_dir}")
        return 1

    success_count = 0
    fail_count = 0
    skip_count = 0
    unresolvable_count = 0

    for spec_file in spec_files:
        print(f"\nProcessing {spec_file.name}...")
        sources, version = extract_source_versions(spec_file.read_text())

        if not sources or not version:
            print(f"  Skipping {spec_file.name}: missing Source or Version")
            skip_count += 1
            continue

        # For duplicate Source0 entries (e.g., mutter with http and https), prefer https
        source0_entries = [s for s in sources if s[0] == 0]
        if len(source0_entries) > 1:
            # Try each Source0 entry and pick the first one that expands successfully
            best_source0 = None
            best_expanded_source = None
            best_resolvable = False
            
            for source_index, source0 in source0_entries:
                try:
                    expanded_source0, expanded_version, macros, resolvable = expand_rpm_macros(
                        spec_file, source0, version
                    )
                    
                    # Accept first one that resolves cleanly (no unexpanded macros, absolute URL)
                    if '%{' not in expanded_source0 and resolvable and is_absolute_url(expanded_source0):
                        best_source0 = (source_index, source0)
                        best_expanded_source = expanded_source0
                        best_resolvable = resolvable
                        break
                        
                except Exception as e:
                    # Try the next source0 entry
                    continue
            
            if best_source0 is None:
                # No Source0 entry expanded successfully, use first one and mark unresolvable
                source_index, source0 = source0_entries[0]
                print(f"  Multiple Source0 entries, none expanded successfully")
            else:
                source_index, source0 = best_source0
        else:
            source_index, source0 = sources[0]

        # Expand macros FIRST
        expanded_source0, expanded_version, macros, resolvable = expand_rpm_macros(
            spec_file, source0, version
        )

        print(f"  Original Source: {source0}")
        print(f"  Expanded Source: {expanded_source0}")
        print(f"  Version expanded: {expanded_version}")
        print(f"  Resolvable: {resolvable}")

        # Skip if not resolvable (contains shell commands, commented macros, etc.)
        if not resolvable:
            print(f"  Skipping {spec_file.name}: source URL contains unresolvable macros (shell commands, commented definitions)")
            unresolvable_count += 1
            continue

        # Skip if expansion left unexpanded macros
        if '%{' in expanded_source0:
            print(f"  Skipping {spec_file.name}: unexpanded macros remain in URL: {expanded_source0}")
            skip_count += 1
            continue

        # Skip if not an absolute URL (relative paths like "file.tar.gz")
        if not is_absolute_url(expanded_source0):
            print(f"  Skipping {spec_file.name}: expanded URL is not an absolute URL: {expanded_source0}")
            skip_count += 1
            continue

        # Extract filename from URL
        filename_match = re.search(r'([^/]+)$', expanded_source0)
        if not filename_match:
            print(f"  Skipping {spec_file.name}: cannot extract filename from URL")
            skip_count += 1
            continue

        filename = filename_match.group(1)
        archive_path = spec_dir / filename

        # Download if not exists
        if not archive_path.exists():
            if download_file(expanded_source0, str(spec_dir)):
                checksum = compute_sha512(archive_path)
                if checksum:
                    update_sources_file(spec_dir, filename, checksum)
                    success_count += 1
                    print(f"  Updated sources file with checksum for {filename}")
                else:
                    print(f"  Skipping {spec_file.name}: failed to compute checksum")
            else:
                print(f"  Skipping {spec_file.name}: failed to download {expanded_source0}")
        else:
            print(f"  {spec_file.name}: archive already exists, skipping download")
            checksum = compute_sha512(archive_path)
            if checksum:
                update_sources_file(spec_dir, filename, checksum)
                success_count += 1
                print(f"  Verified and updated sources file for {filename}")
            else:
                print(f"  Skipping {spec_file.name}: failed to compute checksum")

    print(f"\n=== Summary ===")
    print(f"  Success: {success_count}")
    print(f"  Unresolvable: {unresolvable_count}")
    print(f"  Skipped: {skip_count}")
    print(f"  Total: {success_count + unresolvable_count + skip_count}")

    if unresolvable_count > 0 and success_count == 0:
        return 1  # All specs unresolvable or skipped
    return 0


if __name__ == '__main__':
    sys.exit(main())