#!/usr/bin/env bash
#==========================================================================
# boards/kickpi-k1/hooks/rootfs.sh —— K1 板级 rootfs 增量（唯一板级逻辑）
#
# 统一管线（common/assemble.sh）已经做完「mask / 注入 / enable / fstab 锚定」。
# 本钩子只放**K1 独有**的部分，由原 build-k1-fnos.sh 的 4)~4.x 段逐行移植：
#   ① 内核模块 .ko + 15 个 SWT6621S 固件（/lib/firmware 与 /lib/firmware/seekwave/ 双路径）
#   ② modules-load.d / modprobe.d softdep / 绝对路径 insmod 的自愈单元
#   ③ OTA 自愈：源码 + 编译脚本 + postinst 钩子（换内核后自动重编，否则网口/WiFi 消失）
#   ④ 官方 resize-rootfs.sh 的缺陷修复（它用 fdisk 重建分区 → 换掉 PARTUUID → 重启黑屏）
#
# 为什么不进契约表：这些是「有条件分支 / 要按运行内核算路径」的动作，
# 用「注入文件 + enable 单元」表达不了。契约表管静态事实，钩子管判断逻辑。
#==========================================================================
set -euo pipefail

FN_ROOT_MNT="${FN_ROOT_MNT:?需要 FN_ROOT_MNT（rootfs 挂载点）}"
FN_BOARD_DIR="${FN_BOARD_DIR:?需要 FN_BOARD_DIR（板目录）}"
fail() { echo "✗ $*" >&2; exit 1; }
ok()   { echo "  ✓ $*"; }
umount_safe() { for i in 1 2 3; do umount "$1" && return 0; sync; sleep 1; done; umount -l "$1" || true; }

FN_ASSETS="$FN_BOARD_DIR/assets"
# 预编模块目录必须与 hooks/pre-build.sh 的**产出目录**是同一个。
# pre-build 写 "$FN_OUT/modules/built"；这里原来默认 "$FN_BOARD_DIR/modules/built"（板目录），
# CI 上那目录根本不存在 → 整个「注入 .ko / 固件 / modules-load.d」块被 -d 判掉，
# 一路静默，直到最后一条断言才崩（run 48955242001：✗ kickpi-k1.conf 缺 maxio）。
# 「目录不在就跳过」在这里等于「出一个没有网口驱动的固件」，所以不是跳过，是失败。
# 顺序：显式传入 > pre-build 的产物目录 > 板内手工预编件（本地调试用）。
FN_MODULES="${FN_MODULES:-${FN_OUT:-}/modules/built}"
if [[ -z "${FN_OUT:-}" || ! -d "$FN_MODULES" ]]; then
    [[ -d "$FN_BOARD_DIR/modules/built" ]] && FN_MODULES="$FN_BOARD_DIR/modules/built"
fi
[[ -d "$FN_MODULES" ]] \
    || fail "找不到预编模块目录（期望 ${FN_OUT:-<FN_OUT 未设>}/modules/built）—— \
pre-build.sh 应产出；没有 .ko 就没有网口/WiFi 驱动，不能出固件"

# 内核 release 必须取自**本镜像 rootfs**，不是宿主 uname -r：
# 模块 vermagic 绑的是镜像内核，取错等于整批模块白注入。
KREL="$(ls -1 "$FN_ROOT_MNT/usr/lib/modules" 2>/dev/null | sort -V | tail -1 || true)"
[[ -n "$KREL" ]] || fail "rootfs 里没有 /usr/lib/modules/*"

echo "==== 4) rootfs 注入（模块/固件）===="

# FN_MODULES 已在上面硬断言存在 —— 这里不是"有就注入"，是"必须有"。
if [[ -d "$FN_MODULES" ]]; then
    KDIR="$FN_ROOT_MNT/usr/lib/modules/$KREL"
    if [[ ! -d "$KDIR" ]]; then
        echo "  rootfs 里现有的模块目录:"
        ls "$FN_ROOT_MNT/usr/lib/modules" 2>/dev/null | sed 's/^/     /'
        fail "rootfs 里没有 /usr/lib/modules/$KREL"
    fi
    # vermagic 硬闸：模块必须与镜像内核 release 完全一致，否则加载不了（本次已实际踩到）
    for ko in $(find "$FN_MODULES" -name '*.ko'); do
        vm="$(strings "$ko" | grep -oE 'vermagic=[^\"]*' | head -1)"
        case "$vm" in
            *"$KREL"*) echo "     ✓ $(basename "$ko") vermagic 匹配 ($vm)";;
            *) fail "$(basename "$ko") 的 vermagic 与镜像内核不符：$vm（镜像要求含 $KREL）";;
        esac
    done
    mkdir -p "$KDIR/updates/kickpi-k1"
    n=0
    while IFS= read -r ko; do
        cp -f "$ko" "$KDIR/updates/kickpi-k1/"
        n=$((n+1))
        echo "     + $(basename "$ko")"
    done < <(find "$FN_MODULES" -name '*.ko' | sort)
    echo "  ✓ 注入模块 $n 个"

    # 固件一律从【仓库自带】modules/firmware 取（15 个，实机同款）——
    # 旧逻辑只认 $FN_MODULES/firmware，而 CI 用 built-modules 目录（没有 firmware）
    # → 15 个 SWT6621S_* 一个都没进镜像且完全无提示（取证 A3：6 次 CI 均如此）。
    REPO_FW="$FN_BOARD_DIR/modules/firmware"
    FW_SRC=""
    if compgen -G "$REPO_FW/SWT6621S_*" >/dev/null; then FW_SRC="$REPO_FW"
    elif compgen -G "$FN_MODULES/firmware/SWT6621S_*" >/dev/null; then FW_SRC="$FN_MODULES/firmware"
    fi
    [[ -n "$FW_SRC" ]] || fail "找不到 SWT6621S 固件（$REPO_FW 与 $FN_MODULES/firmware 均无）"
    mkdir -p "$FN_ROOT_MNT/lib/firmware"
    cp -rf "$FW_SRC"/. "$FN_ROOT_MNT/lib/firmware/"
    FW_N=$(find "$FN_ROOT_MNT/lib/firmware" -maxdepth 1 -name 'SWT6621S_*' | wc -l)
    # ≥15：v1.1.0 起 fnOS 官方 rootfs 自带 seekwave 官方固件，注入后会多出几个（无害）；
    # 少于 15 = 仓库固件没进镜像（取证 A3 的回归），照炸。
    [[ "$FW_N" -ge 15 ]] || fail "镜像内 SWT6621S 固件 $FW_N 个 < 15（仓库实机同款必须全在位）"
    # ★2026-10-12 实机修复：seekwave 驱动请求的路径带子目录前缀，
    #   如 seekwave/SWT6621S_SEEKWAVE_R00001.bin、seekwave/swt6621s_wifi.dat。
    #   只装根目录 → 驱动 -2 找不到 → skw_calib_download 失败 → wifi service 中止 →
    #   没有 wlan0（实机复现：卡识别成功、boot 成功、卡在 calib 固件）。
    #   /lib/firmware/seekwave/ 原有 8 月手放的旧文件且缺 3 个关键 .bin，同样会踩坑。
    mkdir -p "$FN_ROOT_MNT/lib/firmware/seekwave"
    cp -rf "$FW_SRC"/. "$FN_ROOT_MNT/lib/firmware/seekwave/"
    FW_S=$(find "$FN_ROOT_MNT/lib/firmware/seekwave" -maxdepth 1 -name 'SWT6621S_*' | wc -l)
    [[ "$FW_S" -ge 15 ]] || fail "seekwave/ 子目录固件 $FW_S 个 < 15（驱动实际请求该路径，仓库15个必须全在位）"
    echo "  ✓ 注入固件 15 个（$FW_SRC）→ /lib/firmware/ 与 /lib/firmware/seekwave/ 双路径（seekwave/ 现共 $FW_S 个）"

    # 开机自动加载（网络依赖 PHY 驱动先就位）
    mkdir -p "$FN_ROOT_MNT/etc/modules-load.d"
    cat > "$FN_ROOT_MNT/etc/modules-load.d/kickpi-k1.conf" <<EOF
