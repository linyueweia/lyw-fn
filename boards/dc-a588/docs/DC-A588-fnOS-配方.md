# DC-A588 移植官方飞牛内核：可用配方（2026-11-30 固化）

## 结论与裁定（当日三次翻转，最终版）

1. 初版：按"厂商魔改飞牛固件（GB-FNNAS-A588，实机可启动、WiFi 正常）"做
   vendor 6.1 配方 —— 真件指纹 `rockchip,iommu-v2` ×21 / `rk3588-iommu` ×0。
2. 用户裁定一：lyw-hk 的方法论是"在飞牛官方内核树里编 DTS"，_vendor 树不对_。
3. 用户裁定二（终）：**厂商魔改固件的内核根本不是官方飞牛内核，不能在线更新；
   GPU 驱动装不上（NPU 可以装）。必须把 DC-A588 移植到官方飞牛内核树
   （unifreq/linux-6.18.y），确保所有功能正常。**

vendor 6.1 配方整版废弃（DTS 留档 refs/vendor-baseline/），本文件为最终配方。

## 一、母本与三件

母本：官方 fnOS arm64 基镜像（`fnnas-official-arm64-image_rockchip`，
linyueweia/fnnas-base-images release，与 lyw-hk 同源）。
GPT：p1 BOOT ext4 @LBA65536 380MiB / p2 rootfs；uboot 区 = RKNS@0x8000 + FIT@0x800000。

| # | 件 | 位置 | 做法 |
|---|---|---|---|
| 1 | u-boot 载荷 | 镜像 [17408B, 16MiB) | 标准 A 仓内自建：主线 U-Boot v2026.04 + rkbin（`common/build-uboot.sh dc-a588` 产 `u-boot-rockchip.bin`，配置在 `uboot/`） |
| 2 | 板级 DTB | p1 /dtb/rockchip/rk3588-dc-a588.dtb | 本仓 CI 编译产物 |
| 3 | fnEnv.txt | p1 /fnEnv.txt | 官方键 + kernelfile + fdtfile；无 initrdfile |

- 17408B 起点 = LBA34（GPT 分区项区结束处），注入不碰母本分区表。
- 16MiB 止点 = r35 FAT boot 分区起点，idbloader+FIT 完整覆盖
  （r35 布局：RKNS@0x8000 / FIT@0x800000 / FAT@16MiB）。
- 历史说明（2026-12-20 前）：早期版本使用 r35 固件引导块切片；现已统一为**标准 A 仓内自建 U-Boot**
  （主线 v2026.04 + rkbin DDR/BL31 + binman），不再存放任何预构建载荷二进制；配置与构建方式见 `uboot/README.md`。
- fnEnv 无 initrdfile —— 官方就是无 initrd 启动，别往上塞。

## 二、内核树与 DTB

- 树：unifreq/linux-6.18.y @ main（官方飞牛 6.18.18.cXXX-trim 的来源树）。
- 移植骨架 = 同厂兄弟板 `rk3588-lz-d3588.dts`（jjm2473 移植、已上游进树）。
- include 链：rk3588.dtsi + rk3588-rk806-single.dtsi（rk806 全轨 + system-power-controller，
  电压轨双标签 vdd_gpu_s0/vdd_gpu_mem_s0 等与厂商引用名完全兼容）
  + **rk3588-vngpu.dtsi**（厂商媒体全家桶：mpp_srv/vdpu/rkvdec-v2/rkvenc/jpegd/
  jpege/iep/rga/av1d/rknpu/厂商 GPU/rng/crypto/system_monitor）
  + **rk3588-vgnpu-supply.dtsi**（rkvenc0/1、gpu、rknpu 供电）。
- 兼容串核对（飞牛厂商模块 of_match，lyw-hk 取证）9/9 中 8：
  mpp-service ✓ / rk3588-rknpu ✓ / mali-valhall ✓ / rga3_core0 ✓ /
  rkv-decoder-v2 ✓ / vpu-encoder-v2 ✓ / rkv-encoder-v2-core ✓ / ccu ✓；
  GPU 节点 = 两串 "rockchip,rk3588-mali-csf" / "arm,mali-valhall"（官方 T6 逐字同款）
  —— 禁写 "arm,mali-bifrost"（panfrost 的 match 表里有，抢走后 GPU 全黑）、
  禁写 "arm,mali-valhall-csf" 与 "rockchip,rk3588-mali"（panthor 的串）；
  gpu-panthor@fb000000 节点必须保持 disabled
  （vngpu 原值只有第三串；飞牛 6.18 的 rkgpu_bifrost_csf.ko 认前两串，并列后两代都能绑）。
