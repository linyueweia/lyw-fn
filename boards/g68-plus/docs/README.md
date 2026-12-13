# NSY G68 Plus（RK3568）板级说明

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3568B2 |
| DTB | `rk3568-nsy-g68-plus.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编；源为该树自带同板 DTS） |
| 载荷窗口 | 32 MiB（`[17408, 17408+32MiB)`，第三方 G68 飞牛固件首 32MiB 切片） |
| 成熟度 | 标准 |
| 网口 | 双 RGMII：`gmac0`(fe2a0000) 走 RTL8367S DSA 五口交换；`gmac1`(fe010000) 接真 PHY |
| 灯 | `led-power`（gpio0 PC4，default-state=on），board.json 声明同名 sysfs |
| WiFi | MT7916 走 PCIe（3 组 PCIe：3.0 两组 + 2.1 一组） |
| 串口 | `stdout-path = serial2:1500000n8` |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3568-nsy-g68-plus.dts` | 板级 DTS 源（飞牛 6.18 树自带同板 DTS，1114 行 / 8 include） |
| `assets/board.json` | 飞牛 board.json（model + led-power 声明） |
| `gates/dts-gate.sh` | DTB 硬门禁（唯一入口）：身份 / 无 bootargs / 双网口 / DSA / PCIe / 灯 |
| `refs/` | 原厂 SPI 真值 dts + 第三方飞牛 DTB 参照（只对照，不装配） |
| `uboot/g68-fnos-first32m.bin` | 仓内 u-boot 载荷（产地与指纹见 `uboot/README.md`） |
| `docs/README.md` | 本说明 |

## 与标准骨架的差异

| 差异 | 说明 |
|---|---|
| `[rknn]` 写 `omit_reason` | RK3568 单核 NPU，无可钉核形态（同 K1/T68M） |
| 载荷来自第三方个人适配固件 | 只取引导字节作硬件引导事实（同 K1/H88K/T68M 用第三方 istoreos 件先例）；DTS/rootfs/脚本一概不引入，其 DTB 仅作 refs 旁证 |
| DTS 源为内核树自带同板件 | 飞牛 6.18 树上游已维护这块板，直接取同树件最稳；板级事实仍用原厂 SPI 真值复核 |

## 证据链

`原厂 SPI 真值(dts) ─┐`
`                    ├→ 板级事实一致 → dts/ 源（6.18 树）→ build-dtb.sh 现编 → dts-gate.sh 判红`
`第三方飞牛 DTB ─────┘`
`第三方飞牛镜像引导区 → uboot/ 载荷（指纹钉死）→ payload-inject 三魔数在位`
