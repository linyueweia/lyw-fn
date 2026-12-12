# H88K（RK3588）板级说明

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3588 |
| DTB | `rk3588-hlink-h88k.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编） |
| 载荷窗口 | 32 MiB（`[17408, 17408+32MiB)`，件长恰好等于窗口） |
| 成熟度 | 标准 |
| 特有件 | **官方 T6 同形态**（三核聚合 + MMU 合 bank）、MAC 派生服务、mdadm 阵列与卷挂载单元 |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3588-hlink-h88k.dts` + `dts/rk3588-hlink.dtsi` + `dts/fnos-accel.dtsi` | 板级 DTS 源（加速度层单拆一份 dtsi） |
| `assets/` | `board.json`、`fnEnv.txt`、MAC 服务/脚本、`mdadm-array.conf`、`vol1-pool-mount.service` |
| `gates/dts-gate.sh` | DTB 硬门禁（唯一入口） |
| `gates/adapt-official-dtb.py`、`gates/preflight-dtb.py` | 官方 DTB → 板级 DTS 的改造与预检 |
| `refs/` | `t6-official.dtb`、`istoreos-h88k.dtb`、实机 iNextOS DTB、厂商 6.1 DTS，以及 `make-final-dtb-legacy.py` / `verify-dtb-legacy-vendordtb.sh`（厂商 DTB → 板级 DTS 的改造链，本板 DTS 的来源证据） |
| `uboot/h88k-istoreos2025-first32m.bin` | 仓内 u-boot 载荷（产地与指纹见 `uboot/README.md`） |
| `docs/H88K-fnOS-可用配方.md` | 实机配方（含内存 bank 与 T6 对齐的取证） |

## 与标准骨架的差异

无（六项全 ✓）。`refs/` 里多两件改造脚本是本板多出来的**证据**，不影响骨架。
