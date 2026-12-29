# OrangeFox 16 · HuaRuiAn Q20 / PF135

非官方实验移植，MT8788、Himax、A/B、无独立 recovery 分区。支持中文界面、MTK framebuffer 第二页与色序修正、触控、Boot HAL、USB、fastbootd、独立 Installer 和兼容的本地 A/B OTA 保留选项。历史实机验证覆盖物理 B 的正常启动 / Recovery 分流、GUI 本地安装和同会话侧载 Installer；不代表其他固件可用。常规版不支持 MTP 或用户数据解密。另有适用于 A/B 版 LineageOS 的 Data 读写实验版。

## 构建

锁定的 25Q2 Binder 源码与 25Q4 ABI 描述存在指针限定差异；`binder-ndk.patch` 移植 [LineageOS 对应声明和实现](https://github.com/LineageOS/android_frameworks_native/tree/26f530caefb3217766469d9731ee602c83f48e84/libs/binder/ndk)，保留上游 ABI 检查与基准文件。

Linux x86_64 Android 构建环境，Git、repo、Bash、Python 3.11+（lzma）、OpenSSL、e2fsprogs、cpio、rsync、binutils、flex、bison、unzip。不要在已有修改的上游工作树运行。`fox-16.0.lock.xml` 固定实际使用的各项目提交，含 [OrangeFox](https://gitlab.com/OrangeFox/Manifest/-/tree/57c0eb5f6bba9474940d4009cb54388af89ad716)、AOSP、LineageOS、TeamWin、lptools 和 fontTools 4.49.0。不是只锁 manifest 分支。

从本仓根目录执行（新版 repo 的 standalone manifest 模式）：

```sh
export FOX_TOP="$PWD/upstream/fox_16.0"
lock="$PWD/fox-16.0.lock.xml"
mkdir -p "$FOX_TOP"
(cd "$FOX_TOP" && repo init --standalone-manifest -u "file://$lock" && repo sync -j4)
bash build.sh installer
bash build.sh verify-installer
bash build.sh verify-payload
```

构建前将依法取得的匹配输入置于本仓 `inputs/`（不入库）：

- `stock-boot_a.img`，32 MiB boot v2，SHA-256 `6843ad9dcb985335c2f35af4e5ab74969a14f0aa32b25e62f1f3325d028aed6c`。
- `stock-vendor_a.img`，Android 11 UFS/Himax vendor 基座，SHA-256 `9001ba5eb677284a1240d977b5b07d9b6b8becbc167ee94c48cc90c24da0a1b8`。

`build.sh` 应用 Soong 兼容、显示、安装与 OTA 补丁；`prepare` 核对输入并从 boot 提取内核、DT、首阶段文件及 MTK HAL，从 vendor 提取 Himax 固件，再生成字体子集和 `device/huaruian/q20`。仅可在脚本管理的设备副本中自动同步。`build` 编译 PC 版，`installer` 一次编译 PC 版、安装介质及 ZIP，`installer-zip` 仅生成 ZIP。OrangeFox 会重新生成时间戳和构建 ID；验收同一批次时不要在编译和校验之间再次运行 `build`。不保证不同批次镜像逐字节相同。`verify-payload` 和 `verify-installer` 重验输出。NixOS 有 nix-ld 和 bubblewrap 时以 `nixos.sh` 代替 `build.sh`，依赖仍需在 PATH。`standalone`、`diag` 仅用于开发诊断，不可替代正常启动链。

## A-only 独立 recovery 试验版

使用另一份按上文同步的干净 `FOX_TOP` 和相同的两个 Q20 输入。两种目标共享产品名，使用不同的 OrangeFox 补丁和编译选项，不能共用上游工作树或 `out/target`。

```sh
bash build.sh aonly
bash build.sh verify-aonly
(cd out && sha256sum -c OrangeFox-q20-aonly-recovery.img.sha256)
```

`out/OrangeFox-q20-aonly-recovery.img` 只面向无槽位后缀、独立 33554432 字节 `recovery` 的试验机。使用已审计的 Q20 原厂内核、内嵌 DT 表和 Himax 触控固件，以公开 AOSP 测试密钥给 `recovery` 描述符签名。编译配置假定 super 为 3.5 GiB，运行时从设备读取动态分区元数据。镜像不含 super 布局或分区调整脚本。未启用 Virtual A/B、Boot HAL、双槽安装与 OTA 保留。挂载表省略 `/data`、`/metadata`、`/misc`，不提供解密和 MTP。ADB、终端和刷包仍能写盘，不能把它当作写保护环境。

已有一台 A-only 实机反馈可以亮屏，触控、ADB、分区识别和刷写尚未验证。先备份本机原厂 recovery 并确认有独立恢复路径，再核对 bootloader 解锁状态、分区精确字节数、原厂 recovery 头、内核、DT、触控及 AVB 策略。测试签名不代表原厂信任。仅在设备支持临时引导且确认兼容后试启动，先检查画面、触控、ADB 和分区识别。不要写入 boot、vbmeta 或 super，不要重锁。以下 A/B 安装说明不适用于此镜像。

## A/B Data 读写实验版

用户 0 解锁后，OrangeFox 默认通过 MTP 提供内部共享存储 `/data/media/0`，同时保留 ADB。可在「挂载」页开关 MTP。切换时 USB 会重新枚举，传输文件时请勿切换。Linux 的 libmtp 客户端退出时可能重置整个 USB 设备，导致 ADB 短暂断开。未解锁时无法启用 MTP。仅连接可信电脑。

仅适用于当前 Q20 LineageOS 23.2 调试版用软件 KeyMint 初始化的 ext4 FBE v2 卷。密钥目录为 `/metadata/vold/q20_d12_b`，`/metadata` 对应 `md_udc`。软件实现不提供硬件密钥保护，不能替代原厂 Keymaster 打开硬件绑定的旧卷。无锁屏时能进入 Recovery 的人可直接读写共享存储。

用上面的锁定清单单独同步一个干净的 `FOX_TOP`，设置同样的原厂输入，运行 `bash build.sh fbe` 和 `bash build.sh verify-fbe`。使用下方 PC 步骤时进入 `out/OrangeFox-q20-fbe/`，保留该 ROM 未加装 Recovery 的原始 boot。不要把 `payload.zip` 当卡刷包，也不要在已装 OrangeFox 的 boot 上叠加。

Recovery 先只读挂载 `/data`，允许 ext4 在需要时回放日志。用户 0 解锁成功后才尝试原地切换为读写，再将 `/data/media/0` 绑定到 `/sdcard`。OrangeFox 也可能写入设置和日志。`/metadata` 仍以 `ro,noload` 挂载。缺少元数据密钥或 Android 有待处理的检查点时不挂载 Data。禁止在此版本格式化 Data 或清空内部存储。请勿用它执行需要保持磁盘逐字节不变的操作。

原厂 4.14.186 内核已在 B 槽只读版上验证无锁屏解密。PIN、图案和密码还依赖原厂 Gatekeeper 与 TrustKernel，尚未验证。请保留现有凭据和恢复路径。

## 使用与限制

- `out/OrangeFox-q20/` 是 PC 工具包，`payload.zip` 不是卡刷包。只处理自己当前 ROM 的原始 boot 分区完整回读。运行前核对来源与摘要，输出文件须不存在。工具不联网、不读取 USB、不刷机、不生成密钥。

```sh
cd out/OrangeFox-q20
sha256sum -c SHA256SUMS
python3 patch_boot.py --boot "$ORIGINAL_BOOT" --payload payload.zip --output boot-fox.img --key "$Q20_AVB_KEY"
```

- 保留原 kernel、DT 表、页参数、cmdline 和压缩 ramdisk 字节；附加 newc 分流入口，XZ 置于 DT 表后且受 AVB 覆盖。正常启动将 PID 1 交还原 init；Recovery 读取同槽载荷。要求原生 gzip/newc、MTK DT 表、15 MiB LK ramdisk 窗口和匹配的 AVB 签名策略；拒绝 v0、GKI、重复修补和未知布局。不可重锁。
- `out/OrangeFox-q20-installer.img` 是临时安装介质，菜单安装到另一槽，写入回读一致后才设置下次启动槽。`out/OrangeFox-q20-Installer.zip` 用于刷入兼容 ROM 后、不离开 Recovery 的同一会话，修补另一槽，不改 vbmeta、不切槽、不清数据。两者含**公开 AOSP 测试密钥**，不是生产签名。PC 版不含安装器私钥。
- 本地单包全量 A/B OTA 可在滑动前勾选「刷入后保留 OrangeFox」，默认关闭，更改队列后重置。ROM 成功后才修补目标槽；失败停止自动重启。增量、快照、多包、ADB sideload 不适用。确认当前槽、更新合并状态、供电、目标 boot 和可恢复的原件，不要重放 para。卸载时只恢复本次 ROM 同槽未修补原件。更新前按 ROM 要求恢复原 boot，更新后重新取样。
- 格式化 Data 会清空两个槽共用的 userdata 和 DSU；不连带格式化 `md_udc`（实际 `/metadata`）。不可用旧 Recovery 执行这项操作。真机操作需另行授权，写后完整回读；失败不要重启或盲目重试。

## 回归与许可

`c++ -std=c++17 tests/install_slot.cpp -o out/slots && out/slots` 检查槽位决策。`python3 tests/patch_matrix.py out/pc-test` 需要额外 `inputs/stock-boot_b.img`、`inputs/qemu-arm64/inputs/boot.img`（适配的 LOS boot v2）、`inputs/legacy/boot-v0.img`。`--current` 可传入另一份原始 boot。`tests/qemu_boot.py` 及 guest 用例使用隔离的 QEMU ARM64、VirtIO、交叉编译器和本地夹具，不等于 LK、触控或桌面验收。只有跨项目的 `ab_guest.py` 需另设 `Q20_RELEASE_TOOLS` 指向 Lineage 设备仓 `release/`，并提供对应 OTA 工具环境及 `HALVM`。

保留原文件版权声明；补丁适用对应 OrangeFox/TWRP、AOSP、LineageOS 项目的许可证，avbtool 见 upstream `external/avb/LICENSE`，WenQuanYi 字体及其子集须遵守原字体许可。OEM 二进制和未明确授权代码不因本仓存在而获得再发布权。设置私有远端可用 `git remote add cnb "$Q20_RECOVERY_CNB_URL"`；密钥、输入、夹具及 `out/` 不入 Git。发行前另核实内核 GPL 对应源码和全部分发许可。
