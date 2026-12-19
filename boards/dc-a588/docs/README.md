# DC-A588（RK3588）板级说明 —— **范式基线**

> 这块板是七板里的"尺子"：合仓时挑它当范式，因为它最早把四件事同时做到并有实机验收
> （三件套配方固定 5 段、`kernelfile` 从 p1 实况取、`board.json` 单点判据、装配与判据分离）。
> 新板照抄时，**先看这块板**。

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3588 |
| DTB | `rk3588-dc-a588.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编） |
| 载荷窗口 | 16 MiB（`[17408, 17408+16MiB)`） |
| 成熟度 | **基线（范式）** |
| 特有件 | MAC 派生服务（`dc-a588-set-mac.sh` + `dc-a588-fix-macs.service`）、NPU 钉核（`[rknn].core_mask = "all"`）、红外接收（`gpio-ir-receiver` @ GPIO3_PD5） |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3588-dc-a588.dts` | 板级 DTS 源（厂商版留档在 `refs/vendor-baseline/`） |
| `assets/` | `board.json`、MAC 派生服务与脚本 |
| `gates/dts-gate.sh` | DTB 硬门禁（唯一入口） |
| `gates/board-parity-check.py`、`gates/console-rootfs-gate.py` | 板级追加判据 |
| `refs/` | 官方 fnOS DTB 参照件 + `vendor-baseline/`（厂商 6.1 留档） |
| `uboot/` | 标准 A 自建 U-Boot 配置（`defconfig.fragment` + `uboot.fragment` + README/SHA256SUMS，零二进制；由 `common/build-uboot.sh` 构建） |
| `docs/DC-A588-fnOS-配方.md` | 实机配方（三段替换的取证与命令） |

## 与标准骨架的差异

无。本板即骨架本身（`tools/framework-lint.py --matrix` 六项全 ✓）。
