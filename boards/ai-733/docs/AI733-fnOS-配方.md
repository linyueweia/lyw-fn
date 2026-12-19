# AI733 官方飞牛 fnOS 配方

## 路线

AI733 走**官方飞牛基镜像 + 三件替换**，rootfs / 包源 / 在线更新通道全部保持官方。
U-Boot 现按仓库**标准 A**仓内自建：主线 `v2026.04` + rkbin（DDR/BL31）+ binman，
每板用 `generic-rk3588_defconfig` + `uboot/` 配置片段构建 `u-boot-rockchip.bin`（零预构建二进制）。
装配仍只替换三件：

| 件 | 位置 | 来源 |
|---|---|---|
| 飞牛专用 u-boot 载荷 | `[17408B, 16MiB)` | 标准 A 仓内自建：`common/build-uboot.sh ai-733` 产 `u-boot-rockchip.bin`（配置见 `uboot/README.md`，`tools/uboot-lint.py` + `image-gate.sh` 校验） |
| 板级 DTB | p1 `/dtb/rockchip/rk3588-ai-733.dtb` | `unifreq/linux-6.18.y` 官方飞牛内核树编译 |
| fnEnv.txt | p1 `/fnEnv.txt` | 官方键 + `soc=rk3588` + `kernelfile` + `fdtfile`，无 `initrdfile` |

禁止把 vendor 6.1 的 DTB 直接塞给飞牛 6.18：IOMMU / 时钟 / GPU 绑定串不同。
本仓 DTS 已按标准 B 改为源码形态（`#include "rk3588.dtsi"` + 只写差异，全量覆盖 GPU/NPU/VPU/RGA/JPEG/AV1/crypto 等加速器与全部外设）。

## U-Boot 与引导链

**当前实现（标准 A）**：`common/build-uboot.sh ai-733` 使用主线 U-Boot `v2026.04` + rkbin
（`rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin` / `rk3588_bl31_v1.56.elf`）+ binman，
叠加 `generic-rk3588_defconfig` 与 `uboot/` 下 fragment，产出 `u-boot-rockchip.bin` 注入 `[17408, 16MiB)`。
引导 env 与 boot.scr 契约仍由 `common/p1-contract.sh` 现场反查，`soc=rk3588` 必须显式写入 `fnEnv.txt`（见下文）。
`uboot/` 目录不再存放任何预构建二进制。

### 历史记录：旧预构建载荷时代的根因（2026-12-11 旧方案）

**为什么当时旧镜像上电串口一个字节都没有**：旧仓 `uboot/` 下的 idbloader.img + u-boot.itb 是 ROCK 5 ITX / Armbian 2026.04 件：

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

历史上曾取自 `iNextOSA_26.2.1_Ai-733_trixie_vendor_6.1.115_minimal.img` 整段切片作为载荷
（旧 `uboot/defconfig.fragment` 已是二进制切片；**标准 A 之后该目录改为纯文本 U-Boot 配置片段，不含二进制**）。
上述旧件指纹仅作历史取证记录。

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

