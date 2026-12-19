# 仓库导览（`boards/kickpi-k1/`）—— 每个文件一行说明

> 本板已并入统一框架 `lyw-fn`：旧仓根目录的 `build-k1-fnos.sh` 等脚本职责已由
> `common/` 共享层（`build-dtb.sh` / `build-uboot.sh` / `assemble.sh` / `image-gate.sh`）
> 承担；本板只保留板级事实、资产与判据。历史文档中出现的旧脚本名仅作取证记录。

## 一、契约与入口

| 文件 | 作用 | 谁消费 |
|---|---|---|
| `board.toml` | 板级唯一真源（身份 / 基镜像 / DTB / 内核 / U-Boot / env / mask / hooks / gates） | `common/board.py`、`common/*.sh` |
| `uboot/{defconfig.fragment,uboot.fragment,README.md,SHA256SUMS}` | 标准 A 自建 U-Boot 源码配置（零预编译二进制） | `common/build-uboot.sh kickpi-k1` |
| `assets/board.json` | 飞牛用户态板级配置（model + LED `work-led`） | 镜像装配、`board-json-check` / `led-gate` |

## 二、设备树

| 文件 | 作用 |
|---|---|
| `dts/rk3568-kickpi-k1.dts` | 板级 DTS 源（标准 B：include `rk3568.dtsi` + `rk3568-ip.dtsi`，只写差异） |
| `dts/r5s-media-allowlist.txt` | 媒体簇对标例外清单（每条例外须写理由与实机证据） |
| `refs/rk3568-kickpi-k1.dtb` | 参照产物（只对照，不参与装配；来源见 `refs/README.md`） |
| `refs/rk3568-nanopi-r5s-official.dtb` | 飞牛官方 R5S 参照件，契约 `[gates].parity` 的基准 |

## 三、模块与素材

| 作用 | 位置 |
|---|---|
| Maxio PHY 驱动源 | `modules/src/maxio.c`、`modules/src/BUILD-RECIPE.md` |
| SWT6621S WiFi/BT 源码包（已含 6.18 补丁） | `modules/wifi-src.tar.gz` + `modules/src/WIFI-SRC-ORIGIN.txt` |
| WiFi 补丁 | `patches/wifi-6.18-port.patch` |
| WiFi 射频固件（15 个） | `modules/firmware/SWT6621S_*` |
| 设备端 OTA 自愈 | `modules/ota/modules-ensure.sh` + service |
| 镜像内脚本/单元 | `assets/*.sh`、`assets/*.service`、`assets/*.timer` |

## 四、钩子与门禁

| 文件 | 作用 |
|---|---|
| `hooks/pre-build.sh` → `hooks/build-modules.sh` | 构建期按基镜像 header 编树外模块（vermagic 硬闸） |
| `hooks/payload-post.sh` | 载荷后 boot_targets 修补 + FIT 重签 |
| `hooks/rootfs.sh` | 模块/固件/OTA 件/修复件注入与 enable、官方 resize-rootfs 缺陷修正 |
| `gates/dts-gate.sh` | DTB 门禁唯一入口（→ `dts-net.sh` + `dts-media.sh`，带 `--selftest`） |
| `gates/static.sh` | 板级静态判据（EEE/修复件/vermagic/离线/源码包与 LF） |
| `gates/bootchain.sh` | 镜像侧六环引导链（`[gates].image_extra`） |
| `gates/fit-resign.py`、`patch-uboot-boot-targets.py`、`dtb-soc-consistency.py` | FIT 重签、boot_targets 补丁、SoC 一致性提示 |

## 五、文档

| 文件 | 作用 |
|---|---|
| `docs/README.md` | 当前板级说明（板级事实、标准状态） |
| `docs/PORTING.md` | 移植指南与历史踩坑总表（文首有历史口径说明） |
| `docs/TROUBLESHOOTING.md` | 故障复盘（历史记录，只补注不改写） |
| `docs/OTA-验收单.md` | 在线升级后 P1/P2/P3 验收 |
| `docs/REPO-MAP.md` | 本文件 |
