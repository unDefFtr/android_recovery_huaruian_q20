#!/usr/bin/env bash
# Run on a trusted workstation with git-lfs and an authenticated CNB CLI.
set -euo pipefail
umask 077
command -v cnb >/dev/null
git lfs version
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export GIT_CONFIG_GLOBAL="$work/gitconfig" GIT_TERMINAL_PROMPT=0
# git-sync treats even the string "false" as force in push mode.
unset PLUGIN_FORCE PLUGIN_SSH_KEY PLUGIN_PASSWORD PLUGIN_USERNAME PLUGIN_FETCH_OPTIONS PLUGIN_BRANCH PLUGIN_PUSH_TAGS
export PLUGIN_SYNC_MODE=push PLUGIN_AUTH_TYPE=https
git config --global credential.https://cnb.cool.helper '!cnb git-credential'
plugin=ef72fd634719712e1819cf375efaec5834a35cd4
git init -q "$work/plugin"
git -C "$work/plugin" fetch -q --no-tags --depth=1 https://cnb.cool/cnb/plugins/tencentcom/git-sync.git "$plugin"
git -C "$work/plugin" checkout -q --detach "$plugin"
refs() { git ls-remote --symref "$1" HEAD 'refs/heads/*' 'refs/tags/*' | LC_ALL=C sort; }
kind=recovery
src=https://github.com/unDefFtr/android_${kind}_huaruian_q20.git
export PLUGIN_TARGET_URL=https://cnb.cool/unDefFtr/android-${kind}-huaruian-q20.git
git clone -q "$src" "$work/src"
cd "$work/src"
git remote set-url --push origin DISABLED
# The CNB credential helper only authenticates configured remotes.
git remote add mirror "$PLUGIN_TARGET_URL"
refs origin > "$work/expected"
refs mirror > "$work/existing"
if [[ ! -s $work/existing ]]; then
    PLUGIN_BRANCH=$(git branch --show-current) sh "$work/plugin/entrypoint.sh"
fi
git for-each-ref --format='%(refname:strip=3)' refs/remotes/origin | while read -r branch; do
    if [[ $branch != HEAD && $branch != "$(git branch --show-current)" ]]; then
        git branch --no-track "$branch" "refs/remotes/origin/$branch"
    fi
done
PLUGIN_PUSH_TAGS=true sh "$work/plugin/entrypoint.sh"
refs "$PLUGIN_TARGET_URL" > "$work/result"
diff -u "$work/expected" "$work/result"
echo "Verified GitHub -> CNB: $kind"