**基准（业主指定）= armbian 提取件** `refs/rk3588-ai-733-armbian.dtb`（`linyueweia/ai` 仓库里那台能跑起来的 armbian 系统）；**交叉校验 = 已在本板成功启动的第三方 fnOS 固件提取树** `refs/rk3588-ai-733-fnos-hardware-truth.dtb`（`fnnas_rockchip_ai-733_k6.18.18_2026.09.23.zip`）。`dts/rk3588-ai-733.dts` 与 fnOS 能启动树节点级一致，差异为 eMMC 200MHz、删 `wireless-wlan`、`pwm-fan status`，以及 2026-12-21 按原厂/armbian 硬件事实补回的 **ES8388 模拟音频**（`i2c7@11` 启用 + `simple-audio-card` 绑定 `i2s0_8ch`，主线 `es8328` 驱动匹配 `everest,es8388`/`everest,es8328`，四路 supply 取 RK806 `bd_pldo_reg2/reg4`）——能启动树把该 codec 留成 disabled/无声卡；两份基准必须对同一份产物都判过（`hardware-truth-gate.py` 双真值），不是只信一家。`linyueweia/ai` 的 vendor（Debian 提取）件降为旁证 —— vendor 件 model 自报 `rk3588-evb7-lp4-v10`，多处是原厂半截状态，按它拼出来的树**能编不能启动**。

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
2. `gates/dts-gate.sh`（`--selftest` 负例自测）：身份、控制台、挂根、网口真值、WiFi、PCIe、SATA、MCU、存储、USB、GPU/NPU、**tsadc/风扇/RTC 32k** 全量检查；并反断言私有无驱动节点不得夹带（**MCU 节点禁止出现 Debian 的 `wdt_*`/`ir_pwr_code*`/`mcu,system-power-controller`**）。
3. `common/probe-accel-of-match.sh`：拿基镜像内飞牛内核模块的 of_match 串交叉验证 GPU/NPU；并对 DTB 已使能的板级功能做**模块存在性硬门禁**（`rockchip_thermal.ko` / `pwm_fan.ko` / `rtc-pcf8563.ko` 缺一即红）。
4. 标准 A 载荷判据：`tools/uboot-lint.py`（契约/版本/零预构建二进制）+ `common/build-uboot.sh` 产物魔数（`RKNS@0x8000`/`FIT@0x800000`）+ `common/image-gate.sh` 窗口逐字节。
   `gates/uboot-payload-gate.py` 为旧切片时代的历史门禁（留档取证，不再参与当前流程）。
5. `common/image-gate.sh`：GPT、RKNS、FIT、u-boot 载荷逐字节 + 身份硬门禁、p1 DTB 与编译产物一致、fnEnv（`soc=rk3588` + `rootdev=UUID=<p2 实盘>` + `rootfstype` + fdtfile + kernelfile）、boot.scr **uImage 双 CRC**、p2 rootfs、fstab UUID、**MCU 断电 hook（在位/可执行/厂商实证帧/reboot 排除/语法）**；并断言 p2 fs UUID / p1 p2 PARTUUID 全部脱离基镜像、p1 无旧 UUID 残留。

## 产物

`fnos_Mainland-PE_arm_12_AI733-RK3588.img(.xz)`，整盘 raw，写 eMMC / TF 均可。

## 面板 LED 与 NPU 钉核（2026-12-12）

### 绿灯常亮不闪 → 修了三次才懂"该谁负责"

**第一版（2026-12-12 上午）**：出厂 dump 的 LED 节点是 `default-on`，所以绿灯常亮。
把 `gpio-leds/led-green`（label `LIGHT_BOARD_BLUE`）改成 `linux,default-trigger = "timer"`，
`dts-gate.sh` 判 trigger ∈ {timer, heartbeat} 也绿了 —— **实机二验仍然常亮**。

**第二版（同日晚）**：根因不在 DTB。`timer` 的 `blink_delay_on/off` **没有 DT 绑定**，
内核注册 LED 时两者都是 0，而核心逻辑对 0/0 的处理是 **solid-on（常亮）**，不是"闪"。
于是自己写了用户态 `led-blink.sh` 开机写 delay —— 装好后服务 `enabled`+`active`、日志还打勾，
**灯却只是偶尔短闪**。

**第三版（同日夜，TF 实机三验）—— 查出两件先前不知道的事**：

1. **飞牛自己就有一套**：`led-set.service` → `/usr/trim/bin/system_setled.sh`，
   它**也读 `/boot/board.json` 的 `led[]`**，也支持 `timer`。我们一直在重复造轮子。
