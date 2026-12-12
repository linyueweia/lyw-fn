# AI733 官方飞牛 fnOS 配方

## 路线

AI733 走**官方飞牛基镜像 + 三件替换**，rootfs / 包源 / 在线更新通道全部保持官方。
U-Boot 不重编（DDR blob 闭源），而是把实机验证过的整段 loader 锁定为仓库权威件，再补飞牛引导变量：

| 件 | 位置 | 来源 |
|---|---|---|
| 飞牛专用 u-boot 载荷 | `[17408B, 16MiB)` | `uboot/ai733-fnos-loader.bin.gz` 解压得到（AI733 实机验证件）；`tools/make-uboot-payload.sh` + `gates/uboot-payload-gate.py` 校验 |
| 板级 DTB | p1 `/dtb/rockchip/rk3588-ai-733.dtb` | `unifreq/linux-6.18.y` 官方飞牛内核树编译 |
| fnEnv.txt | p1 `/fnEnv.txt` | 官方键 + `soc=rk3588` + `kernelfile` + `fdtfile`，无 `initrdfile` |

禁止把 vendor 6.1 的 DTB 直接塞给飞牛 6.18：IOMMU / 时钟 / GPU 绑定串不同。
本仓 DTS 按主线骨架 include `rk3588-vngpu.dtsi` + `rk3588-vgnpu-supply.dtsi`。

## U-Boot 专用化与引导链（上电 0 字节的根因）

**为什么旧镜像上电串口一个字节都没有**：旧仓 `uboot/` 下的 idbloader.img + u-boot.itb 是 ROCK 5 ITX / Armbian 2026.04 件：

```
DDR b8ce94f14b ... fwver: v1.20      → ddr-v1.20-b8ce94f14b
U-Boot SPL 2026.04_armbian
FIT compatible: radxa,rock-5-itx
fdtfile=rockchip/rk3588-rock-5-itx.dtb
bootcmd=bootflow scan -lb
```

LPDDR4X 训练参数板级专属、DDR blob 闭源，用在 AI733 上会在 **SPL 打印前**失败，连 U-Boot 横幅都出不来，因此与内核 / DTB / UUID 无关。AI733 实机验证过的件是：

```
ddr-v1.18-9fa84341ce
DDR 9fa84341ce typ 24/09/06-09:51:11,fwver: v1.18
U-Boot SPL 2017.09_armbian-2017.09-S6c80-Pac12-Hedea-V2618
```

取自 `iNextOSA_26.2.1_Ai-733_trixie_vendor_6.1.115_minimal.img`，整段切 `[17408, 16MiB)` 得到 `uboot/ai733-fnos-loader.bin.gz`（gzip 768931 B，解压 16759808 B，sha `f5ef1b748d0b34af…`）。旧错误件整段切片 sha `8a5bb3cd0f14fbdf…` 已登记为反例黑名单。

**第二处坑：引导环境**。该 vendor U-Boot 默认环境是：

```
bootcmd=run distro_bootcmd; boot_fit; bootrkp;
boot_prefixes=/ /boot/          boot_scripts=boot.scr.uimg boot.scr
boot_targets=usb0 mmc1 nvme0 nvme1 mmc0 ...
soc=rockchip                    fdtfile=rockchip/rk3588-evb.dtb
kernel_addr_r=0x00400000        fdt_addr_r=0x08300000   ramdisk_addr_r=0x0a200000
```

`distro_bootcmd` 最终扫到 eMMC `mmc0`，以 `prefix=/` 找到 p1 根 `/boot.scr`。飞牛 `boot.scr` 里有：

```
if test $soc = 'rk3588'; then serial_addr=',0xfeb50000'; serial_port='ttyS2'; fi
...
setenv consoleargs "console=${serial_port},1500000 ${consoleargs}"
```

默认 `soc=rockchip` 不命中 → `serial_port` 为空 → `console=,1500000` → 内核串口哑掉。所以 `fnEnv.txt` **必须**显式 `soc=rk3588`。顺序是安全的：`boot.scr` 先用旧 soc 判 `load_addr`（非 rk3576 → `0x9000000`，rk3588 正确），再 `env import -t` 导入 fnEnv，最后判 `serial_port` 命中 `ttyS2`。

