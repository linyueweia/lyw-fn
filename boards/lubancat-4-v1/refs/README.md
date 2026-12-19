# refs/ —— 真值与对照件（只做对照，不参与装配）

| 文件 | 来源 | 用途 |
|---|---|---|
| `refs_rk3588s-lubancat-4-v1.dtb` | **野火官方 Debian12 镜像** p1 `/dtb/rk3588s-lubancat-4-v1.dtb`（vendor 6.1.99，能启动 V1 真板的真值件） | 板级事实唯一裁判 |
| `refs_rk3588s-lubancat-4.dtb` | 同上镜像 `/dtb/rk3588s-lubancat-4.dtb`（EBF410068 旧版，用于对照 V1 与旧版差异） | 旁证 |
| `refs_rk3588s-lubancat-4-v1.factory.dts` | 上列 V1 dtb 反编译（dtc -I dtb -O dts） | 可读事实提取 |
| `refs_boot.scr` | 同上镜像 p1 `/boot.scr` | 官方 boot.scr 对照（基镜像自带 boot.scr 与之对账用） |

SHA256 见 `SHA256SUMS`。

## 来源镜像

`lubancat-rk3588-debian12-lite-20260904_update.img`（用户桌面原厂件，
2,282,685,002 B）。RKFW 壳 → RKAF 拆包（`rkimage.py`，基于 rkdeveloptool /
afptool / U-Boot rkcommon 的开源格式定义）→ boot.img（ext4，128MiB）→
`/dtb/rk3588s-lubancat-4-v1.dtb`（266,240 B）。壳级 MD5 校验通过。

## 板级事实提取结论（对 factory 真值的核对结果）

- **gmac1**：`rgmii-rxid` + `tx_delay=0x1b`（rx_delay 属性不存在）+ reset gpio3_B2
- **sata0**：`disabled`；**pcie2x1l2**：`okay`（官方出厂 = PCIe 模式；
  本板按用户口径反转成 msata 模式，见 docs/README.md）
- **USB**：fc000000=otg、fcd00000=host、fc800000/fc840000（HUB 四路）okay
- **LED**：sys_led GPIO4_B5 低有效 heartbeat（vendor label 为 sys_led，
  6.18 树自带版 label 为 sys_status_led —— board.json 跟树版实名）
- **风扇**：pwm-fan，pwms=pwm0 5ms 周期
- **PMIC**：rk806 + system-power-controller；RTC hym8563

## gmac1 delay 四方考证（用户要求彻底查清，完整证据链）

| 来源 | phy-mode | tx_delay | rx_delay | 日期 |
|---|---|---|---|---|
| 野火 vendor 5.10/6.1 源码 + **出厂 DTB 真值** | rgmii-rxid | 0x1b | 无（注释禁用） | — |
| 主线 patch 提交版（LKML 2026-07-05） | rgmii-rxid | 0x1b | 无 | 2026-07-05 |
| 主线 torvalds 合入版（6d9430d587149） | **rgmii** | 无 | 无（review 后改"PCB 自带 skew"） | 2026-07-29 |
| **飞牛树（unifreq）自带版**（282270d1f9，ophub PR#125） | rgmii-rxid | **0x00** | **0x1b** | 2026-05-13 |

结论：四种写法各不相同，物理配置不可能同时成立。**本板取舍（用户口径）：
飞牛官方内核树自带定义就是"飞牛官方的做法"，本仓不覆盖** —— 板级 DTS
不含 gmac1 覆盖，门禁把树版三个值（rxid / tx 0x00 / rx 0x1b）钉死防漂移。
树内其它野火板（lubancat-5: rgmii-rxid+tx 0x20）也是飞牛树自成体系的同款风格。

## 边界（诚实标注）

- static 全量核对不能替代实机启动 —— 本板已于 2026-12-17 TF 卡实机启动到 `trim login:`
  （详见 `docs/README.md`「实机验证状态」）；2026-12-20 新增的 ES8388 音频/线控键与标准 A
  U-Boot 仍需按 F8 复验并回写。
- WiFi：本板无板载 WiFi（仅 mini PCIe 可选模块）；mini PCIe 通道已按用户
  口径配成 msata，插 WiFi 网卡与 msata SSD 互斥（combphy0_ps 二选一）