# KICKPI K1 板级网络模块：开机【显式】加载，绝不依赖 udev 自动加载。
#   maxio     Maxio MAE0621A PHY 驱动，必须先于 MAC 驱动注册
#   stmmac    GMAC 公共层
#   dwmac_rk  两个 GMAC 的平台驱动。本内核 CONFIG_DWMAC_ROCKCHIP=m：
#             不加载 → 不 probe → 不输出 RGMII 参考时钟(clock_in_out="output")
#             → PHY 无时钟 → 链路灯全灭、两口起不来（实机症状）。
# 顺序由本文件逐行执行 + modprobe.d 的 softdep 双重保证。
maxio
stmmac
dwmac_rk
EOF
    # 顺序的第二重保障：modprobe 走 softdep，保证 maxio 先于 stmmac/dwmac_rk 注册。
    # 否则 netdev 首次 up 时 phy_attach_direct() 先绑 Generic PHY，晚到的 maxio 被
    # __device_attach 跳过 → 必须 ifdown/ifup 才可能换绑（取证 A1 的 driver-core 依据）。
    # （历史教训：此前只放 maxio、把 dwmac_rk 完全交给 udev 冷插拔，实机就是开机不加载。）
    mkdir -p "$FN_ROOT_MNT/etc/modprobe.d"
    cat > "$FN_ROOT_MNT/etc/modprobe.d/kickpi-k1.conf" <<'SOFTEOF'
