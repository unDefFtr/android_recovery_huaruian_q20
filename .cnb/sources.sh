#!/usr/bin/env bash
# Executed from the checkout root. Keep the repo object cache outside the device tree.
set -euo pipefail
site=$PWD/.cnb
root=$PWD/bench
export LC_ALL=C TZ=UTC GIT_TERMINAL_PROMPT=0 GIT_CEILING_DIRECTORIES=$root
export HOME=$root/home GIT_CONFIG_GLOBAL=$root/home/.gitconfig
unset CNB_TOKEN CNB_PWD CNB_TOKEN_USER_NAME CNB_DOCKER_PASSWORD TWINE_PASSWORD
[[ $(git rev-parse HEAD) == "${CNB_COMMIT:?}" ]]
lock=$PWD/fox-16.0.lock.xml
locksha=5ad085ce910ca3c4d8dde5ead95d6a8bec341dbc4631f3d532d021df995af6d2
top=$root/fox
flags=(-j4)
init=()
meta=$top/.repo
mkdir -p "$HOME" "$top"
cd "$root"
[[ ! -e $top/out && ! -e $top/build ]]
echo "$locksha  $lock" | sha256sum -c -
if [[ -f $meta/q20-verified ]]; then
    [[ $(cat "$meta/q20-verified") == "$locksha" ]]
    echo Q20_CACHE_HIT
else
    echo Q20_CACHE_MISS
fi
git config --global user.name 'Q20 CI'
git config --global user.email 'ci@localhost'
git config --global http.version HTTP/1.1
if [[ ! -e $meta/repo ]]; then
    git clone -q --depth=1 -b v2.73 https://gerrit.googlesource.com/git-repo "$meta/repo"
fi
[[ $(git -C "$meta/repo" rev-parse HEAD) == d7c431b9968d928373fe9b463a51d304d3b2c48a ]]
if [[ ! -e $meta/manifests/default.xml ]]; then
    (cd "$top"; .repo/repo/repo init --standalone-manifest --depth=1 -u "file://$lock" "${init[@]}")
fi
cmp "$meta/manifests/default.xml" "$lock"
cp "$GIT_CONFIG_GLOBAL" "$HOME/origin.gitconfig"
python3 "$site/route.py" "$lock" "$site/google-only.txt"
start=$SECONDS
sync_tree() {
    (cd "$top"; .repo/repo/repo sync "${flags[@]}" -c --no-tags --no-clone-bundle \
        --retry-fetches=2 --no-manifest-update --optimized-fetch)
}
if ! sync_tree >sync.log 2>&1; then
    tail -20 sync.log
    echo Q20_ORIGIN_FALLBACK
    mv "$HOME/origin.gitconfig" "$GIT_CONFIG_GLOBAL"
    sync_tree
fi
echo "Q20_TIME sync $((SECONDS-start))"
python3 "$site/locked.py" "$lock" "$top" 391
echo "$locksha" > "$meta/q20-verified"