`radxa,rock-5-itx` 在新载荷 FIT 之后 `0x8cd2cb` 仍有 1 处，与 `radxa,e25` / `radxa,rockpie` 并列，属于 vendor U-Boot 默认环境的板名检测表（上下文 `Force to boot from eMMC!` / `Turn on Blue LED on Radxa E25!`），不是 DDR blob、不是 FIT 内 DTB、不是 SPL 执行码。门禁要求它有且仅有 1 处且位于 FIT 之后；DDR/SPL 段（< `0x7fbc00`）内出现即判红。

## 硬件真值边界（2026-12-11 升级）

**基准（业主指定）= armbian 提取件** `refs/rk3588-ai-733-armbian.dtb`（`linyueweia/ai` 仓库里那台能跑起来的 armbian 系统）；**交叉校验 = 已在本板成功启动的第三方 fnOS 固件提取树** `refs/rk3588-ai-733-fnos-hardware-truth.dtb`（`fnnas_rockchip_ai-733_k6.18.18_2026.09.23.zip`）。`dts/rk3588-ai-733.dts` 与 fnOS 能启动树节点级一致，差异只有 3 处且都写明理由（eMMC 200MHz、删 `wireless-wlan`、`pwm-fan status`）；两份基准必须对同一份产物都判过（`hardware-truth-gate.py` 双真值），不是只信一家。`linyueweia/ai` 的 vendor（Debian 提取）件降为旁证 —— vendor 件 model 自报 `rk3588-evb7-lp4-v10`，多处是原厂半截状态，按它拼出来的树**能编不能启动**。

### 2026-12-11 实机起不动的六条根因（按出现顺序）

1. **上电串口 0 字节**：旧 U-Boot 载荷是 ROCK 5 ITX / DDR v1.20 件。LPDDR4X 训练参数板级专属、DDR blob 闭源，在 SPL 打印前就失败。→ 换 AI733 实机件（DDR v1.18 / SPL 2017.09），`uboot-payload-gate.py` 拉黑 v1.20 与 2026.04。
2. **找不到系统分区**：官方 `boot.scr` 用的是 `root=PARTUUID=${rootuuid}`（现场从 **p2 分区 GUID** 取），不是 `rootdev`。基镜像的 p2 PARTUUID 是出厂固定值，板载 eMMC 若跑同源系统就是同一个 GUID → 内核挂到 eMMC 那一份（甚至被擦过的那份），表现就是等根分区 / initramfs。→ 装配期换盘身份：p2 fs UUID（`tune2fs -U` / `btrfstune -f -u`）+ p1/p2 PARTUUID（`gpt-fix --renew-partuuid=1,2`），fstab 的 `/` 锚到新 UUID；`boot.scr` 是 uImage，改它必须重算双 CRC。
3. **env 缺 `fdtfile`**：官方基镜像的 `fnEnv.txt` 只有 `kernelfile=`（97 B），`fdtfile` 为空 → `load ... dtb/` 加载失败，`booti` 拿到未加载的 fdt 地址 → 黑屏/直接复位。→ 装配必须写 `fdtfile=rockchip/rk3588-ai-733.dtb`，并保证该文件真的落在 `dtb/` 下。
4. **env 读错文件（文档级误判）**：仓库早期按 arbmian 变体的 `boot.cmd`（读 `armbianEnv.txt`、加载 `Image`）写文档，差点把装配带成「写 fnEnv 无效」。实测官方 `boot.scr` 读的是 `fnEnv.txt`、内核名来自 `${kernelfile}`。→ 装配改为**从镜像里的 boot.scr 现场解析契约**（`common/bootscr-parse.py` + `common/p1-contract.sh`），不再信任何文档。
5. **TF 卡不初始化**：`vcc-3v3-sd-s0` 漏了使能脚（GPIO0_PC2）与电压范围；前者卡不上电，后者 `fixed_uV=0` → `mmc_regulator_set_ocr()` 返回 `-EINVAL`，`dw_mmc` 直接 return。→ 用真值树（`gpio=<gpio0 18 0>`、3.3V 固定、`enable-active-high`），门禁三连钉死。
6. **换盘身份「看起来做了、其实没做」**（2026-12-11 最终找到的启动层硬伤）：`gpt-fix --renew-partuuid` 把新 GUID 写到了分区项的**类型位（+0）**，PARTUUID 所在的 **+16** 一位没动。于是镜像出厂仍带原厂 PARTUUID，第 2 条那个「与 eMMC 撞 GUID」完全没被解决，还会把分区类型改成随机 GUID。→ 写入偏移改到 `+16`，并加三重判据：`gpt-fix --selftest`（类型位不变 / `+16` 真变 / 从镜像读回 = 写入）、装配期（读回值必须 ≠ 旧值，且以镜像内 GPT 为准，不信 `gpt-fix` 的自述）、`verify-image.sh`（p1/p2 类型 GUID 与基镜像逐字节一致、p2 GUID 非占位）。