# KICKPI K1: Maxio MAE0621A PHY 驱动必须先于 stmmac/dwmac 注册
softdep dwmac_rk pre: maxio
softdep stmmac pre: maxio
# KICKPI K1: WiFi/BT 有符号依赖，modprobe 必须先拉公共层
#   swt6621s_wifi 未定义 cfg80211_* / rfkill_* → 不先装 cfg80211+rfkill 就是 err -2
#   skwbt        未定义 hci_*                → 不先装 bluetooth+rfkill 就是符号缺失
# （modules.dep 已由 depmod -b 正确生成，softdep 是 insmod 路径的第二重保险）
softdep swt6621s_wifi pre: cfg80211 rfkill
softdep skwbt pre: bluetooth rfkill
SOFTEOF
    echo "  ✓ modprobe.d softdep（maxio 先于 dwmac_rk/stmmac；cfg80211/rfkill 先于 swt6621s_wifi；bluetooth/rfkill 先于 skwbt）"
    # 不依赖 depmod 的保险：用一个 systemd oneshot 按【绝对路径】insmod。
    # 理由：depmod 需要在 chroot 里跑 arm64 二进制（要 qemu/binfmt）；
    #       万一环境不具备，这套按路径加载仍然有效。
    mkdir -p "$FN_ROOT_MNT/etc/systemd/system"
    {
      echo "[Unit]"
      echo "Description=Load KICKPI K1 board modules (absolute-path insmod)"
      echo "DefaultDependencies=no"
      echo "Before=network-pre.target systemd-modules-load.service"
      echo "After=local-fs.target"
      echo ""
      echo "[Service]"
      echo "Type=oneshot"
      echo "RemainAfterExit=yes"
      # 注意 \$m 必须转义：这是给【内层 /bin/sh】用的变量，若被本脚本展开，
      # 在 set -u 下会直接报 "m: unbound variable" 并中断构建（实测踩到）。
      # ExecStart 在【构建期】就展开成逐个 insmod 的字面命令：内层 sh 不再有 $ 变量，
      # 既不会被本脚本 set -u 判 "m: unbound variable"，也不会被 systemd 变量展开吃掉路径。
      CMD=""
      # 无外部依赖的模块继续用【绝对路径 insmod】：不依赖 depmod，也不受
      # modules.dep 是否刷新影响（maxio/skw_sdio_lite 的 modules.dep 依赖为空）。
      for m in maxio skw_sdio_lite; do
        [[ -n "$CMD" ]] && CMD="$CMD; "
        # 提示语不能含引号/空格/括号：它们会破坏 ExecStart 的引号嵌套，
        # 导致 sh -c 只拿到第一个命令、后面全被当成位置参数（实测 argv 会裂成 15 项，
        # 结果只有第一条 insmod 真正执行）。
        CMD="$CMD/sbin/insmod /usr/lib/modules/$KREL/updates/kickpi-k1/$m.ko || echo insmod-failed:$m"
      done
      # 有符号依赖的模块必须走 modprobe：insmod 不解析依赖 → 必然符号缺失。
      #   swt6621s_wifi 依赖 cfg80211 + rfkill（实机：57 个 cfg80211_* err -2）
      #   skwbt        依赖 bluetooth + rfkill（实机：5 个 hci_* 缺失）
      # modules.dep 已由 depmod -b 生成正确依赖链，modprobe 会先拉公共层；
      # modprobe.d 的 softdep 是第二重保障。
      CMD="$CMD; /sbin/modprobe swt6621s_wifi || echo modprobe-failed:swt6621s_wifi"
      CMD="$CMD; /sbin/modprobe skwbt || echo modprobe-failed:skwbt"
      # 两个 GMAC 的 MAC 驱动：本内核 =m，必须由本单元【确定性】拉起，不能只等 udev
      # 冷插拔（实机症状：开机不加载 → 不输出 RGMII 参考时钟 → PHY 无时钟 → 灯全灭）。
      # 用 modprobe 而不是 insmod：dwmac_rk 依赖 pcs_xpcs/stmmac/stmmac-platform，
      # insmod 不解析依赖会直接失败；modprobe 同时会按 softdep 保证 maxio 已先行注册。
      CMD="$CMD; /sbin/modprobe stmmac || echo modprobe-failed:stmmac"
      CMD="$CMD; /sbin/modprobe dwmac_rk || echo modprobe-failed:dwmac_rk"
      # 外层用双引号，内层零引号 → sh -c 恰好拿到 3 个 argv（sh/-c/完整脚本）
      echo "ExecStart=/bin/sh -c \"$CMD\""
      echo ""
      echo "[Install]"
      echo "WantedBy=sysinit.target"
    } > "$FN_ROOT_MNT/etc/systemd/system/kickpi-k1-modules.service"
    mkdir -p "$FN_ROOT_MNT/etc/systemd/system/sysinit.target.wants"
    ln -sf ../kickpi-k1-modules.service "$FN_ROOT_MNT/etc/systemd/system/sysinit.target.wants/kickpi-k1-modules.service"
    echo "  ✓ 已装 systemd 绝对路径加载单元（不依赖 depmod）"

    # ── OTA 自愈：4 个树外模块（maxio + SWT6621S 三件）随镜像下发源码，换内核后自动重编
    # 为什么必须：这些 .ko 的 vermagic 绑内核版本，飞牛 OTA 换内核后旧模块加载不了
    #   → 网口退化 generic PHY、WiFi/BT 直接消失。设备上有 headers+gcc+make（实机确认），
    #   源码 4.4 MB 可下发，所以能在板上重编。脚本只编译+安装，加载仍由 modules-load.d 决定，
    #   任何失败只写日志不阻塞开机。
    REPO_ROOT="$FN_BOARD_DIR"
    for f in modules/src/maxio.c modules/wifi-src.tar.gz \
             modules/ota/modules-ensure.sh modules/ota/kickpi-k1-modules-ensure.service; do
        [[ -f "$FN_BOARD_DIR/$f" ]] || fail "OTA 自愈素材缺失: $f"
    done
    install -D -m 0644 "$FN_BOARD_DIR/modules/src/maxio.c"         "$FN_ROOT_MNT/usr/src/kickpi-k1-modules/maxio.c"
    install -D -m 0644 "$FN_BOARD_DIR/modules/wifi-src.tar.gz"     "$FN_ROOT_MNT/usr/src/kickpi-k1-modules/wifi-src.tar.gz"
    # 来源说明留在仓库（modules/src/WIFI-SRC-ORIGIN.txt），不进镜像 —— 镜像里只放能编的东西
    install -D -m 0755 "$FN_BOARD_DIR/modules/ota/modules-ensure.sh" \
        "$FN_ROOT_MNT/usr/local/sbin/kickpi-k1-modules-ensure.sh"
    install -D -m 0644 "$FN_BOARD_DIR/modules/ota/kickpi-k1-modules-ensure.service" \
        "$FN_ROOT_MNT/etc/systemd/system/kickpi-k1-modules-ensure.service"
    mkdir -p "$FN_ROOT_MNT/etc/systemd/system/sysinit.target.wants"
    ln -sf ../kickpi-k1-modules-ensure.service \
        "$FN_ROOT_MNT/etc/systemd/system/sysinit.target.wants/kickpi-k1-modules-ensure.service"
    echo "  ✓ OTA 自愈素材：maxio.c + wifi-src.tar.gz(2.2MB) + modules-ensure.sh + 单元（已 enable）"

    # 刷新模块依赖。旧条件 `[[ -x $FN_ROOT_MNT/usr/bin/depmod ]]` 恒假 —— 基镜像里只有
    # /sbin/depmod → /bin/kmod，于是【depmod 从未运行】，modules.dep 不含 updates/kickpi-k1/*，
    # modprobe/modinfo/systemd-modules-load 对 maxio 全部无效（实机：
    # `modinfo: ERROR: Module maxio not found.`）。宿主 depmod -b 不执行目标架构二进制，
    # 跨架构可用，是这里的正解。
    if command -v depmod >/dev/null 2>&1; then
        depmod -b "$FN_ROOT_MNT" "$KREL" >/dev/null 2>&1 || fail "depmod -b $KREL 失败"
        grep -q "updates/kickpi-k1/maxio.ko" "$FN_ROOT_MNT/usr/lib/modules/$KREL/modules.dep" \
            || fail "modules.dep 未含 updates/kickpi-k1/maxio.ko → modprobe/modules-load 全废"
        echo "  ✓ depmod -b 完成，modules.dep 已含 updates/kickpi-k1/maxio.ko"
        for f in usr/src/kickpi-k1-modules/maxio.c \
                 usr/src/kickpi-k1-modules/wifi-src.tar.gz \
                 usr/local/sbin/kickpi-k1-modules-ensure.sh \
                 etc/systemd/system/kickpi-k1-modules-ensure.service; do
            [[ -f "$FN_ROOT_MNT/$f" ]] || fail "OTA 自愈件缺失: $f"
        done
        [[ -L "$FN_ROOT_MNT/etc/systemd/system/sysinit.target.wants/kickpi-k1-modules-ensure.service" ]] \
            || fail "OTA 自愈单元未 enable（sysinit.target.wants 缺链接）"
        echo "  ✓ OTA 自愈四件齐备且已 enable（换内核后自动重编 maxio + WiFi/BT 三件）"
    else
        fail "宿主缺少 depmod（kmod 包），无法刷新镜像 modules.dep"
    fi
