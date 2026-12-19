# LubanCat-4 V1（EBF410116V1R2，RK3588S）—— 官方飞牛 fnOS 适配

## 四事实

| 项 | 值 | 出处 |
|---|---|---|
| SoC | RK3588S（2024/06 起换 RK3588S2，**仅摄像头接口差异，软件全兼容**，compatible 仍 `rockchip,rk3588`） | 野火《CPU 变更通知 20240701》+《RK3588S 与 RK3588S2 差异说明》：S2 只把一组 MIPI D/C-PHY CSI_RX 换成 DPHY，PCB 与外设零改动，NAS 外设全部不受影响 |
| 硬件资料 | 规格书 V1.2.1 + EBF410116V1R2 硬件变更通知（20260428，电源/ESD/RTC-alarm 级，**不动外设拓扑**）+ 原理图 EBF410116V1R2_SCH_20251107（本地 `D:/Hermes/work/lubancat4/hardware/`） | 野火官网 OSS 直链下载 |
| 板级真值 | 野火官方 Debian12 镜像 p1 `/dtb/rk3588s-lubancat-4-v1.dtb`（vendor 6.1.99，能启动真板） | `refs/`（SHA256SUMS 钉死） |
| 目标内核 | unifreq/linux-6.18.y —— **树自带 `rk3588s-lubancat-4.dts`**（2026-05-13 合入，先于主线） | SoC 级全部由树打底 |

## 板级硬件画像（规格书 + factory 真值）

- **千兆 ×1**：GMAC1 + 板载 PHY JL2101B-N040C（RGMII）
- **存储**：eMMC（hs400es）+ TF 卡；**mini PCIe 复用 msata（SATA 3.0）**
- **USB**：1×USB3.0 HOST + 3×USB2.0 HOST（CH334F HUB 转四路）+ Type-C（USB2/3 OTG，复用 DP）
- **无板载 WiFi**：mini PCIe 可选模块；**与 msata 互斥**（pcie2x1l2 与 sata0 共用 combphy0_ps，二选一）
- **风扇**：2Pin 5V PWM0 控制；**LED**：PWR 红（电源）+ SYS 绿（GPIO4_B5 低有效 heartbeat）
- 串口 UART2（1500000n8）；PMIC RK806（system-power-controller）；RTC HYM8563
- **红外接收**：原厂 pwm7m0（GPIO0_PC0）remotectl-pwm；6.18 树无该驱动，按主线 `gpio-ir-receiver` 接同一引脚（2026-12-21 补）

## 本板关键决策（每条有出处）

1. **DTS 形态**：include 树自带 `rk3588s-lubancat-4.dts`（V1 与 EBF410068 外设
   拓扑一致 —— 野火 vendor 树里 V1 就是 base 的薄壳）+ `rk3588-vngpu.dtsi`
   + `rk3588-vgnpu-supply.dtsi`（飞牛厂商媒体/GPU/NPU 全家桶）。板级只写
   model/compatible、chosen、msata 决策三处差异。
2. **gmac1 delay 不覆盖**（用户口径：飞牛树有定义就用树里的）。四方考证
   （vendor 0x1b / 主线提交版 0x1b / 主线合入版 rgmii 无 delay / 飞牛树
   tx 0x00+rx 0x1b）见 `refs/README.md`，门禁钉死树版三值防漂移。
3. **mini PCIe = msata 模式**（用户要插 msata SSD）：`sata0` okay +
   `pcie2x1l2` disabled，成对断言。官方出厂是 PCIe 模式，这是本板与
   factory 真值唯一**有意**的行为差异，代价是不能再插 WiFi 网卡。
4. **u-boot 载荷（现行标准 A）**：统一由 `common/build-uboot.sh lubancat-4-v1`
   仓内自建（主线 U-Boot v2026.04 + rkbin DDR/BL31 + binman，`generic-rk3588_defconfig`
   + `uboot/` 片段），产出 `u-boot-rockchip.bin` 写入 `[17408, 16MiB)`，三魔数自证；
   `uboot/` 只留配置与说明（零二进制）。历史记录：2026-12-17 实机曾用 armbian 官方
   LubanCat-4 主线 U-Boot 切片修复野火 BSP 件的 SError（原野火件执行飞牛 base 的
   armbian boot.scr 必崩），现由标准 A 自建件替代，实机验收需按 F8 复验。
5. **风扇曲线 16C 起转 / 42C 全速**（用户口径）：temp_div=350 把真实
   16..42C 映射到飞牛 fancontrol 的 45..120C 感知区间（dc-a588 同款配方）。
   最低档 `start_speed` 由 100 下调为 **20**（2026-12-17 实机）：16.6C 时
   `start_speed=100` → `pwm1=104/255`（debugfs 实测占空比 2039/5000ns≈41%），
   50 → `pwm1=55/255` 仍偏快，10 → `pwm1=16/255`；定为 **20** 后同温度
   `pwm1≈26/255`（约 10%），随后按 16..42C 曲线线性升到 255。
   无自写脚本，仍是飞牛 `pwm-fancontrol` + `board.json` 原生接管。
   - **2026-12-18 实机补充（PWM 频率根因）**：16.6C、`pwm1=26`（10% 占空比）
     时用户听感仍是"像满速一样吵"。查出树自带版 pwm-fan 的 `pwms` 周期是
     **5000ns(200kHz)**——该板是 **2Pin 5V 风扇由 PWM0 直接斩波供电**，
     200kHz 太高、电机/内部电容把斩波滤成近似满压直流，10% 占空比也接近满速。
     板级 DTS 覆盖 `&fan { pwms = <&pwm0 0 50000 0>; }` 改回 **20kHz**，
     与仓库 ai-733/dc-a588/h88k 三块验证板一致；占空比映射与 board.json 曲线不变。