- iommu 命名混合：主线节点 rockchip,rk3588-iommu ×19 + vngpu 厂商节点
  rockchip,iommu-v2 ×14 —— 与 lz-d3588 上游态一致，两种驱动路径都在。

## 三、板级行为差异（全部有意）

| # | 项 | 厂商版 | 官方版 | 依据 |
|---|---|---|---|---|
| 1 | /chosen | 继承 bootargs（含 root=PARTUUID=614e0000-0000） | 只有 stdout-path | 2026-11-30 挂根事故 |
| 2 | fiq-debugger | 存在（已 disabled） | 本树无此节点 | 官方飞牛口径；uart2 直出 ttyS2 |
| 3 | /memory | — | 不写 | u-boot fdt_fixup_memory 注入（lyw-hk 对照实验） |
| 4 | GPU/NPU/媒体 | vendor 6.1 节点 | vngpu 全家桶 | 飞牛模块 of_match |
| 5 | WiFi AP6275P | PCIe l0 + PERST GPIO1_B4 + skip-scan-in-resume | 同 + WL_REG_ON 供电 + `pcie@0,0/wifi@0,0`（pci14e4,449d，LPO=hym8563） | 2026-12-20 修复（见 §六）：主线 6.18 brcmfmac 原生支持 43752，缺 LPO 子节点才报 FW failed to initialize |
| 6 | EEE | eee-broken-1000t | 同，保留（并入 mdio0 phy@1） | RTL8211F 静默丢包 |
| 7 | 蓝牙 | wireless-bluetooth + bluetooth-platdata（clocks=hym8563） | uart8 + serdev `brcm,bcm43752-bt`（ext_clock=hym8563） | 厂商驱动不在本树，用主线 hci_bcm 等价物；三根控制脚与真件逐字一致 |
| 8 | IR | pwm11 remotectl | **不移植** | remotectl 是 Android BSP 厂商驱动 |
| 9 | LCD/MIPI/触摸/摄像头 | 大量厂商节点 | 不移植 | 本板无屏无摄像头 |
| 10 | 音频 | rockchip,multicodecs-card（厂商驱动） | 主线 simple-audio-card + es8328 | 主线驱动匹配 everest,es8328 |
| 10b | 红外 | rockchip,remotectl-pwm（Android BSP 驱动） | gpio-ir-receiver（GPIO3_PD5，原 pwm11m3） | 6.18 树无 remotectl；按键映射由 rc-core/ir-keytable 加载 |
| 11 | USB | usbdrd3_0 host+extcon / usbhost3_0 | usb_host0/1/2_xhci 全 host | 主线标签；extcon 是厂商绑定 |
| 12 | 电源域/OPP | rockchip,system-monitor | vngpu 自带 + pd_gpu/pd_npu | lz-d3588 同款 |
| 13 | CAN0 | &can0 okay（can0m0，GPIO0_C0/C1） | **同，保留** | 真件 fea50000 okay；2026-11-30 移植复查时补入 |
| 14 | DP0/DP1 | 公共树遗留 okay（无 connector） | **不开** | 规格书无 DP/Type-C 口，DP 与 USB3 共用 usbdp_phy 二选一；真件 endpoint 均 disabled |
| 15 | suspend 电压轨状态 | regulator-state-mem ×6 | **不移植** | 真件无 rockchip_suspend；NAS 不休眠 |

## 四、门禁（CI 逐条断言）

DTB 层 `gates/dts-gate.sh`：身份 / 无 bootargs / uart2 + 无 fiq /
WiFi PCIe 三件套 / GPU valhall-csf / NPU 三核三 MMU / 媒体 6 兼容串 /
vop+hdmi0+hdmi1+hdmirx / 显示链 endpoint / gmac0 rgmii-rxid+tx_delay+EEE /
RTL8111 口 / eMMC hs400es / sdmmc / USB3 host / PMIC 断电 / RTC / es8388 /
无 /memory / console-rootfs-gate。
镜像层 `common/image-gate.sh`：GPT + RKNS + FIT + u-boot 载荷逐字节 /
DTB 逐字节 + 门禁 / fnEnv 三键 / boot.scr / 无 extlinux / board.json 判据 /
p2 rootfs 魔数 / OS 层 mask 与两件系统服务 enable 自证。
CI 前置 `tools/verify-all.sh` 里的 board.json 逐板判据（1 正例 + 6 负例，秒级，
hk 同款步骤位置）：判据必须能拦红，否则等于没有判据——hk 的 fan 段就是这样丢的。

## 五、实机验收命令（上板直接跑）