fi

    # ── 修复飞牛自带扩容脚本的缺陷（实机实测的"重启黑屏"根因）──────────────────
    # /usr/trim/bin/resize-rootfs.sh 用 fdisk「先 d 删分区、再 n 新建」来扩容；
    # 本板镜像分区表是 GPT —— 分区重建会换掉随机 PARTUUID，于是【下一次启动】
    # root=PARTUUID=<旧值> 失配，卡在 "Waiting for root device"（首启正常、重启黑屏）。
    # 做法：包一层 —— 扩容前记下 PARTUUID，脚本跑完后用 sfdisk 写回，root= 始终有效。
    if [[ -f "$FN_ROOT_MNT/usr/trim/bin/resize-rootfs.sh" ]]; then
        cp -f "$FN_ROOT_MNT/usr/trim/bin/resize-rootfs.sh" \
              "$FN_ROOT_MNT/usr/trim/bin/resize-rootfs.sh.orig" 2>/dev/null || true
        cat > "$FN_ROOT_MNT/usr/trim/bin/resize-rootfs-kickpi-k1.sh" <<'WRAP'
#!/bin/bash
# KICKPI K1：飞牛自带 resize-rootfs.sh 用 fdisk 删/建分区扩容，会更换 GPT 的
# PARTUUID，导致下次启动 root=PARTUUID 失配（实测停在 "Waiting for root device"）。
# 这里在调用前后把原 PARTUUID 记下并写回。
rootdev=$(findmnt -n -o SOURCE / | sed 's~\[.*\]~~')
old_puuid="$(blkid -s PARTUUID -o value "$rootdev" 2>/dev/null)"
diskdevname=$(lsblk -n -d -o PKNAME "$rootdev")
[[ -z "$diskdevname" ]] && diskdevname=$(echo "$rootdev" | sed -e 's/^\/dev\///' | sed 's/p.*//')
diskdev="/dev/$diskdevname"
partindex=$(echo "$rootdev" | sed "s|^$diskdev||" | sed 's/^p//')

/usr/trim/bin/resize-rootfs.sh
rc=$?

if [[ -n "$old_puuid" ]]; then
    if sfdisk --part-uuid "$diskdev" "$partindex" "$old_puuid" >/dev/null 2>&1; then
        echo "KICKPI-K1: PARTUUID restored: $old_puuid"
    else
        echo "KICKPI-K1: WARNING failed to restore PARTUUID $old_puuid"
    fi
    partprobe "$diskdev" 2>/dev/null || true