6. LED 由飞牛接管：board.json 声明 `sys_status_led`（跟 6.18 树 DTB 实名，
   注意 vendor 叫 sys_led，两个名不一样），`led-set.service` 首启接管。
7. **NPU 供电域 + 供电轨 selector（2026-12-17 实机取证，核心修复）**：
   - `&pd_npu`/`&pd_gpu` 补 `domain-supply`（官方 DC-A588 / H88K 同款口径）；
   - `vdd_npu_s0` 的 `rk8602@42` 把树自带错键 `rockchip,suspend-voltage-selector`
     改为 fan53555 驱动认的 `fcs,suspend-voltage-selector = <1>`（同板 CPU 轨与
     官方 Rock5B 都是 fcs 写法）。实机 I2C 直读证明错键导致使能写到 VSEL1
     （reg0x01=0x97）而板子选 VSEL0（reg0x00=0x17 未使能）→ vdd_npu_s0 没上电
     → `nputop val=0` / `RKNPU -110` / probe 失败。两处都修后 NPU 域正常、
     rknpu 注册 DRM、RKNN 模型初始化+推理实测通过。
8. **显示/音频 + 启动日志残留错误清零（同轮实机验证）**：
   - `fnos-display.dtsi`：开 VOP + VOP IOMMU + HDMI0 + hdptxphy0 + hdmi-connector
     endpoint，并随 `&hdmi0_sound` 一起开 `&i2s5_8ch`（官方 lz-d3588 同款成对开法）
     → `/dev/dri/card0` + `renderD128` 出现，无 `No available vop` /
     `asoc-simple-card parse error`；
   - `&system_sram2` 删除 `rk3588-vngpu.dtsi` 与 base 重叠的 `rkvdec-sram@0/@78000`
     副本，`&rkvdec0/1` 的 `rockchip,sram` 指回 base `codec-sram@0/@78000`
     → mmio-sram `-22` 消失（官方 LubanCat-5 同款处理）；
   - `&rkvenc0/1` 挂回 `operating-points-v2 = <&venc_opp_table>`（vngpu.dtsi
     把该属性注释掉了，官方 `rk3588s-vpu.dtsi` 是启用的）→ mpp_rkvenc2
     opp/devfreq 报错消失。
9. **重启变关机修复：禁用未使用的 PCIe SMMU `&mmu600_pcie`（2026-12-17 实机）**：
   - 现象：`systemctl reboot` / `reboot` 后整机停在关机阶段、不再启动，只能
     手动按电源上电（`last -x` 只见 shutdown，无后续 boot）。
   - 根因：rk3588-base.dtsi 的 `mmu600_pcie: iommu@fc900000` 无 `status`
     （默认启用）且无 `power-domains`/`clocks`。本板 `pcie2x1l1`/`pcie2x1l2`
     全 disabled（msata 走 sata0）→ `PD_PCIE` 无消费者被 genpd 下电
     （`pm_genpd_summary` 里 `pcie off`）；但飞牛 6.18 `arm-smmu-v3` 仍绑定
     `fc900000.iommu`（dmesg 有 ias/cmdq/evtq）。关机时
     `arm_smmu_device_shutdown() → arm_smmu_disable_action()` 写 CR0/CR0ACK，
     访问已掉电寄存器卡死总线，永远到不了 `reboot: Restarting system`。
   - 实机证据：netconsole 抓内核日志，`systemd-shutdown: Rebooting.` 后设备
     关机链走到 `sd 0:0:0:0: [sda] Stopping disk` 即无后续输出；板子失联，
     需手动上电。此即本仓前一版 DTB 引入的回归（树自带 SMMU 处于启用态）。
   - 修法：`&mmu600_pcie { status = "disabled"; };`（另显式写
     `&pcie2x1l1 { status = "disabled"; };` 与 `&pcie2x1l2` 成对，门禁钉死）。
     本板不用 PCIe，NPU/VOP/RGA 走 `rockchip-iommu`，不受影响。
   - 实机验证：换用新 DTB 启动后 dmesg 无 `fc900000` 行；再次 reboot 时
     netconsole 出现 `reboot: Restarting system`，SSH 26.8s 自动恢复
     （此前该流程卡死到手动上电）；`pm_genpd` 仍 `pcie off` 但不再影响关机。
   - 门禁：`pcie@fe180000`/`pcie@fe190000` disabled、`iommu@fc900000`/
     `iommu@fcb00000` disabled 四条成对断言，防 SMMU 复活回归。

## 目录