原厂 Debian 提取件的边界（仅作旁证）：

- 根节点原厂 model 为 `Rockchip RK3588 EVB7 LP4 V10 Board`；本仓仅把 identity 改为 `AI733 RK3588 Board` + `ai733,rk3588`。
- `/chosen` 原厂带 `root=PARTUUID=614e0000-0000` 占位 bootargs，本仓删除；root 由官方 `boot.scr` + `fnEnv` 现场生成。
- GMAC0/GMAC1 节点、gmac1 `mdio/phy@1`、`ethernet0/1` 与 `rgmii_phy` aliases 都存在；但 AI733 自身 DTB 中两路 GMAC 均 `disabled`，无 `phy-mode` / `tx_delay`。本仓照原厂保持 disabled，不编造网口运行时配置，也不把 DC-A588 的 `rgmii-rxid` / `tx_delay=0x43` 当作 AI733 真值。
- WiFi 为 AP6398S，SDIO 宿主 `mmc@fe2d0000`；上电脚 GPIO4_PC2（active-low），`post-power-on-delay-ms=200`。
- PCIe `fe170000` / `fe180000` okay，`fe190000` disabled；SATA `fe210000` okay。
- MCU `innohi,mcu_s105` 在 i2c4@0x40。**fnOS 能启动树只有 compatible/reg/status**；`wdt_timeout=0x3c`、`wdt_auto=0x01`、`ir_pwr_code*`、`mcu,system-power-controller`、`gpio-innohi` 都是 **Debian(厂商) 内核契约**，官方飞牛内核没有 innohi 驱动消费，本仓一律不写（门禁反断言）。关机机制见下节。
- 风扇：硬件侧是原厂 `pwm-fan` —— PWM1 m1（GPIO1_D3），period 50000ns，6 级 `0/50/100/150/200/255`。**调速不放内核**：飞牛官方链路是 `pwm-fancontrol.service` 读 p1 `board.json` 的 `fan` 段写 `pwm1`。内核若同时挂 `cooling-device`，两个写者会抢同一个 pwm1（转速忽快忽慢），所以 DTS 只保留 `pwm-fan` 提供 hwmon，不注册 thermal cooling。
  曲线：**16℃ 起转 / 42℃ 全速**（`start_temp=45`、`temp_div=350`、`start_speed=100`、`max_speed=255`）。原理是原厂 fancontrol 的满速点固定在"感知温度 120℃"，感知温度 = 原始毫℃ ÷ temp_div，350 把 16..42℃ 映射到 45..120℃。
  两个坑：① `board.json` 必须放 p1 根（基镜像原位），没有 fan 段 daemon 不转；② `pwm-fancontrol.service` 必须 enable 到 `sysinit.target.wants`，基镜像默认不开 —— 只配曲线不 enable 等于没配。
  口径差异要留档：原厂 DTB 自带 `rockchip,temp-trips = 50/55/60/65/70℃`（vendor 私有 pwm-fan 实现），本仓按产品要求改用 16-42℃ 用户态曲线，不是把原厂值判为错。
- 温度：`tsadc` 在 vendor dtsi 里默认 okay，**主线默认 disabled**。不显式打开，`thermal-zones` 的 7 个 sensor 全部注册失败 —— 没有温度监控、没有降频、没有过温断电，板子会被热死。这是本仓第一版漏掉、后补的硬缺陷。
- RTC：原厂 i2c6(`fec80000`)@0x51 `nxp,pcf8563`，`clock-frequency=32768`，其 CLKOUT 同时接给 `sdio-pwrseq` 与 `wireless-bluetooth` 的 `ext_clock`。主线 `rtc-pcf8563` 自带 clock provider，必须让 i2c6 与 rtc 先 probe，否则 SDIO pwrseq 永远 `-EPROBE_DEFER`，AP6398S 拿不到 32.768kHz。

## MCU 关机（点关机 → 自动重启）

**现象**：飞牛里点关机，SoC 断电后整机又自动上电。