fi
exit $rc
WRAP
        chmod +x "$FN_ROOT_MNT/usr/trim/bin/resize-rootfs-kickpi-k1.sh"
        # 单元可能在 /etc/systemd/system 也可能在 /usr/lib/systemd/system —— 两处都要覆盖
        UNIT_SRC=""
        for cand in "$FN_ROOT_MNT/etc/systemd/system/resize-rootfs.service" \
                    "$FN_ROOT_MNT/usr/lib/systemd/system/resize-rootfs.service"; do
            if [[ -f "$cand" && ! -L "$cand" ]]; then UNIT_SRC="$cand"; break; fi
        done
        UNIT_DST="$FN_ROOT_MNT/etc/systemd/system/resize-rootfs.service"
        if [[ -n "$UNIT_SRC" ]]; then
            cp -f "$UNIT_SRC" "$UNIT_SRC.orig-fnnas" 2>/dev/null || true
            # 改指包层脚本后统一落到 /etc/systemd/system（/etc 覆盖 /usr/lib）
            # ⚠ 旧写法 `sed … "$UNIT_SRC" > "$UNIT_DST"` 在 UNIT_SRC==UNIT_DST（单元就在
            #   /etc/systemd/system）时会先截断目标文件，sed 读到 0 字节 → 单元被写空 →
            #   下面的自证 grep 必失败 —— 这正是 run 37726365951/37732802163/37734267965
            #   三次 CI 失败的根因（取证实测 `sed f > f` size=0）。
            #   先写临时文件、校验改指成功、再原子替换。
            UNIT_TMP="$(mktemp)"
            # ⚠ 基镜像的这个单元【整份文件每行都带 2 个前导空格】（实测 cat -A：
            #   "  ExecStart=/usr/trim/bin/resize-rootfs.sh$"），旧的 `^ExecStart=` 锚点
            #   永远匹配不上 —— 这正是 run 37726365951/37732802163/37734267965 三次 CI 红的原因。
            #   改成允许前导空白并保留原缩进。
            sed -E 's#^([[:space:]]*)ExecStart=/usr/trim/bin/resize-rootfs\.sh(.*)$#\1ExecStart=/usr/trim/bin/resize-rootfs-kickpi-k1.sh\2#' \
                "$UNIT_SRC" > "$UNIT_TMP"
            if ! grep -q 'resize-rootfs-kickpi-k1.sh' "$UNIT_TMP"; then
                echo "    原单元 ExecStart 行（源文件，未改动）："
                grep -n 'ExecStart' "$UNIT_SRC" | cat -A | sed 's/^/      /' 
                rm -f "$UNIT_TMP"
                fail "resize-rootfs.service 的 ExecStart 形状与 sed 模式不匹配（未改指）"
            fi
            cp -f "$UNIT_TMP" "$UNIT_DST"; rm -f "$UNIT_TMP"
            echo "  ✓ resize-rootfs 单元（$UNIT_SRC → $UNIT_DST）已改指包层脚本"
        fi
        # 自证：包层脚本就位、单元（任一位置）已改指
        [[ -x "$FN_ROOT_MNT/usr/trim/bin/resize-rootfs-kickpi-k1.sh" ]] || fail "扩容包层脚本未就位"
        grep -q 'resize-rootfs-kickpi-k1.sh' "$UNIT_DST" \
            || fail "resize-rootfs.service 未指向包层脚本（扩容后 PARTUUID 会被换掉 → 重启黑屏）"
        echo "  ✓ 已修补 resize-rootfs（扩容后写回 PARTUUID，消除重启 'Waiting for root device'）"
    else
        echo "  ℹ 基镜像无 /usr/trim/bin/resize-rootfs.sh，跳过扩容补丁"
    fi

    # ── 4b) OS 层修复（逐条来自 TF 卡实测日志，固化进构建，保证一键复现）──────────
    # 这些对应实机日志里真实出现过的失败项，避免每次都靠事后手改卡。
    ASSETS="$FN_BOARD_DIR/assets"
    OSFIX="$FN_ROOT_MNT"

    # (1) 开机日志收集器：每次开机在 /boot/k1logs 落两份快照（45s / 180s），供离线精读
    install -Dm755 "$FN_ASSETS/k1-collect-boot-logs.sh" "$FN_ROOT_MNT/usr/local/sbin/k1-collect-boot-logs.sh"
    install -Dm644 "$FN_ASSETS/k1-collect-logs.service" "$FN_ROOT_MNT/etc/systemd/system/k1-collect-logs.service"
    install -Dm644 "$FN_ASSETS/k1-collect-logs.timer"   "$FN_ROOT_MNT/etc/systemd/system/k1-collect-logs.timer"
    mkdir -p "$FN_ROOT_MNT/etc/systemd/system/timers.target.wants"
    ln -sf ../k1-collect-logs.timer "$FN_ROOT_MNT/etc/systemd/system/timers.target.wants/k1-collect-logs.timer"

    # (2) modules-load 清单里去掉本内核加载不了的模块
    #     msr = x86 专用；md_mod = 本内核无此模块 → 都会让 systemd-modules-load.service 失败
    #     rga3 = 实机 8 次开机采集（16 个日志文件）一致：finit_module 返回 EFAULT（'Bad address'）。根因不是
    #     vermagic/符号（vermagic=6.18.18.c951-trim、modprobe --show-depends 解析通过、模块
    #     能跑到 init 里才失败），而是 init 调 rga_iommu_bind() 时先打印
    #     'rga_iommu: rga_iommu_bind, binding map scheduler failed!'、再打印
    #     'rga: rga iommu bind failed!'，最后返回 -14 (EFAULT) → systemd-modules-load
    #     每开机 FAILED，把整机 --failed 顶红。
    #     ⚠ 更正旧说法：rga3.ko 没有任何 MODULE_DEVICE_TABLE 别名（全树 3656 条 'alias of:'
    #     都来自别的模块、rga 相关 0 条），所以 udev **不会**按 compatible 自动加载它；
    #     改 DTS 的 compatible 也不会让它加载。要用 RGA 必须先在实机修好 rga_iommu_bind
    #     的 EFAULT（DT 侧 rga@fdeb0000 已 okay），验证能插再把 rga3 放回本清单，别硬来。
    # ── 【2026-10-27 实机翻案：rga3 必须保留，已从上面的清单里拿掉】──────────────
    #     翻案依据（K1 / TF 卡 / DTB sha256 9ab5b742 = 媒体簇对齐官方 R5S 之后的那版，
    #     含 rk_rga@fdeb0000(rockchip,rga2)、rga@fdeb0000 的 reg=0x180）：
    #       modprobe rga3           → rc=0
    #       开机自动加载            → lsmod 有 rga3(147456)，systemd-modules-load active
    #       dmesg                   → 'rga2 fdeb0000.rk_rga: probe successfully, irq=120, hw_version:3.2.63318'
    #                                 'rga_iommu: IOMMU binding successfully, default mapping core[0x4]'
    #                                 'rga: Module initialized. v1.3.4'
    #       零失败                  → 没有任何 'binding map scheduler failed' / 'rga iommu bind failed'
    #     结论：当初的 EFAULT 是**旧 DTB**（缺 rga2 节点 / rga reg 段不对）导致 iommu 绑不上，
    #     不是 rga3.ko 本身的问题。DTB 修好后 rga3 必须保留 —— 摘掉 = 整机没有 RGA 硬件加速。
    for pair in "modules.conf:msr" "trim_md_mod.conf:md_mod"; do
        f="${pair%%:*}"; m="${pair##*:}"
        p="$FN_ROOT_MNT/etc/modules-load.d/$f"
        if [[ -f "$p" ]] && grep -qE "^${m}$" "$p"; then
            cp -f "$p" "$p.orig-fnnas"
            sed -i "/^${m}$/d" "$p"
            echo "  ✓ 移除 $f 里本内核加载不了的模块 $m"
        fi
    done

    # (3) 本板无对应硬件的服务一律 mask（与日志里那几条 FAILED 一一对应）
    #     pwm-fancontrol = 本板风扇是 GPIO 控制；nut-* = 无 UPS；smartmontools = 无磁盘；exim4 = 未配置
    #     ⚠ 2026-10-27 补漏：exim4 是 **SysV 脚本**（只有 /etc/init.d/exim4，没有 .service 文件），
    #     旧写法只查 systemd unit 文件 → 分支从不触发 → 每次开机 exim4.service(LBS, generated)
    #     照样启动并 failed（K1 TF 实机：'either install a certificate or change
    #     tls_advertise_hosts option' → exit 1）。现在把 init.d 存在也算命中。
    for u in pwm-fancontrol nut-monitor nut-server smartmontools exim4; do
        hit=0
        for d in "$FN_ROOT_MNT/etc/systemd/system" "$FN_ROOT_MNT/usr/lib/systemd/system" "$FN_ROOT_MNT/lib/systemd/system"; do
            [[ -f "$d/$u.service" && ! -L "$d/$u.service" ]] && hit=1
        done
        # SysV 脚本（systemd-sysv-generator 会为它生成 $u.service，mask 同名 unit 即可拦住）
        [[ -f "$FN_ROOT_MNT/etc/init.d/$u" ]] && hit=1
        if [[ "$hit" = 1 ]]; then
            ln -sf /dev/null "$FN_ROOT_MNT/etc/systemd/system/$u.service"
            echo "  ✓ mask $u.service"
        fi
    done

    # (3b) ifupdown 是残留：本镜像由 NetworkManager + fnOS 自己的 network_service 管网，
    #      /etc/network/interfaces 根本不存在 → networking.service 每次开机报
    #      'ifup: couldn't open interfaces file'，把网口真正的报错埋掉。
    #      无条件 mask —— 旧写法用 `-f` 只查 /etc 下两个路径，而这个单元实际在 /usr/lib 下、
    #      /etc 下的 wants 又是断链（-f 恒假）→ 分支从不触发，自证随即判红。
    rm -f "$FN_ROOT_MNT/etc/systemd/system/multi-user.target.wants/networking.service" || true
    ln -sf /dev/null "$FN_ROOT_MNT/etc/systemd/system/networking.service"
    echo "  ✓ mask networking.service（ifupdown 残留；NM 才是本网的管理者）"

    # (4) 内核日志级别：产品口径 **不得带 loglevel=7 / ignore_loglevel**（2026-10-27 改判）
    #     历史：本段曾无条件把 "cma=256M loglevel=7 ignore_loglevel" 写进 fnEnv 的 extraargs，
    #     是调试期抓串口日志用的。代价：boot.scr 拼出的 loglevel=${verbosity} 被 ignore_loglevel
    #     顶掉 → 开机全程刷屏、并压低吞吐；而且它会随镜像一起发布（实机取证：设备 fnEnv 正是这串）。
    #     现在改成反向：发现调试参数就剥掉，只保留官方 R5S 口径的 cma=256M。
    if [[ -n "${BOOT_PART:-}" ]]; then
        mount "$BOOT_PART" "$BOOT_MNT" 2>/dev/null || true
        if mountpoint -q "$BOOT_MNT" && [[ -f "$BOOT_MNT/fnEnv.txt" ]]; then
            cur_ex="$(grep '^extraargs=' "$BOOT_MNT/fnEnv.txt" | head -1 || true)"
            if [[ "$cur_ex" == *loglevel* ]]; then
                fnenv_set extraargs "extraargs=cma=256M"
                echo "  ✓ fnEnv extraargs 已剥掉调试参数 → extraargs=cma=256M"
            fi
            sync
            umount_safe "$BOOT_MNT"
        fi
    fi

    # (5) EEE/LPI：**不再关闭**（2026-10-17 改判）
    #     历史：2026-10-13 曾按"EEE 唤醒时序在 dwmac + PHY 上翻车 → 整口间歇 Link Down"
    #     判定装了脚本+开机服务+NM dispatcher 三层关闭件。2026-10-17 在主路由 T68M 上按日志复核推翻：
    #     EEE 本就处于关闭态时掉线照样发生，且 141 次掉线每次都伴随对端 1–5 s 内重新 DHCP（对端在重启），
    #     因此关闭 EEE 不是该症状的解。按官方默认保持开启，镜像里不得再装任何 EEE 关闭件（下方反向自证）。
    # (5c) 存量系统【在线修复】：本脚本的决策（清除历史 EEE 关闭件 / mask 厂商单元 / webdav 权限位 /
    #      K1 卡 FAT 脏位）也能作用到已经跑着的飞牛系统上 —— 不必重刷镜像。
    #      同时装一个首启 oneshot（marker 防重复），保证新刷镜像开箱即自愈。
    install -Dm755 "$FN_ASSETS/fnos-fix-log-errors.sh" "$FN_ROOT_MNT/usr/local/sbin/fnos-fix-log-errors.sh"
    {
        echo "[Unit]"
        echo "Description=fnOS(KICKPI K1): first-boot log-error fixes (masks / webdav / cma)"
        echo "After=multi-user.target"
        echo "ConditionPathExists=!/var/lib/fnos-fix-log-errors.done"
        echo ""
        echo "[Service]"
        echo "Type=oneshot"
        echo "ExecStart=/usr/local/sbin/fnos-fix-log-errors.sh"
        echo "ExecStartPost=/bin/sh -c 'mkdir -p /var/lib && touch /var/lib/fnos-fix-log-errors.done'"
        echo "RemainAfterExit=yes"
        echo ""
        echo "[Install]"
        echo "WantedBy=multi-user.target"
    } > "$FN_ROOT_MNT/etc/systemd/system/fnos-fix-log-errors.service"
    ln -sf ../fnos-fix-log-errors.service \
        "$FN_ROOT_MNT/etc/systemd/system/multi-user.target.wants/fnos-fix-log-errors.service"
    echo "  ✓ 已装首启自愈单元（fnos-fix-log-errors.service；marker 防重复执行）"

    # 自证：缺任何一项都算构建失败（只看“文件存在”不算 —— mask 必须是指向 /dev/null 的软链）
    [[ -x "$FN_ROOT_MNT/usr/local/sbin/k1-collect-boot-logs.sh" ]] || fail "日志收集脚本未就位"
    # EEE 反向自证（与官方默认一致：镜像里不得出现任何 EEE 关闭件）
    for f in usr/local/sbin/kickpi-k1-eee-off.sh \
             etc/systemd/system/kickpi-k1-eee-off.service \
             etc/NetworkManager/dispatcher.d/90-kickpi-k1-eee-off; do
        [[ -e "$FN_ROOT_MNT/$f" ]] && fail "镜像里仍有 EEE 关闭件: $f（与官方默认不一致）"
    done
    [[ -L "$FN_ROOT_MNT/etc/systemd/system/multi-user.target.wants/kickpi-k1-eee-off.service" ]] \
        && fail "EEE 关闭服务仍被 enable"
    [[ -x "$FN_ROOT_MNT/usr/sbin/ethtool" || -x "$FN_ROOT_MNT/usr/bin/ethtool" ]] \
        || echo "  · 提示：镜像无 ethtool（不影响功能，仅现场取证不便）"
    # 存量系统在线修复件 + 首启自愈单元自证
    [[ -x "$FN_ROOT_MNT/usr/local/sbin/fnos-fix-log-errors.sh" ]] || fail "存量系统修复件未就位"
    bash -n "$FN_ROOT_MNT/usr/local/sbin/fnos-fix-log-errors.sh" || fail "fnos-fix-log-errors.sh 语法错误"
    [[ -L "$FN_ROOT_MNT/etc/systemd/system/multi-user.target.wants/fnos-fix-log-errors.service" ]] \
        || fail "首启自愈单元未启用"
    grep -q 'fnos-fix-log-errors.done' "$FN_ROOT_MNT/etc/systemd/system/fnos-fix-log-errors.service" \
        || fail "首启自愈单元缺 marker 条件（会每次开机重跑）"
    [[ -e "$FN_ROOT_MNT/etc/systemd/system/timers.target.wants/k1-collect-logs.timer" ]] || fail "日志收集定时器未启用"
    # mask 自证：单元【存在于镜像里】才要求已 mask（exim4 等在本基镜像中根本不存在，
    # 一刀切断言会把好构建判死；“存在却没 mask” 才是真问题）
    for u in pwm-fancontrol nut-monitor nut-server smartmontools exim4 networking; do
        # SysV 脚本也算「存在于镜像」——它会被 systemd-sysv-generator 生成 $u.service
        # （exim4 就是这种：只有 /etc/init.d/exim4，旧自证只查 .service 文件 → 假绿）
        if [[ -e "$FN_ROOT_MNT/etc/systemd/system/$u.service" || -e "$FN_ROOT_MNT/usr/lib/systemd/system/$u.service" \
              || -e "$FN_ROOT_MNT/lib/systemd/system/$u.service" || -f "$FN_ROOT_MNT/etc/init.d/$u" ]]; then
            if ! { [[ -L "$FN_ROOT_MNT/etc/systemd/system/$u.service" ]] \
                    && [[ "$(readlink "$FN_ROOT_MNT/etc/systemd/system/$u.service")" == "/dev/null" ]]; }; then
                fail "$u 存在于镜像（systemd unit 或 /etc/init.d 脚本）但未真正 masked（自证要求 /etc 下指向 /dev/null 的软链）"
            fi
        fi
    done
    [[ ! -e "$FN_ROOT_MNT/etc/systemd/system/multi-user.target.wants/networking.service" ]] \
        || fail "networking.service 仍在 multi-user.target.wants（开机仍会报 ifup 空配置）"
    for pair in "modules.conf:msr" "trim_md_mod.conf:md_mod"; do
        f="${pair%%:*}"; m="${pair##*:}"
        p="$FN_ROOT_MNT/etc/modules-load.d/$f"
        if [[ -f "$p" ]] && grep -qE "^${m}$" "$p"; then
            fail "$f 仍含本内核跑不了的模块 $m（会让 systemd-modules-load 开机失败）"
        fi
    done
    # rga3 / rknpu / rk_vcodec 反向自证：必须【在】开机清单里（2026-10-27 翻案，见 (2) 段）
    #   摘掉 rga3 的旧决策会让整机没有 RGA 硬件加速，这条门禁专门防它再被摘。
    RC="$FN_ROOT_MNT/etc/modules-load.d/trim-rk_vcodec.conf"
    [[ -f "$RC" ]] || fail "镜像缺 modules-load.d/trim-rk_vcodec.conf"
    for m in rga3 rknpu rk_vcodec; do
        grep -qx "$m" "$RC" || fail "trim-rk_vcodec.conf 缺 $m（RGA/NPU/VPU 加速不可用；rga3 的「摘掉」结论已被 DTB 修复推翻）"
    done
    echo "  ✓ modules-load 含 rga3 / rknpu / rk_vcodec（RGA 硬件加速不会被静默摘掉）"
    # 网口门禁：MAC/PHY 驱动必须【全部】显式列入开机清单。
    # 只放 maxio 是历史 bug —— dwmac_rk 一旦交给 udev 自动加载，实机就是开机不加载、
    # 灯全灭。这里逐个断言，缺一个即构建失败。
    for _m in maxio stmmac dwmac_rk; do
        grep -qs "^${_m}\$" "$FN_ROOT_MNT/etc/modules-load.d/kickpi-k1.conf" \
            || fail "kickpi-k1.conf 缺 $_m（MAC/PHY 驱动未显式开机加载 → 网口起不来、灯不亮）"
    done
    # 顺序门禁：maxio 必须排在 stmmac/dwmac_rk 之前
    [[ "$(grep -v '^#' "$FN_ROOT_MNT/etc/modules-load.d/kickpi-k1.conf" | grep -v '^$' | head -1)" == "maxio" ]] \
        || fail "kickpi-k1.conf 首个模块不是 maxio（PHY 必须先于 MAC 注册）"
    # 第二道保险：绝对路径单元也必须确定性拉起 dwmac_rk
    grep -qs 'modprobe dwmac_rk' "$FN_ROOT_MNT/etc/systemd/system/kickpi-k1-modules.service" \
        || fail "kickpi-k1-modules.service 未用 modprobe 拉起 dwmac_rk"
    # 引号门禁：ExecStart 必须分词成恰好 3 项（sh / -c / 完整脚本）。
    # 引号嵌套一旦被破坏（提示语里出现引号/空格/括号），sh -c 只会执行第一条命令，
    # 后面所有 insmod/modprobe 全被当成位置参数静默丢弃 —— 网口驱动就永远加载不上。
    if command -v python3 >/dev/null 2>&1; then
        _es="$(grep '^ExecStart=' "$FN_ROOT_MNT/etc/systemd/system/kickpi-k1-modules.service" | sed 's/^ExecStart=//')"
        _n="$(python3 -c 'import shlex,sys; print(len(shlex.split(sys.argv[1])))' "$_es" 2>/dev/null || echo 0)"
        [[ "$_n" == "3" ]] || fail "kickpi-k1-modules.service ExecStart 分词成 $_n 项（应为 3）→ sh -c 只会跑第一条命令"
    fi
    [[ -f "$FN_ROOT_MNT/etc/modprobe.d/kickpi-k1.conf" ]] || fail "缺 modprobe.d softdep（maxio 先于 dwmac_rk）"
    # (5) 【在线更新防护】板级模块自愈 —— 2026-10-27 整理：全仓只保留一套实现
    # 飞牛在线更新会装新内核，旧 .ko 的 vermagic 绑死旧 release → 网口退化/WiFi 消失。现行链路：
    #   · 源码：/usr/src/kickpi-k1-modules/{maxio.c,wifi-src.tar.gz}（上面 4) 段注入，唯一一处）
    #   · 编译：/usr/local/sbin/kickpi-k1-modules-ensure.sh（唯一实现；接受内核 release 参数）
    #   · 触发：/etc/kernel/postinst.d/zz-kickpi-k1-modules（装内核即编）+ 开机
    #           kickpi-k1-modules.service（按 uname -r 定位，头文件晚到也能补编）
    #   · 加载：/usr/local/sbin/kickpi-k1-load-modules（唯一入口；modules-load.d/softdep 为二重保险）
    # 历史（已删除，别再捡回来）：第二套源码目录 /usr/src/kickpi-k1/ + 第二套编译脚本
    #   assets/kickpi-k1-build-modules.sh + 构建期 git clone 上游 —— 与仓内 wifi-src.tar.gz 重复、
    #   且让构建依赖外网（离线不可复现）。
    install -Dm755 "$FN_ASSETS/kickpi-k1-load-modules"     "$FN_ROOT_MNT/usr/local/sbin/kickpi-k1-load-modules"
    install -Dm755 "$FN_ASSETS/zz-kickpi-k1-modules"       "$FN_ROOT_MNT/etc/kernel/postinst.d/zz-kickpi-k1-modules"
    # 开机单元按【运行内核】定位（覆盖前面写死 release 的版本）
    cat > "$FN_ROOT_MNT/etc/systemd/system/kickpi-k1-modules.service" <<'K1EOF'
