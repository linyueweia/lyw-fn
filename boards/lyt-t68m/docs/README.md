# LYT T68M（RK3568）板级说明 —— **legacy（起点仓）**

> 起因仓：整套飞牛适配是从这块板做起的。方案能用，但**不是标准** ——
> 它的 DTS 是完整 dump（不是按范式重写），另有若干项待对齐。
> 契约里挂 `[meta].legacy = true` + `legacy_notes = "docs/待对齐.md"`，
> `common/board.py verify` 强制要求那份清单存在 —— 免得后来者把它当模板抄。

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3568 |
| DTB | `rk3568-lyt-t68m.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编） |
| 载荷窗口 | 32 MiB（`[17408, 17408+32MiB)`，`src_offset = 17408`：全量前缀件） |
| 成熟度 | **legacy（起点仓）** |
| 特有件 | 硬件看门狗保命件（喂狗脚本 + 开机自启；内核挂死时超时硬复位自愈） |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3568-lyt-t68m.dts` | 板级 DTS 源（完整 dump 展开式，待按范式精简） |
| `assets/` | `lyt-t68m-watchdog.sh` + `lyt-t68m-watchdog.service` |
| `gates/dts-gate.sh` | DTB 门禁（媒体层防回归：转码死机事故） |
| `patches/fix-npu-sdk-once.py` | 一次性改 DTS 源的生成器（产物已落在 `dts/`，留作可复现） |
| `refs/` | 本板 DTB 产物 + 官方 R5S 参照件 |
| `uboot/lyw-istoreos-first32m.bin` | 仓内 u-boot 载荷（U-Boot 2025.10-OpenWrt / ddr-v1.23，产地见 `uboot/README.md`） |
| `docs/README-xck.md` | 起点仓的原始说明（历史记录） |
| `docs/待对齐.md` | **偏离清单**：还有哪几项没对齐标准范式 |

## 与标准骨架的差异（全部登记在 `docs/待对齐.md`）

| 差异 | 状态 |
|---|---|
| `[board_json]` 写 `omit_reason`（缺实际 `board.json`） | 待补（清单 S8 项） |
| `[rknn]` 写 `omit_reason`（RK3568 单核，钉核无对象） | 已定论，不是缺口 |
| DTS 是完整 dump，未按范式精简 | 待对齐（清单 S6 项；改写 DTS 需要实机窗口） |

`tools/framework-lint.py` 对 legacy 板只提示、不计硬红 —— **但清单必须真在**，
否则"看着标准，其实是例外"就是最坏的形态。