**机制**：AI733 的 12V 轨由 MCU 掌权。内核关机只写 RK806 `SYS_CFG3.DEV_OFF`，SoC 掉电；MCU 没收到「正常关机」帧，把掉电当异常 → 重新拉电。

**两套机制不可混用**（原始件 `linyueweia/ai` `mcu/`）：

| 来源 | 实现 | 依赖 | 飞牛可用 |
|---|---|---|---|
| Debian `mcu/vendor/` | `mcuDaemon.sh` 每 6s 喂狗 `echo 0/1 > /sys/devices/platform/misc_power_en/mcu` | `misc_power_en` 平台驱动 | ❌ 官方飞牛内核无此驱动 |
| Armbian `mcu/armbian/` | shutdown hook 发 i2c 帧 `w7@0x40 01 00 00 00 ff 00 00` | 仅 `/dev/i2c-4`（`CONFIG_I2C_CHARDEV`） | ✅ |

**本仓实现** `assets/ai733-mcu-poweroff`：

- `#!/usr/bin/python3`，标准库 `fcntl` `I2C_SLAVE(0x0703)` 直写 `/dev/i2c-4@0x40`，不依赖 i2c-tools（飞牛 rootfs 确认没有 `i2ctransfer`）；
- 仅 `poweroff|halt` 发帧，`reboot` 直接 return（否则重启被断轨）；
- 先 `os.sync()`，再对 `rotational=1` 的 `sd*` 发 `hdparm -y`（避免断轨时硬盘咔哒）；
- 装配脚本装到 `<rootfs>/usr/lib/systemd/system-shutdown/ai733-mcu-poweroff`（0755）；systemd 关机末段会以 `poweroff|reboot|halt|kexec` 为参数执行本目录全部可执行文件。

**实机排障顺序**：

```bash
ls -l /dev/i2c-4
python3 -c "import fcntl,os;fd=os.open('/dev/i2c-4',os.O_RDWR);fcntl.ioctl(fd,0x0703,0x40);print('MCU reachable')"
/usr/lib/systemd/system-shutdown/ai733-mcu-poweroff poweroff   # 手动发帧 → 应立刻断电
```

手动发帧能断电、`poweroff` 不能 → hook 没装到位；手动发帧也不能断电 → 查 i2c4 引脚复用（`i2c4m3`，GPIO1_A2/A3）与 MCU 是否在 0x40。

## 门禁

1. DTB 由官方飞牛内核树编译，model / compatible / GMAC disabled 硬断言。
2. `gates/dts-gate.sh`（原 `verify-ai733-dts.sh`）：身份、控制台、挂根、网口真值、WiFi、PCIe、SATA、MCU、存储、USB、GPU/NPU、**tsadc/风扇/RTC 32k** 全量检查；并反断言私有无驱动节点不得夹带（**MCU 节点禁止出现 Debian 的 `wdt_*`/`ir_pwr_code*`/`mcu,system-power-controller`**）。
3. `common/probe-accel-of-match.sh`：拿基镜像内飞牛内核模块的 of_match 串交叉验证 GPU/NPU；并对 DTB 已使能的板级功能做**模块存在性硬门禁**（`rockchip_thermal.ko` / `pwm_fan.ko` / `rtc-pcf8563.ko` 缺一即红）。
4. `gates/uboot-payload-gate.py`（**单点源**，被载荷生成与镜像自证共用）：长度 / RKNS / FIT / 权威 sha / 反例黑名单 / DDR v1.18 + SPL 2017.09 在 DDR 段 / 无 DDR v1.20 与 2026.04 特征 / `radxa,rock-5-itx` 仅 FIT 后 1 处 / 默认环境具备飞牛 boot.scr 契约；`--self-test` 带 9 组负例。
5. `common/image-gate.sh`：GPT、RKNS、FIT、u-boot 载荷逐字节 + 身份硬门禁、p1 DTB 与编译产物一致、fnEnv（`soc=rk3588` + `rootdev=UUID=<p2 实盘>` + `rootfstype` + fdtfile + kernelfile）、boot.scr **uImage 双 CRC**、p2 rootfs、fstab UUID、**MCU 断电 hook（在位/可执行/厂商实证帧/reboot 排除/语法）**；并断言 p2 fs UUID / p1 p2 PARTUUID 全部脱离基镜像、p1 无旧 UUID 残留。

## 产物

`fnos_Mainland-PE_arm_12_AI733-RK3588.img(.xz)`，整盘 raw，写 eMMC / TF 均可。