[Unit]
Description=Load KICKPI K1 board modules for the RUNNING kernel (self-heal on new kernel)
DefaultDependencies=no
Before=network-pre.target systemd-modules-load.service
After=local-fs.target

[Service]
Type=oneshot
RemainAfterExit=yes
# uname -r 在这里是 sh 展开，systemd 不做变量替换 → 始终作用于当前运行内核。
# 先按运行内核补编（幂等：四件都已是本版就秒过），再加载，最后确保两个 GMAC 驱动在位。
ExecStart=/bin/sh -c "/usr/local/sbin/kickpi-k1-modules-ensure.sh; /usr/local/sbin/kickpi-k1-load-modules; /sbin/modprobe dwmac_rk"

[Install]
WantedBy=sysinit.target
K1EOF
    ln -sf ../kickpi-k1-modules.service \
        "$FN_ROOT_MNT/etc/systemd/system/sysinit.target.wants/kickpi-k1-modules.service"
    echo "  ✓ 已装板级模块自愈链（唯一源码目录 + postinst 钩子 + 按 uname -r 的开机单元）"
    [[ -x "$FN_ROOT_MNT/usr/local/sbin/kickpi-k1-modules-ensure.sh" ]] \
        || fail "自愈脚本 kickpi-k1-modules-ensure.sh 未就位"
    [[ -x "$FN_ROOT_MNT/etc/kernel/postinst.d/zz-kickpi-k1-modules" ]] \
        || fail "zz-kickpi-k1-modules 未就位（新内核装完不会自动重编板级模块 → 更新后网口全灭）"
    [[ -f "$FN_ROOT_MNT/usr/src/kickpi-k1-modules/maxio.c" ]] || fail "maxio.c 源未注入（设备端无法随内核重编）"
    [[ -f "$FN_ROOT_MNT/usr/src/kickpi-k1-modules/wifi-src.tar.gz" ]] || fail "WiFi/BT 源码未注入（换内核后 WiFi 无法自愈）"
    [[ ! -e "$FN_ROOT_MNT/usr/src/kickpi-k1" ]] || fail "残留第二套源码目录 /usr/src/kickpi-k1（已废弃，会误导诊断）"
    grep -qs 'uname -r' "$FN_ROOT_MNT/etc/systemd/system/kickpi-k1-modules.service" \
        || fail "kickpi-k1-modules.service 未按 uname -r 定位（在线更新后会加载不到模块）"

    echo "  ✓ OS 层修复已固化（日志收集 / 模块清单 / 服务 mask / 内核日志级别 / 在线更新自愈）"

# OTA 引导同步脚本（若基镜像自带则保留）
# umount 加固：实测出现过 "target is busy" 让 set -e 直接退出（明明该做的都做完了）。
# 先 sync 落盘，再重试，最后惰性卸载兜底。
sync
