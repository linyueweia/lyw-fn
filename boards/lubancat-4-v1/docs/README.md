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
4. **u-boot 载荷**：2026-12-17 实机纠正为 armbian 官方 LubanCat-4 主线
   U-Boot（原野火 BSP 件执行飞牛 base 的 armbian boot.scr 必崩 SError，
   串口实证见 `uboot/README.md`）。RKNS idblock + FIT，三魔数自证 +
   实机启动到 fnOS login（无 SError），GPT/p1/p2 数据不动；野火件构造
   留档在 `uboot/README.md` 下节。
5. **风扇曲线 45C 起转 / 85C 满速**（2026-12-17 实机取证，核心修复）：
   飞牛 `pwm-fancontrol`（与同源 fancontrol 字段同名同义）算法为：
   `摄氏度 = 传感器读数 ÷ temp_div`；`start_temp=45` 以下停转，45C 起以
   `start_speed` 转，到 `full_speed_temp`（默认 85C）线性升到 `max_speed=255`，
   >=85C 满速。
   **关键：`temp_div` 是「传感器读数→摄氏度」的换算除数，不是曲线缩放系数。**
   `thermal_zone0` 上报毫摄氏度（16C=16000），故 `temp_div` 应为 **1000**
   （同源程序默认值，`hinlink-h88k` 同款）。
   原配方 `temp_div=350` 把真实温度虚高 2.86 倍：真实 16C→45.7C（刚过起转阈值就
   转）、20C→57C、25C→71C、**30C→85.7C 直接满速** —— 这正是「16C 起转转速好高、
   像满速、很吵」的根因。此前把 `start_speed` 100→50→20 只压低起转那一瞬，没解决
   温度被虚高的病根（治标不治本）。
   改为 **temp_div=1000** 后读数=真实摄氏度：真实 <45C 完全停转、45C 起以
   `start_speed=20`（约 8%）微转、55C≈20%、65C≈32%、85C 满速 —— 常温静音、高温
   仍线性加速散热。只调这一个换算参数：不写自脚本、不动内核 cooling，仍是飞牛
   `pwm-fancontrol` + `board.json` 原生接管。
   算法出处：`https://github.com/JiaY-shi/fancontrol`（同源 userspce 温控器，字段与
   默认值一致：`start_temp=45`/`full_speed_temp=85`/`max_speed=255`/`temp_div=1000`，
   明确 "thermal_file values normally contain millidegrees Celsius, so temp_div=1000
   is the default"）。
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
uboot/lubancat4-first16m.bin        16MiB 载荷（构造+验证链见 uboot/README.md）
uboot/SHA256SUMS
refs/                 官方真值件（dtb×2 + factory dts + boot.scr）
refs/SHA256SUMS / README.md         四方考证与事实提取结论
```

## 与骨架的差异

- 无 `assets/*-set-mac.sh`（单网口，RK efuse 派生 MAC 由 u-boot 提供；
  若实机 MAC 漂移再补 set-mac —— 上板验收项）
- 无树外模块（K1 式 OTA 自愈包不适用：JL2101 在 6.18 树内建）
- 载荷是"构造件"而非"切片件"（官方 update.img 无现成盘前缀，按
  parameter.txt 构造 GPT 前缀区 + 官方引导链拼装，全过程五步验证）

## 实机验证状态（2026-12-17 更新）

- **已上板验证成功**：TF 卡刷本板固件后从 TF 卡启动，串口 ttyS2 全程出 log，
  U-Boot（armbian 主线）→ 内核 → fnOS systemd 全服务起来，到 `trim login:`，
  无 SError。引导链 SError 崩溃已修复（见 `uboot/README.md` 取证）。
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
  - 风扇（历史测试记录，已被上节 temp_div 修复取代）：`start_speed` 100→50→20 时
    实机 16.6C 的 `pwm1` 依次为 104→55→26（41%→21%→10%）；但这只压低起转那一瞬，
    常温仍在转。最终修复改 `temp_div` 350→1000，使真实 <45C 完全停转、45C 才起转，
    仍是飞牛 `pwm-fancontrol` 原生接管。
- 其余上板验收项（千兆协商 / msata SSD 识别 / LED 呼吸接管 /
  MAC 稳定性）仍建议逐一确认；这些是本板其它功能项，与本次修复正交。