## 面板 LED 与 NPU 钉核（2026-12-12）

### 绿灯常亮不闪 → 两次才修好：DTB 写 `timer` 只是**一半**

第一版（2026-12-12 上午）：出厂 dump 的 LED 节点是 `default-on`，所以绿灯常亮。
把 `gpio-leds/led-green`（label `LIGHT_BOARD_BLUE`）改成 `linux,default-trigger = "timer"`，
`dts-gate.sh` 判 trigger ∈ {timer, heartbeat} 也绿了 —— **但实机二验仍然是常亮不闪**。

第二版（同日晚）：根因不是 DTB 写错，而是 **`timer` 触发器的 delay 没有 DT 绑定**。
内核注册 LED 时 `blink_delay_on / blink_delay_off` 都是 0，而核心逻辑对 0/0 的处理是
**solid-on（常亮）**，不是"闪"：

| DTB 里写的 | 触发器 | delay | 实机表现 |
|---|---|---|---|
| `default-on`（原厂） | 无 | — | 常亮 |
| `timer` | timer | 0/0 | **常亮（和没改一样）** |
| `timer` + 开机写 `delay_on/off` | timer | 500/500 | 闪 |

所以"闪"这件事**必须有用户态**：`common/led-blink.sh` + `common/led-blink.service`
开机读 `/boot/board.json` 的 `led[]`（sysfs / trigger / delay_on / delay_off），写进
`/sys/class/leds/<sysfs>/`，写完**回读 trigger 与 delay**，不符就退 1（`systemctl --failed` 里可见）。
写不进的兜底链：timer → heartbeat → 失败报错；heartbeat 无参，空载时跳得慢但**会跳**。

**不刷机也能验**（这三行就是"闪"的全部要素）：

```bash
ls /sys/class/leds/                                   # 有 LIGHT_BOARD_BLUE 说明 LED 已注册
cat /sys/class/leds/LIGHT_BOARD_BLUE/trigger           # 方括号里是当前生效的 trigger
echo timer > /sys/class/leds/LIGHT_BOARD_BLUE/trigger
echo 500   > /sys/class/leds/LIGHT_BOARD_BLUE/delay_on
echo 500   > /sys/class/leds/LIGHT_BOARD_BLUE/delay_off   # ← 灯从这里开始闪
```

判据（这次补的是**会红的那一条**，不是又一条"写得对"）：

- `common/board-json-check.py`：`trigger = timer` 的板，`delay_on/delay_off` 必须是正数，
  否则判红并写明"0/0 = 常亮"（自带 `--selftest`：timer 带 delay 绿 / 不带红 / heartbeat 绿）；
- `gates/dts-gate.sh`：产物 DTB 的 trigger ∈ {timer, heartbeat}，回退成 `default-on` 判红
  （`refs/` 下的原厂真件不要求 —— 它本来就该是 default-on）；
- `common/image-gate.sh`：`led-blink.sh` / `.service` / enable 符号链接按通用注入判据核 sha 与权限。

> 教训写在 `docs/pitfalls/`：**"声明得对"和"机器上真发生"是两类事实**。
> 前两次门禁全绿时，灯的物理状态没有任何一条判据在看 —— 判据只读了我们自己的声明。

### NPU `core_mask` 钉死到 `NPU_CORE_ALL`

rknnlite 上游默认 `NPU_CORE_AUTO`（源码注释原文 "run on NPU core randomly"），
驱动随机挑核。本板 DTB 是三核聚合形态（`npu@fdab0000` reg 三段 pc/cna/core + 三个中断，
分核 `fdac`/`fdad` disabled），所以钉 `ALL` 才能三核并行。

实现是共享的 `common/fix-rknn-core.sh`（首启 oneshot 改 `/vol1/@appcenter` 里的库默认值，
DTB 一个字节不动），板级差异只在 `board.json` 的 `npu[0].core_mask`。
判据：`common/rknn-core-gate.py` 核对「DTB 暴露几核」与「契约声明钉几核」是否一致 ——
钉错不会报错，只会 job timeout 死循环（H88K 2026-10-28 实测过）。

> **待实机复核**：本板此前没有这项钉核，是随统一框架补上的。验收判据：
> `journalctl -t fnos-fix-rknn-core` 有 patched 记录，`trim.img2vec` 不再 timeout，
> 推理耗时接近三核值（H88K 对照 9.41 vs 7.32 inf/s）。
