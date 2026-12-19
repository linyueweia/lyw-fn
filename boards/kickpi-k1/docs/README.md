# KICKPI K1（RK3568B2）板级说明

> 本板已按仓内统一标准完成改造（**标准 A 仓内自建 U-Boot + 标准 B 源码 DTS 全量覆盖 +
> 标准流程 F1–F8**）；与旧仓时代的差异见 `docs/PORTING.md` / `docs/TROUBLESHOOTING.md`
> 文首的历史说明。

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3568B2（KICKPI K1 V1.2） |
| DTB | `rk3568-kickpi-k1.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编） |
| 载荷窗口 | 32 MiB（`[17408, 17408+32MiB)`，标准 A 自建 `u-boot-rockchip.bin` 注入） |
| 成熟度 | 标准 |
| 特有件 | 树外模块（`maxio` 双千兆 PHY + SWT6621S WiFi/BT）+ **OTA 自愈**（换内核后自动重编，否则网口/WiFi 消失）；RK809 模拟声卡走主线 `simple-audio-card`（6.18 树无厂商 `multicodecs-card` 驱动） |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3568-kickpi-k1.dts`、`dts/r5s-media-allowlist.txt` | 板级 DTS 源（标准 B：`#include "rk3568.dtsi"` + `DT_ENABLE_NPU` + `rk3568-ip.dtsi` + `rk3568-ip-rk809.dtsi`，只写差异）+ 媒体簇对标例外清单 |
| `assets/` | `board.json`、`fnos-fix-log-errors.sh`、`kickpi-k1-load-modules`、`zz-kickpi-k1-modules`、日志采集件（service/timer） |
| `modules/` | `modules/src/maxio.c`、`wifi-src.tar.gz`（**上游钉住基线 + 本板补丁的成品**，见 `modules/src/WIFI-SRC-ORIGIN.txt`；指纹在 `modules/SHA256SUMS`）、`firmware/`（15 个 SWT6621S_*）、`ota/`（自愈单元与脚本） |
| `patches/wifi-6.18-port.patch` | WiFi 驱动 6.18 移植补丁 |
| `gates/dts-gate.sh` | DTB 门禁**唯一入口**，内部依次跑 `dts-net.sh`（网口）+ `dts-media.sh`（媒体簇），带 `--selftest` |
| `gates/static.sh` | 板级静态判据（EEE 保持官方默认 / 存量修复件真被装 / .ko vermagic / 默认离线 / 源码包按包处理 + 指纹） |
| `gates/bootchain.sh` | **镜像侧六环引导链**（契约 `[gates].image_extra`，由 `common/image-gate.sh` ⑥ 调用） |
| `gates/fit-resign.py`、`gates/patch-uboot-boot-targets.py`、`gates/dtb-soc-consistency.py` | FIT 重签 / boot_targets 补丁 / SoC 一致性 |
| `hooks/` | `pre-build.sh`、`build-modules.sh`、`payload-post.sh`、`rootfs.sh`（按 `[hooks]` 声明调用） |
| `uboot/` | 标准 A 自建 U-Boot 配置（`defconfig.fragment` + `uboot.fragment` + README/SHA256SUMS，零二进制） |
| `refs/` | 本板参照 DTB + 官方 R5S 参照件（指纹见 `refs/SHA256SUMS`，来源见 `refs/README.md`） |
| `docs/` | `PORTING.md`（移植指南）、`REPO-MAP.md`（文件导览）、`TROUBLESHOOTING.md`（故障复盘）、`OTA-验收单.md` |

## 与标准骨架的差异

| 差异 | 为什么允许 |
|---|---|
| `[hooks]` 四个槽位只在本板用到（`pre_build` / `payload_post` / `rootfs`，通过 hooks 调用） | 钩子槽位是骨架的**固定槽**，用不用是板级事实。本板需要：模块要按**运行内核**编（vermagic 绑定）、固件 15 个要落双路径、OTA 自愈件要装、官方 `resize-rootfs.sh` 的缺陷要修 —— 这些是判断逻辑，静态注入表表达不了 |
| 单元 enable 由 `hooks/rootfs.sh` 自己建（不走 `[[enable]]`） | 那些单元是钩子里**生成**的（不是静态注入件），静态表无从声明。规则：**静态注入的单元用 `[[enable]]`，钩子生成的单元由钩子自己 enable 并自证** |
| `[rknn]` 写 `omit_reason` 而不是实际数据 | RK3568B2 单核 NPU，钉核无对象。**显式表态"不适用"**是骨架要求，沉默不算 |

`[board_json]` 已配置实际 `assets/board.json`（`model_id=kickpi,k1`，声明 `work-led` → `heartbeat`），
由 `common/board-json-check.py` 与 `common/led-gate.py` 复核。

## 当前标准与验收

- 新增/修改 DTS 走标准 B 全量覆盖，`bash common/build-dtb.sh kickpi-k1` 同树现编并自动跑
  `tools/dts-coverage.py`、`dts-source-lint.py`、板级 `dts-gate.sh`；
- 实机历史记录与待复验项见 `docs/PORTING.md` §9 / `docs/OTA-验收单.md`；
- 标准 A 自建 U-Boot、以及 2026-12-20 全量基线补齐的 `vdpu` / `crypto` 节点需按标准流程 F8 做一次实机 `dmesg` 验收并回写本节。
