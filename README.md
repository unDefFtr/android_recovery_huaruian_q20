# OrangeFox 16 for HuaRuiAn Q20

Q20 / PF135（MT8788、Himax 触控）的非官方 OrangeFox 移植。A/B 版没有独立的 recovery 分区，正常开机和进 Recovery 都用本槽的 boot。动手前先备份要修改的那个槽的原始 boot，记好对应的 ROM 版本和槽位。

## 选哪个版本

| 设备和用途 | 文件 | 内部存储 |
| --- | --- | --- |
| A/B，刷包、用 ADB 或 fastbootd | `OrangeFox-q20/` 或单独的 Installer | 不解密 Data，没有 MTP |
| A/B，需要读写 [Q20 LineageOS 23.2](https://github.com/undefftr/android_device_huaruian_q20) 的文件 | `OrangeFox-q20-fbe/` | [FBE 实验版](#fbe-实验版)，用户 0 解锁后可用 MTP |
| A-only，有独立的 32 MiB recovery 分区 | `OrangeFox-q20-aonly-recovery.img` | [独立 recovery](#a-only-独立-recovery)，不挂载 Data，没有 MTP |

**`payload.zip` 不能卡刷。** 它是给电脑上的 `patch_boot.py` 用的。刷完 ROM 后可以接着刷的包叫 `OrangeFox-q20-Installer.zip`。自己编译请看[构建步骤](#从源码编译)。

A/B 版支持中文界面和触控，修正了 MTK framebuffer 第二页和色序问题，也适配了 Boot HAL、USB 和 fastbootd。在 B 槽测过正常开机、进入 Recovery、从界面安装本地包，以及刷完 ROM 后不重启直接侧载 Installer。其他固件还要单独验证。

## 在电脑上修补 boot

常规 A/B 和 FBE 版都可以这样用。进入解压后的工具包目录。自己编译的话，分别在 `out/OrangeFox-q20/` 和 `out/OrangeFox-q20-fbe/`。

- `ORIGINAL_BOOT` 指向目标槽完整的 32 MiB boot 分区备份，必须是当前 ROM 还没装过 OrangeFox 的原件。
- `Q20_AVB_KEY` 指向与该 ROM 的 AVB 策略匹配的签名私钥。工具包不带私钥，也不生成密钥。

核对原件来源和摘要，确认目录里还没有 `boot-fox.img`，然后运行。

```sh
sha256sum -c SHA256SUMS
python3 patch_boot.py --boot "$ORIGINAL_BOOT" --payload payload.zip \
    --output boot-fox.img --key "$Q20_AVB_KEY"
```

脚本只在本地生成 `boot-fox.img`，不联网、不读 USB，也不会刷机。新镜像能否启动取决于签名密钥和已有的 vbmeta 策略。**不要重锁 bootloader。**

卸载时只恢复同一版 ROM、同一个槽的原始 boot。更新前按 ROM 的要求恢复原件，更新后重新备份。

<details>
<summary>脚本改了什么？为什么有些 boot 不能用？</summary>

脚本要求 Q20 boot v2、原生 gzip/newc ramdisk 和 MTK DT 表。它保留原内核、页参数、cmdline、DT 表和压缩 ramdisk，追加一个负责选择启动方式的 newc 归档。正常开机时由原 init 接手 PID 1，进 Recovery 时加载同槽 DT 表后面的 XZ 数据。XZ 数据也在 AVB 校验范围内。

加完启动入口后，ramdisk 得放进 LK 留出的 15 MiB 空间。v0、GKI、已经装过 OrangeFox 的 boot 和未知布局都会被拒绝。

</details>

## 在 Recovery 里安装

安装器只改**另一槽的 boot**。比如从 A 槽进 Recovery，安装目标就是 B 槽。两种安装包都带有公开的 AOSP 测试密钥。安装前确认 bootloader 已解锁、目标槽备份可用，没有未完成的更新或快照合并。安装期间保持 USB 供电。

### 另一槽已经正常进过系统

用 `OrangeFox-q20-installer.img` 临时启动，在菜单里核对目标槽后再确认安装。安装器要求目标槽可启动且已标记为启动成功。写完会读回整个 boot，比对一致后才把目标槽设为下次启动槽。

### 刚刷完兼容的 A/B ROM，还没重启

留在 Recovery 里接着刷 `OrangeFox-q20-Installer.zip`。它修补刚刷入的 ROM 的 boot，不改 vbmeta、不清数据，也不切槽。下次从哪个槽启动由 ROM 安装程序决定。

### 刷本地 OTA 时保留 OrangeFox

从安装镜像启动，或进入之前用 Installer 装好的 OrangeFox。选中一个兼容的本地全量 A/B OTA，在滑动确认前勾选「刷入后保留 OrangeFox」。默认不勾选，更改刷包队列后需要重新勾选。

看不到这一项时，先看看 OrangeFox 是怎么装的。PC 工具包里没有负责保留 OrangeFox 的安装程序。增量包、快照更新、一次选多个包或 ADB sideload 也不支持这个选项。

ROM 安装成功后，安装器才会核对 OTA 声明的 boot 摘要并修补目标槽。即使 ROM 已装好，保留 OrangeFox 失败也会停止自动重启。

**写入校验失败或无法确认启动槽时，不要重启或反复重试。** 先检查槽位和目标 boot，必要时恢复该槽的原件。不要回写旧 `para`。

## FBE 实验版

这版只支持 Q20 LineageOS 23.2 调试版用软件 KeyMint 初始化的 ext4 FBE v2 卷。密钥在 `/metadata/vold/q20_d12_b`，`/metadata` 对应 `md_udc`。原厂 Keymaster 绑定到硬件的旧卷用这版解不开。

在原厂 4.14.186 内核的 A/B 版 Q20 上，已有的 LineageOS 数据和 D14-S 首次开机新建的卷都测过。没设锁屏时，OrangeFox 能读写内部存储。Linux 电脑通过 MTP 传进去的文件和在 Recovery 里写的文件，重启回 Android 后都能读回，内容一致。

PIN、图案和密码还依赖原厂 Gatekeeper 与 TrustKernel，尚未验证。请保留原有凭据和恢复途径。

找不到元数据密钥，或者 Android 还有待处理的检查点时，Recovery 不挂载 Data。正常情况下先只读挂载 `/data`，用户 0 解锁后再尝试切换成读写，把 `/data/media/0` 绑定到 `/sdcard`。`/metadata` 始终以 `ro,noload` 挂载。

解锁后默认同时开 MTP 和 ADB。MTP 只共享 `/data/media/0`，可以在「挂载」页开关。切换时 USB 会重新枚举，传文件时别切。Linux 下有些 libmtp 客户端退出时会重置 USB，ADB 也可能短暂断开。软件 KeyMint 不提供硬件密钥保护，没设锁屏时，能进 Recovery 的人就能读写共享存储。只连接可信的电脑。

**不要用 FBE 版格式化 Data 或清空内部存储。** 即便最初只读挂载，ext4 也可能回放日志，解锁后 OrangeFox 还可能写设置和日志。如果需要保留磁盘原始内容，请勿使用这个版本。

常规 A/B 版格式化 Data 会清空两个槽共用的 userdata，连同 DSU 一起清掉。当前版本不会顺带格式化 `md_udc`，不要拿旧版 Recovery 执行这项操作。

## A-only 独立 recovery

`OrangeFox-q20-aonly-recovery.img` 只适用于没有 `_a`、`_b` 槽位后缀，且独立 recovery 分区恰好为 33554432 字节的机器。上面的 boot 修补、双槽安装和 OTA 保留步骤都不适用。

**目前只收到一台机器能亮屏的反馈。** 触控、ADB、分区识别和刷写还没验证。试之前先备份原厂 recovery，确认即使进不了 Recovery 也能恢复。核对 bootloader 解锁状态、分区大小、原厂 recovery 头、内核、DT、触控和 AVB 策略。只有设备支持临时引导且确认兼容时才试启动。不要写 boot、vbmeta 或 super，也不要重锁。

镜像沿用 Q20 原厂内核、内嵌 DT 表和 Himax 固件，`recovery` 描述符用公开 AOSP 测试密钥签名，原厂启动链未必信任它。编译时按 3.5 GiB 的 super 配置，运行时读取设备自己的动态分区元数据，镜像里没有分区布局或调整分区的脚本。

A-only 不启用 Virtual A/B 和 Boot HAL，挂载表也没有 `/data`、`/metadata` 或 `/misc`。ADB、终端和刷包仍然能写盘。

## 从源码编译

在 Linux x86_64 的 Android 构建环境里准备 Git、支持 standalone manifest 的 repo、Bash、Python 3.11+（含 lzma）、OpenSSL、e2fsprogs、cpio、rsync、binutils、flex、bison 和 unzip。

先把有权使用的原厂 Android 11 UFS/Himax 镜像按下面的文件名放进本仓。编译用原厂 boot，安装时用当前 ROM 的 boot。

```text
6843ad9dcb985335c2f35af4e5ab74969a14f0aa32b25e62f1f3325d028aed6c  inputs/stock-boot_a.img
9001ba5eb677284a1240d977b5b07d9b6b8becbc167ee94c48cc90c24da0a1b8  inputs/stock-vendor_a.img
```

### 用 CNB 编译 FBE 版

维护者在本仓 `fox_16.0` 分支运行下面的命令。电脑上要有 Python 3.11+、Git、Git LFS、curl 和已登录的 CNB CLI。上面的两份原厂镜像要有权上传。输出目录不要提前建。

```bash
# GitHub 更新后，把分支和标签同步到本项目的 CNB 私有镜像
bash .cnb/sync-github.sh
# 只检查输入、仓库可见性和版本，不上传、不计构建核时
python3 .cnb/run.py inputs /path/to/new-output --check
# 编译，下载后解开 PC 工具包
python3 .cnb/run.py inputs /path/to/new-output
tar -xf /path/to/new-output/OrangeFox-q20-fbe.tar -C /path/to/new-output
```

本地、GitHub 和 CNB 分支头要一致。推送不会自动构建。32 核任务只缓存 `.repo`，每次从空 `out/` 编译。默认按任务超时上限加余量检查免费额度，`--extra-core-hours N` 允许本月累计超出免费额度最多 N 核时，可能产生费用。

请保持电脑联网直到下载完成。原厂输入作为临时私有提交附件上传，结束后删除，中断时最长保留一天。工具包和 `metrics.txt` 保留 14 天。**有附件时不要把 CNB 镜像改成公开。**

### 同步上游源码

常规 A/B、FBE 和 A-only 共用产品名，补丁和编译选项却不同。**每种版本都要单独同步一份干净的 `FOX_TOP`**，不能共用上游工作树或 `out/target`。以下命令从本仓根目录运行。编 FBE 或 A-only 时，把第一行末尾的目录名换成 `fox_16.0-fbe` 或 `fox_16.0-aonly`。

```bash
export FOX_TOP="$PWD/upstream/fox_16.0"
lock="$PWD/fox-16.0.lock.xml"
mkdir -p "$FOX_TOP"
(cd "$FOX_TOP" && repo init --standalone-manifest -u "file://$lock" && repo sync -j4)
```

`fox-16.0.lock.xml` 固定了 [OrangeFox](https://gitlab.com/OrangeFox/Manifest/-/tree/57c0eb5f6bba9474940d4009cb54388af89ad716)、AOSP、LineageOS、TeamWin、lptools 和 fontTools 4.49.0 的提交。这里的 25Q2 Binder 源码和 25Q4 ABI 描述有指针限定差异，`binder-ndk.patch` 引入了 [LineageOS 对应的声明和实现](https://github.com/LineageOS/android_frameworks_native/tree/26f530caefb3217766469d9731ee602c83f48e84/libs/binder/ndk)，保留原有 ABI 检查和基准文件。

### 选一组命令编译和校验

常规 A/B 版一次生成 PC 工具包、临时安装镜像和 Installer ZIP。

```bash
bash build.sh installer
bash build.sh verify-installer
bash build.sh verify-payload
(cd out && sha256sum -c OrangeFox-q20-Installer.zip.sha256)
```

只要 PC 工具包可以用 `bash build.sh build`，只要 Installer ZIP 则用 `bash build.sh installer-zip`。每次编译 OrangeFox 都会更新构建 ID 和时间戳，校验前不要再跑一次 `build`。

FBE 版只生成 PC 工具包。

```bash
bash build.sh fbe
bash build.sh verify-fbe
```

A-only 版生成独立 recovery 镜像。

```bash
bash build.sh aonly
bash build.sh verify-aonly
(cd out && sha256sum -c OrangeFox-q20-aonly-recovery.img.sha256)
```

脚本会应用编译和设备补丁，校验输入，提取内核、DT、Himax 固件，并为 A/B 版提取首阶段文件和 MTK HAL。中文字体子集和设备树副本也在这一步生成。要改设备配置，请改本仓的 `device/huaruian/q20`。`$FOX_TOP` 里的受管副本会在下次准备时重新同步。

`bash build.sh prepare` 只做常规版的准备工作。`standalone` 和 `diag` 只用于开发诊断。NixOS 配好 nix-ld 和 bubblewrap 后，把命令里的 `build.sh` 换成 `nixos.sh`，其他依赖仍需放在 PATH 里。

## 本地测试

测试安装器的选槽逻辑只需要 C++17 编译器，不用连接平板或准备原厂镜像。

```sh
mkdir -p out
c++ -std=c++17 tests/install_slot.cpp -o out/slots && out/slots
```

有常规版 PC 工具包后，可以用 `python3 tests/patch_matrix.py out/pc-test` 测试 boot 修补。请指定一个新目录存放结果。除了编译用的镜像，还要准备 `inputs/stock-boot_b.img`、`inputs/qemu-arm64/inputs/boot.img`（兼容的 LineageOS boot v2）和 `inputs/legacy/boot-v0.img`。可用 `--current` 额外指定当前 ROM 的原始 boot。

`tests/qemu_boot.py` 和各个 guest 测试需要 ARM64 QEMU、VirtIO、交叉编译器和本地测试文件。`keep_gui_guest.py` 和 `ab_guest.py` 都要设置 `HALVM`。后者还需要 OTA 工具环境，以及指向 LineageOS 设备仓 `release/` 的 `Q20_RELEASE_TOOLS`。模拟器测不到真机 LK、触控和 Android 桌面启动情况。

## 许可

保留原文件版权声明。补丁沿用相应 OrangeFox/TWRP、AOSP 和 LineageOS 项目的许可，avbtool 见上游 `external/avb/LICENSE`，文泉驿字体和子集遵循原字体许可。密钥、原厂输入、测试文件和 `out/` 不入 Git。发布前请核实内核 GPL 对应源码和其他文件的再分发许可，尤其是原厂二进制和未标明授权的代码。
