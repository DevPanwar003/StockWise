#!/bin/sh
# Copy only shared libraries absent from the runtime base, with their Debian package metadata.
set -eu

base=$1
root=$2
prefix=/usr/local
mkdir -p "$root/var/lib/dpkg/status.d"
manifest=$(mktemp)
trap 'rm -f "$manifest"' EXIT

ldd "$prefix/bin/python3.12" > "$manifest"
find "$prefix/lib" -type f \( -name '*.so' -o -name '*.so.*' \) -exec ldd '{}' ';' >> "$manifest"
if grep -q '=> not found' "$manifest"; then
    grep '=> not found' "$manifest" >&2
    exit 1
fi

awk '/=> \// {print $3} /^[[:space:]]*\// {print $1}' "$manifest" | sort -u |
while IFS= read -r library; do
    case "$library" in "$prefix"/*) continue ;; esac
    # /lib is an alias for /usr/lib on both Debian Trixie bases. Keep the SONAME.
    path=$(printf '%s\n' "$library" | sed -e 's|^/lib/|/usr/lib/|' -e 's|^/lib64/|/usr/lib64/|')
    if [ -e "$base$path" ]; then
        continue
    fi
    package=$(dpkg-query -S "$path" | sed -n '1s/:.*//p')
    if [ -z "$package" ]; then
        printf 'Unknown Debian library owner: %s\n' "$path" >&2
        exit 1
    fi
    install -D -m 0644 "$library" "$root$path"
    dpkg-query -s "$package" > "$root/var/lib/dpkg/status.d/$package"
    printf 'Runtime library: %s (%s)\n' "$path" "$package"
done

# The upstream runtime can lag the Debian security mirror. Keep the OpenSSL libraries
# and provider modules together, using the updated package record for scanning.
ssl_package=libssl3t64
ssl_base="$base/var/lib/dpkg/status.d/$ssl_package"
if [ -f "$ssl_base" ]; then
    current=$(sed -n 's/^Version: //p' "$ssl_base")
    patched=$(dpkg-query -W -f='${Version}' "$ssl_package")
    if dpkg --compare-versions "$patched" gt "$current"; then
        dpkg-query -L "$ssl_package" | while IFS= read -r path; do
            case "$path" in
                /usr/lib/*) if [ -f "$path" ]; then cp -a --parents "$path" "$root"; fi ;;
            esac
        done
        dpkg-query -s "$ssl_package" > "$root/var/lib/dpkg/status.d/$ssl_package"
        binary=$(dpkg-query -W -f='${binary:Package}' "$ssl_package")
        awk '$2 ~ /^usr\/lib\//' "/var/lib/dpkg/info/$binary.md5sums" > "$root/var/lib/dpkg/status.d/$ssl_package.md5sums"
        printf 'Runtime OpenSSL package: %s -> %s\n' "$current" "$patched"
    fi
fi
