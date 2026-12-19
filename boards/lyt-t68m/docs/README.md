# LYT T68M（RK3568）板级说明

> 本板是飞牛线的起点仓（原 `xck-nas`），合仓初期曾按 legacy 登记；
> **2026-12-20 已按统一标准完成整改并通过全部门禁，现为 7 块标准板之一**。
> 起点仓原始说明保留在 `docs/README-xck.md`（历史存档，仅作取证参考）。

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3568 |
| DTB | `rk3568-lyt-t68m.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编） |
| 载荷窗口 | 32 MiB（`[17408, 17408+32MiB)`，标准 A 自建 `u-boot-rockchip.bin` 注入） |
| 成熟度 | 标准 |
| 特有件 | 硬件看门狗保命件（喂狗脚本 + 开机自启；内核挂死时超时硬复位自愈） |
| 板级事实 | 双 GMAC 千兆网口（`gmac0` = `lan1` / `gmac1` = `lan2`）+ 双 PCIe RTL8125 2.5G 网口（`pcie3x1` = `lan4` / `pcie3x2` = `lan3`，子板形态）；`pcie2x1` 停用以释放 `combphy2` 给 SATA2；RTC、SDIO WiFi、SATA、ADC MASKROM 键、2 颗 LED（`green:power` / `red:state`）、`cma=256M` |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3568-lyt-t68m.dts` | 板级 DTS 源（**标准 B**：`#include "rk3568.dtsi"` + `DT_ENABLE_NPU` + `rk3568-ip.dtsi` + `rk3568-ip-rk809.dtsi`，只写差异，全量覆盖加速器/外设） |
| `assets/` | `board.json`（model + 两颗 LED）+ `lyt-t68m-watchdog.{sh,service}` |
| `gates/dts-gate.sh` | DTB 门禁**唯一入口**，带 `--selftest` 负例自测（媒体层防回归：转码死机事故） |
| `patches/fix-npu-sdk-once.py` | 一次性改 DTS 源的生成器（产物已落在 `dts/`，留作可复现；不参与装配） |
| `refs/` | 本板参照 DTB + 官方 R5S 参照件（来源见 `refs/README.md`，指纹见 `refs/SHA256SUMS`） |
| `uboot/` | 标准 A 自建 U-Boot 配置（`defconfig.fragment` + `uboot.fragment` + README/SHA256SUMS，零二进制） |
| `docs/README-xck.md` | 起点仓原始说明（**历史存档**） |
| `docs/待对齐.md` | 历史偏离清单（已全部完成整改，现仅作记录） |

## 与标准骨架的差异

无硬性偏离。契约 `[rknn]` 写 `omit_reason`（RK3568 单核 NPU，钉核无对象），属框架允许的显式表态；
`[board_json]` 已配置实际 `assets/board.json` 并声明两颗 LED（fan 段因无实机测温数据暂不写，避免编造事实）。
本板是标准板，新板请照 `dc-a588` / `g68-plus` 与 `docs/标准适配流程.md` 写，不要照 `README-xck.md` 抄。
