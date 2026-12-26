#!/system/bin/sh
# OrangeFox update-binary: API version, UI pipe, ZIP path.
set -eu
umask 077
pipe=/proc/self/fd/$2
ui() { printf 'ui_print %s\nui_print\n' "$*" > "$pipe"; }
abort() { ui "$*"; exit 1; }
show_result() {
    case $1 in
        q20_selected)
            ui "OrangeFox 已安装到 $target 槽。"
            ui "下次将从 $target 槽启动，无需手动切槽。"
            ;;
        q20_staged)
            ui "OrangeFox 已安装到 $target 槽，但该槽未启用。"
            ui "请按 ROM 的要求完成安装，再切换到 $target 槽。"
            ;;
        q20_charge) abort '请连接 USB 电源，电量充足后重试。' ;;
        q20_not_bootable)
            ui "无法确认本次更新的目标是 $target 槽，未写入。"
            abort '请在 A/B 系统包刷入成功后、重启前安装此 ZIP。'
            ;;
        q20_incompatible) abort "$target 槽的启动镜像不兼容或已安装 OrangeFox，未写入。" ;;
        q20_update) abort '系统更新或快照操作未完成，无法安装。' ;;
        q20_write_error) abort "写入校验失败。请勿重启，先恢复 $target 槽的原始启动镜像。" ;;
        q20_activation_error) abort "已写入 $target 槽，但无法确认下次启动槽。请先检查槽位设置，不要重启。" ;;
        *) abort '无法确认安装结果，请查看 /tmp/recovery.log。' ;;
    esac
}
case $(getprop ro.boot.slot_suffix) in
    _a) running=A; target=B ;;
    _b) running=B; target=A ;;
    *) abort '无法确定当前启动槽，未写入。' ;;
esac
ui "当前 Recovery 从 $running 槽启动。"
ui "正在检查 $target 槽的启动镜像…"
dir=$(mktemp -d /tmp/q20-fox.XXXXXXXX)
trap 'rm -rf "$dir"' EXIT
unzip -oq "$3" 'q20/*' -d "$dir" || abort '无法解压安装包。'
cd "$dir/q20"
sha256sum -c files.sha256 >&2 || abort '安装文件校验失败。'
chmod 700 install
status=0
result=$(./install --after-rom "$target" "$PWD") || status=$?
show_result "$result"
exit "$status"
