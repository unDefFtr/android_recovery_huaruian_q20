#!/usr/bin/env bash
# Run Android host prebuilts in a private FHS namespace.
set -eu
cd "$(dirname "$0")"
libs=/run/current-system/sw/share/nix-ld/lib
loader=$(readlink -f "$libs/ld.so")
# Ninja drops LD_LIBRARY_PATH. Expose host libraries on the loader's built-in
# secondary search path only inside this private mount namespace.
fallback=$(grep -aoE '/nix/store/[a-z0-9]+-xgcc-[^/]+-libgcc/lib/' "$loader" | head -1)
export FOX_TOP=$(realpath "${FOX_TOP:-$PWD/upstream/fox_16.0}")
for cmd in python3 debugfs openssl bwrap readelf cpio rsync git; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd in PATH" >&2; exit 1; }
done
exec bwrap --unshare-net --ro-bind /nix /nix --ro-bind /run/current-system/sw /run/current-system/sw --ro-bind /etc /etc \
    --ro-bind /run/current-system/sw/bin /usr/bin \
    --bind "$PWD" "$PWD" --bind "$FOX_TOP" "$FOX_TOP" --chdir "$PWD" \
    --dev /dev --proc /proc --ro-bind /sys /sys \
    --tmpfs /tmp --dir /tmp/x --symlink "$loader" /tmp/x/ld-linux-x86-64.so.2 \
    --ro-bind /run/current-system/sw/bin /bin \
    --ro-bind /run/current-system/sw/bin /no-such-path \
    --ro-bind "$(dirname "$loader")" /lib64 --ro-bind "$libs" /lib --ro-bind "$libs" /usr/lib \
    --ro-bind "$libs" "$fallback" \
    --setenv HOME /tmp --setenv TMPDIR /tmp --setenv LC_ALL C \
    -- bash build.sh "$@"
