#!/usr/bin/env bash
set -euo pipefail
umask 022
site=$PWD/.cnb
export LC_ALL=C TZ=UTC GIT_TERMINAL_PROMPT=0 USE_CCACHE=0 JOBS=16
export DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1
: "${CNB_TOKEN:?}" "${Q20_RUN:?}" "${CNB_COMMIT:?}"
[[ $CNB_REPO_SLUG == unDefFtr/android-recovery-huaruian-q20 && $CNB_BRANCH == fox_16.0 ]]
[[ $(git rev-parse HEAD) == "$CNB_COMMIT" ]]
root=$PWD/bench
mkdir -p "$root"
cd "$root"
export FOX_TOP=$root/fox HOME=$root/home
export GIT_CEILING_DIRECTORIES="$root" GIT_CONFIG_GLOBAL="$HOME/.gitconfig"
mkdir -p "$FOX_TOP" "$HOME"
mkdir results
[[ ! -e $FOX_TOP/out && ! -e $FOX_TOP/build && ! -e device ]]
# Do not forward the CI token into the Android build or Git clients.
token=$CNB_TOKEN
unset CNB_TOKEN CNB_PWD CNB_DOCKER_PASSWORD CNB_TOKEN_USER_NAME TWINE_PASSWORD
assets() { CNB_TOKEN="$token" python3 "$site/assets.py" "$@"; }
assets check
start=$SECONDS
stage=setup
stats() {
    printf 'Q20_TIME %s %d\n' "$stage" "$((SECONDS-start))" | tee -a results/metrics.txt
    stage=$1; start=$SECONDS
    df -B1 . |tail -1 |tee -a results/metrics.txt
    if [[ -r /sys/fs/cgroup/memory/memory.stat ]]; then
        grep -E '^(total_rss|total_cache|total_rss_huge) ' /sys/fs/cgroup/memory/memory.stat |tee -a results/metrics.txt
    fi
}
trap 'echo "Q20_FAILURE phase=$stage line=$LINENO elapsed=$SECONDS"; df -h .; exit 1' ERR
printf 'Q20_ENV cpus=%s jobs=%s\n' "$(nproc)" "$JOBS" |tee results/metrics.txt
for f in /sys/fs/cgroup/{cpu/cpu.cfs_quota_us,cpu/cpu.cfs_period_us,memory/memory.limit_in_bytes,cpu.max,memory.max}; do
    if [[ -r $f ]]; then echo "$f $(cat "$f")" | tee -a results/metrics.txt; fi
done
df -h .; df -i .
apt-get -o Acquire::Retries=3 update -qq
apt-get -o Acquire::Retries=3 install -y --no-install-recommends -qq bc binutils bison build-essential cpio e2fsprogs file flex gperf libelf-dev libncurses-dev libssl-dev libxml2-utils lz4 openssl patch rsync time unzip xz-utils zip zlib1g-dev >apt.log || { tail -20 apt.log; exit 1; }
mkdir device
git -C "$site/.." archive "$CNB_COMMIT" | tar -x -C device
stats sources
(cd "$site/.." && bash .cnb/sources.sh) | tee -a results/metrics.txt
stats inputs
mkdir device/inputs
assets get device/inputs/stock-boot_a.img device/inputs/stock-vendor_a.img
(cd device/inputs; sha256sum -c "$site/stock.sha256")
stats fbe
/usr/bin/time -f 'Q20_BUILD seconds=%e user=%U system=%S max_rss_KiB=%M' -o results/time.txt bash device/build.sh fbe 2>&1 | tee compile.log | awk '/^\[ *[0-9]+%/ {if(++n%500==0){print substr($0,1,150);fflush()}}' || {
    grep -m4 -A4 -E '^FAILED:|error:|^fatal:|Error:|^ninja: build stopped' compile.log |cut -c1-400 || true
    tail -28 compile.log |cut -c1-340
    exit 1
}
cat results/time.txt | tee -a results/metrics.txt
tail -8 compile.log |cut -c1-240
stats verify_package
bash device/build.sh verify-fbe
(cd device/out/OrangeFox-q20-fbe; sha256sum -c SHA256SUMS; cat SHA256SUMS) | tee -a results/metrics.txt
for f in /sys/fs/cgroup/{memory/memory.max_usage_in_bytes,memory/memory.failcnt,memory.peak,memory.events}; do
    if [[ -r $f ]]; then echo "$f $(cat "$f")" | tee -a results/metrics.txt; fi
done
du -sB1 "$FOX_TOP/out" "$FOX_TOP/.repo" "$FOX_TOP" device/out/OrangeFox-q20-fbe |tee -a results/metrics.txt
stats archive
printf 'device=%s\n' "$CNB_COMMIT" >> results/metrics.txt
(cd device/out; tar -cf "$root/OrangeFox-q20-fbe.tar" OrangeFox-q20-fbe)
sha256sum OrangeFox-q20-fbe.tar |tee -a results/metrics.txt
stats upload
assets put OrangeFox-q20-fbe.tar
stats metrics
assets put results/metrics.txt
echo "Q20_SUCCESS elapsed=$SECONDS"