```sh
uname -a                          # 6.18.18.cXXX-trim（官方飞牛内核）
cat /proc/cmdline                 # root=PARTUUID/UUID=... cma=256M（无 614e0000）
ls /dev/ttyS2                     # 在（无 fiq 抢占）
grep -E "MemTotal|CmaTotal" /proc/meminfo
lspci -nn | grep -i broadcom      # 应见 14e4:449d（AP6275P；需 WL_REG_ON 上电）
dmesg | grep -iE 'brcmfmac|43752' # 应见 brcmfmac43752-pcie 固件加载成功、LPO clock enable
ip link | grep wlan0              # 应出现 wlan0
ls /dev/dri 2>/dev/null           # GPU 驱动装好后应出现
dmesg | grep -iE 'rknpu|rocket'   # NPU 三核
lsblk                             # eMMC/TF/SATA
```

## 六、首次实机验证预案

- 引导失败特征与定位：lyw-hk「u-boot 打点法」
  （0x10 脚本执行 → 0x12 读到 p1 → 0x21 内核 → 0x31 DTB → 0x51 已 booti）。
- 若 r35 u-boot 的 distro_bootcmd 扫不到 p1 的 boot.scr：
  检查串口 boot_targets 输出；备选方案是从 r35 boot.scr 改造（保 DDR init、
  换 root= 指向 p2）——但那属于自造引导链，除非三件套实机失败才考虑。
- WiFi AP6275P（2026-12-20 重新修复并启用）：2026-12-04 曾因实机
  `brcmf_pcie_download_fw_nvram: FW failed to initialize` 把 `pcie2x1l0` +
  `wifi_wl_reg_on` 关闭，并误判为主线 brcmfmac 不支持 43752。复查源码与主线
  同型板（rk3588-evb1-v10 / armsom-sige7 / khadas-edge2）后确认：
  1. 飞牛 6.18 树 `brcmfmac` 驱动 pcie.c 的 `brcmf_pcie_fwnames[]` 已含
     `BRCMF_FW_ENTRY(BRCM_CC_43752_CHIP_ID, ..., 43752)`，且 of.c 有
     `devm_clk_get_optional_enabled_with_rate(dev, "lpo", 32768)`；
  2. 官方 rootfs 已自带 `/lib/firmware/brcm/brcmfmac43752-pcie.{bin,txt,clm_blob}`；
  3. 真正缺的是设备树里 AP6275P 的 PCI 子节点 `pcie@0,0/wifi@0,0`：
     没有它，brcmfmac 拿不到 `clocks = <&hym8563>` / `clock-names = "lpo"`，
     HYM8563 的 32.768kHz CLKOUT 没有消费者而保持关闭，模组缺 LPO 时钟，
     固件下载后 ARM 不启动 → 正是 `FW failed to initialize`。
  修复：恢复 `pcie2x1l0` okay（`vpcie3v3-supply = <&wifi_wl_reg_on>` 保证
  WL_REG_ON 上电先于去复位）、新增 `pcie@0,0` / `wifi@0,0`（compatible
  `pci14e4,449d`、`clocks = <&hym8563>`、`clock-names = "lpo"`），BT serdev
  也补 `clocks = <&hym8563>` / `clock-names = "ext_clock"`。

## 七、对齐 hk 的板级件（2026-11-30 深夜补齐，"彻底完美一致"）

hk 配方里四件 OS/板级层的东西，GF 全部按 hk 模式移植（判定差异逐条注明）：

| # | 件 | hk（H88K） | GF（DC-A588） | 依据 |
|---|---|---|---|---|
| 1 | board.json | assets/h88k（2 LED + 1 fan） | assets/dc-a588（1 work LED + **1 fan**） | 板上只有一颗 work LED，实机确证接 **GPIO4_B0**；12V 风扇（pwm3/pwm-fan）交给**原厂** pwm-fancontrol 调速，曲线 **16℃ 起转 / 42℃ 全速**，靠 `temp_div=350` 把真实 16..42℃ 映射到 fancontrol 的 45..120℃ 感知区间（原厂满速点固定 120℃）；5V 风扇由 vcc5v0-fan 常开 |
| 2 | mask 服务 | nut-monitor/nut-server/exim4 | 同款三条（**不含 pwm-fancontrol**） | 早期误判"基础镜像无 pwm-fancontrol"并 mask 了它，导致 fan 段写了也没人调、风扇停在 probe 默认满速；2026-12-04 实机确认该 unit 是官方件（WantedBy=sysinit.target），改为**必须启用**并加自证 |
| 3 | MAC 稳定件 | h88k-set-mac（r8169×2 + GMAC 无出厂 MAC） | dc-a588-set-mac（r8169 + dwmac_rk） | 真件 DTB ethernet@fe1b0000 无 mac-address 属性，与 hk 教训同源 |
| 4 | NPU 钉死件 | 钉 NPU_CORE_0（官方 T6 DTB 只开 core0） | 钉 **NPU_CORE_ALL**（本仓 DTB 三核全开） | rknnlite 默认 AUTO 随机选核；两板 DTB 意图不同故钉值不同 |