```
board.toml            板级契约（唯一真源）
dts/rk3588s-lubancat-4-v1.dts       板级设备树（树打底 + 板级差异 + 实机修复）
dts/fnos-display.dtsi 显示/加速层（VOP + VOP IOMMU + HDMI0 + hdmi-connector + i2s5_8ch）
assets/board.json     飞牛用户态板级配置（LED/风扇/NPU）
gates/dts-gate.sh     DTB 硬门禁（唯一入口）
uboot/               标准 A 自建 U-Boot 配置（defconfig.fragment + uboot.fragment + README/SHA256SUMS，零二进制）
refs/                 官方真值件（dtb×2 + factory dts + boot.scr）
refs/SHA256SUMS / README.md         四方考证与事实提取结论
```

8. **ES8388 模拟音频补齐（2026-12-20，全量基线对齐）**：对照野火出厂 DTB 与出厂
   Debian 镜像发现树内 `rk3588s-lubancat-4.dts` 只开了 HDMI 音频、**漏掉板载 ES8388**。
   已按 simple-audio-card 补回：`i2c7@11` ES8388（`AVDD/DVDD/HPVDD/PVDD` 供电）、
   `i2s0_8ch`（MCLK/LRCK/SCLK/SDI0/SDO0）、`analog-sound`（`hp_det` GPIO1_PB0、路由与控件）、
   以及耳机线控三键 `headset-keys`（saradc ch4）。**待实机 `aplay`/`amixer` 验证**。

## 与骨架的差异

- 无 `assets/*-set-mac.sh`（单网口，RK efuse 派生 MAC 由 u-boot 提供；
  若实机 MAC 漂移再补 set-mac —— 上板验收项）
- 无树外模块（K1 式 OTA 自愈包不适用：JL2101 在 6.18 树内建）
- 载荷由标准 A 仓内自建 U-Boot 提供（不再有历史"构造切片件"）

## 实机验证状态（2026-12-17 更新）

- **已上板验证成功**：TF 卡刷本板固件后从 TF 卡启动，串口 ttyS2 全程出 log，
  U-Boot（当时为 armbian 主线件）→ 内核 → fnOS systemd 全服务起来，到 `trim login:`，
  无 SError。引导链 SError 崩溃已修复（历史取证记录；标准 A 自建 U-Boot 上线后需按 F8 复验）。
- **加速器/显示修复已实机逐项验证**（TF 卡 fnOS，串口 + dmesg + debugfs）：
  - NPU：`nputop` 不再报 `failed to set domain ... val=0`，RKNPU 不再 `-110`，
    `rknpu` 正常 probe 并注册 `/dev/dri`；用板载 `librknnrt.so` + 现成
    `.rk3588.rknn` 模型跑通初始化与推理（`/sys/kernel/debug/rknpu/power`
    状态随推理变化）。
  - 显示：`/dev/dri/card0`、`renderD128` 出现，`No available vop found` 消失。
  - 启动日志：`sram ff001000 ... error -22`、`hdmi0-sound` asoc parse error、
    `mpp_rkvenc2` opp/devfreq 三条报错全部消失，`systemctl --failed` 相关服务清零。
  - DTB 实机件 sha1 `c5f1bb1e…` 与仓库源码现编逐字节一致；门禁新增 7 条
    防回归断言（selector 正反各一条 / i2s5 / sram 去重 / rkvdec sram /
    rkvenc OPP phandle 指向）。
- **重启变关机 + 风扇最低档已实机修复验证（192.168.10.55，eMMC fnOS 6.18.18）**：
  - reboot：禁用 `&mmu600_pcie` 后两次实机重启，第二次 netconsole 抓到
    `reboot: Restarting system`、SSH 26.8s 自动恢复；`dmesg | grep fc900000`
    为 0 行；此前同流程卡在 `sd Stopping disk` 后再无输出、必须手动上电。
  - 仓库现编 DTB（sha256 `15b311bf…`，与实机基线 DTB 反编译结构 diff 仅新增
    `iommu@fc900000/status = "disabled"`）已部署到 `/boot/dtb` 并再验一次
    重启：SSH 30.3s 自动回来，dmesg 无 `fc900000` / `arm-smmu-v3`，`pcie`
    genpd 仍 off 但关机不再受影响；关机、断电数秒再上电自启均正常。
  - 风扇：`board.json` `start_speed` 100→50→20，实机 16.6C 时 `pwm1` 依次为
    104 → 55 → 26（约 41% → 21% → 10%），仍是飞牛 `pwm-fancontrol` 原生接管，
    `fancontrol` 命令行参数只剩 `-s 20` 差异。**注意**：2026-12-18 实机反馈
    16.6C 时 `pwm1=26` 但听感仍像满速 —— 那是 PWM 周期 5000ns(200kHz) 所致，
    已改 50000ns(20kHz)（见决策 5 补充）；此前"10% 即微转"是按 pwm1 数值推断，
    未听感核实。
- 其余上板验收项（千兆协商 / msata SSD 识别 / LED 呼吸接管 /
  MAC 稳定性）仍建议逐一确认；这些是本板其它功能项，与本次修复正交。