2. **字段名是 `delayon` / `delayoff`，没有下划线**：
   ```bash
   delayon=$(jq -r ".led[$i].delayon // empty" "$BOARD_JSON")   # 飞牛取的是这两个键
   ```
   我们按 `delay_on` / `delay_off` 写，`jq` 取到空串 → `[ -n "$delayon" ]` 不成立 →
   **一个 delay 都不写** → 0/0 常亮，而日志照样打 `configured successfully`。
3. **它还要求模块已在位**：`echo "$trigger" > .../trigger` 返回非 0 时，它只打一行
   `Skipping trigger 'timer' ... due to missing kernel module` 然后**跳过整条 LED**，
   而服务状态仍是成功。本仓 `CONFIG_LEDS_TRIGGER_TIMER=m`，开机没人加载它。

所以最终形态是「**把控制权还给飞牛，我们只补它缺的两样**」：

| 件 | 作用 |
|---|---|
| `board.json` 的 `led[]`：`delayon` / `delayoff`（本例 200/200）+ `default: 1` | 飞牛按它设置 |
| **`common/ledconf.py`**（构建期按 `led[].trigger` 自动生成） | 落 `/etc/modules-load.d/fnos-ledtrig.conf`（模块在 `sysinit.target` 前就位）与 `/etc/systemd/system/led-set.service.d/10-after-ledtrig-module.conf`（补 `After=systemd-modules-load.service` —— 上游 unit 与 modules-load 之间**没有 ordering**） |
| ~~`common/led-blink.{sh,service}`~~ | **已删除**：同一节点不要两个负责点 |

> 这两件**不是 ai-733 专属**：`ledconf.py` 读板级 `board.json` 的 `trigger` 决定要不要生成 ——
> `timer`/`oneshot`/`netdev` 这类模块触发器自动补上；`heartbeat`/`default-on`/`disk-activity`
> 这些内建的板（DC-A588、H88K）一件都不生成。将来任何新板写了模块类 trigger 都自动生效，
> 板级不写一行声明。

**不刷机也能验**：

```bash
cat /sys/class/leds/LIGHT_BOARD_BLUE/trigger          # 方括号里应是 timer
cat /sys/class/leds/LIGHT_BOARD_BLUE/delay_on         # 应是 200（飞牛按 board.json 写的）
sudo systemctl restart led-set.service                # 日志应出现 configured successfully 且无 Warning
mount | grep /boot                                    # 确认 led-set 读的是这份 board.json
```

判据（都是**会红的那一条**，不是"写得对"）：

- `common/board-json-check.py`：`trigger = timer` 时必须 `delayon/delayoff` 为正数；
  **并且出现 `delay_on`/`delay_off` 键就直接判红**（飞牛读不到它），
  自测 4 例：带 delayon 绿 / 不带红 / 写成 delay_on 红 / heartbeat 绿；
- `gates/dts-gate.sh`：产物 DTB 的 trigger ∈ {timer, heartbeat}，回退 `default-on` 判红
  （`refs/` 下的原厂真件不要求 —— 它本来就该是 default-on）；
- `common/image-gate.sh`：上面两个 conf 与 enable 符号链接按通用注入判据核 sha 与权限。

实机自证（TF 上真重启一次，`journalctl` 摘录）：

```
[    3.456301] systemd-modules-load: Inserted module 'ledtrig_timer'   ← 模块先就位
20:27:40     Starting led-set.service
20:27:42     LED 'WORK-LED' configured successfully                    ← 无 Warning
trigger=timer  delay_on=200  delay_off=200                             ← 开机即生效
采样 0111100001110000…                                                 ← 4亮4灭, 0.4s 一周期
```

> 教训：**"声明得对"和"机器上真发生"是两类事实**，而**"我实现了"和"本该由谁实现"是两类责任**。
> 前几次门禁全绿时，灯的物理状态没有任何一条判据在看 —— 判据只读了我们自己的声明；
> 而"再写一份自己的实现"让一个问题有了两个负责点，反而更难收敛。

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