判据单一真源：common/board-json-check.py（构建期与镜像自证共用同一份代码，
hk 历史事故：内联副本与 assets 并存 → CI 落地缺段 → 服务每开机 failed）。

## 八、CI 事故记录（2026-11-30 晚，两仓三败，全部定位）

| run | 仓 | 失败步 | 根因 | 修复 |
|---|---|---|---|---|
| hk #61/#62 | lyw-hk | Fetch base image（还没下载） | **匿名 GitHub API 限流 403**：tag 自适应 curl 不带 Token，匿名限额 60 次/h/IP，runner 共享出口 IP 常耗尽；同 commit run#60（10-28）成功纯属当时 IP 运气 | curl 加 `Authorization: Bearer github.token`（hk 93be51cf / GF 同步修） |
| GF run#6 | GF | 镜像自证第 4 步 | 自证脚本 btrfs 魔数偏移读错：`_BHRfS_M` 在分区起点 +65536 **+64**（superblock = csum32+fsid16+bytenr8+flags8 后才是 magic），且魔数是 8 字节不是 7 字节 | 按 +65600 读 8 字节比对 `_BHRfS_M`（本地 mkfs.btrfs 实测） |
| GF run#3/#5 | GF | 装配 p1 挂载 | step2 注入 u-boot 后误加 `truncate` 把整盘削到 16MiB → GPT 备份表丢失 | 删 truncate + 尺寸不变断言（55cd159 已修，hk 标准脚本本无此行） |

> 历史记录：预构建载荷时代窗口 [17408B, 16MiB) 需精确填满（16759808 B）；
> 标准 A 之后由 `common/build-uboot.sh` 产出 `u-boot-rockchip.bin` 并校验窗口魔数
> （`RKNS@0x8000` / `FIT@0x800000`），`common/image-gate.sh` 逐字节核对。

**装配 IO 已回归 hk 原样**（2026-11-30 20:3x）：run#9 用 debugfs 离线写 p1 已成功
出包（step9 装配 / step10 自证全绿），但那是 run#3 误判（把 truncate 事故当成
loop 节点竞态）留下的自造路径。既然 hk 的 losetup + mount 在 run#63 跑通，
`build-a588-fnos.sh` 第 3) 段已逐句改回 hk 写法（挂 p1 写 DTB/fnEnv/board.json
→ 挂 p2 做 OS 修复 → 统一 umount），镜像产物不受影响，行为与 hk 完全同构。

## 规格书（DC-A588-V04）逐项对账

| 规格书条目 | 落到哪个节点 | 状态 | 备注 |
|---|---|---|---|
| 双千兆 RJ45 | `ethernet@fe1b0000`(GMAC0) + `pcie2x1l1`(RTL8111) | 开 | 板上第二个口走 PCIe 网卡 |
| WiFi6 + BT5.0（AP6275P） | `pcie2x1l0` + `pcie@0,0/wifi@0,0`(pci14e4,449d, LPO=hym8563) + PERST#=GPIO1_B4 + WL_REG_ON=GPIO0_C4；BT：uart8 + `brcm,bcm43752-bt` | 开 | BT 控制脚 BT_REG_ON=GPIO0_C6 / HOST_WAKE_BT=GPIO0_C5 / BT_WAKE_HOST=GPIO0_PA0；固件用飞牛 rootfs 自带 brcmfmac43752-pcie.* |
| USB 5×Host + 1×OTG | fc400000/fcd00000 host、fc000000 otg、EHCI/OHCI×2 | 开 | 厂商真件同款 |
| SATA3.0 | `sata@fe210000` | 开 | |
| eMMC / TF | `mmc@fe2e0000` / `mmc@fe2c0000` | 开 | hs400es / sdr104 |
| CAN | `can@fea50000` | 开 | can1/can2 真件关 |
| HDMI OUT ×2 / IN ×1 | `hdmi@fde80000`/`fde a0000`/`hdmi_receiver@fdee0000` | 开 | |
| 串口 ×4 | uart0/2/3/7 | 开 | ttyS0/S2/S3/S7 |
| 4G mini-PCIe | `vcc-3v8-4g` 供电开着，`pcie@fe190000` 关 | 部分 | 厂商真件同样关；插卡带电但无数据通道 |
| LVDS / EDP / MIPI DSI / CSI | 全关 | 不做 | 规格书注明"与 HDMI 复用、默认不贴"；厂商真件 EDP 虽 okay 但无面板件 |
| 红外遥控 | `pwm@febe0030` | 关 | remotectl 为 Android BSP 驱动，本树无 |
