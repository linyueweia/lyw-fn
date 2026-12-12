# refs/ — AI733 硬件真值件与旁证

fnOS 硬件真值来自已在本板成功启动的第三方固件；其余文件来自 `linyueweia/ai` 原厂提取资料，只作旁证。sha256 见 `SHA256SUMS`。

| 文件 | 来源 | 用途 |
|---|---|---|
| `rk3588-ai-733-fnos-hardware-truth.dtb` | 能启动的 fnOS 6.18.18 固件提取树 | **硬件事实最高仲裁真值**：身份/关键节点/物理基址/status；`dts/rk3588-ai-733.dts` 即此树 |
| `rk3588-ai-733-vendor.dtb` | `vendor/dts/boot-fdt.dtb` | vendor-6.1 骨架与历史旁证，非身份真值 |
| `rk3588-ai-733-vendor.dts` | 上述 DTB 反编译 | 便于 grep 节点，不作为编译输入 |
| `rk3588-ai-733-armbian.dtb` | `armbian/dts/rk3588-ai-733.dtb` | 旁证 |
| `rk3588-ai-733-armbian.dts` | 上述 DTB 反编译 | 旁证文本 |
| `fnos-boot/boot.cmd` | 官方基镜像 p1 `/boot.cmd`（4724 B） | **引导契约真值**：读 `fnEnv.txt`、`root=PARTUUID(p2)`、内核名来自 `kernelfile` |
| `fnos-boot/boot.scr` | 官方基镜像 p1 `/boot.scr`（4796 B legacy uImage） | 判据输入：`common/bootscr-parse.py` 直接从它解析契约，防止再被旧文档带偏 |
| `fnos-boot/fnEnv.txt` | 官方基镜像 p1 `/fnEnv.txt`（97 B） | 官方键基线：**只有 kernelfile**，没有 fdtfile / soc / rootfstype |
| `fnos-boot/base-board.json` | 官方基镜像 p1 `/board.json`（115 B） | 官方通用板型 `generic,rockchip`，本仓装配时整体替换 |

**不要用 DC-A588 固件的 DTB 当 AI733 真值。** 那些 DTB 的 model 是 `ztl, A588` / `ztl-A588`，gmac0 okay、`rgmii-rxid`、`tx_delay=0x43/0x44` 属于 DC-A588。

> 2026-12-11 更正：本目录原先归档的 `armbianEnv.txt + boot.cmd`（读 `${prefix}armbianEnv.txt`、
> 加载 `${prefix}Image`）**不是**飞牛基镜像的引导链，是 arbmian 变体。按它推出的
> 「写 fnEnv 无效 / 必须造 Image / rootdev 决定挂根」三条结论全部作废。现归档件取自
> 官方基镜像 p1 实名文件，`boot.scr` 与 `boot.cmd` 同源，`common/bootscr-parse.py`
> 每次装配都从镜像里的 boot.scr 重新解析，不依赖本文档。

## 硬件真值升级（2026-12-11，fnOS 能启动固件实机裁定）

业主确认能启动本板的固件 `fnnas_rockchip_ai-733_k6.18.18_2026.09.23.zip`，其板级 DTB
`rk3588-ai-733-fnos.dtb`（130337 B / 880 节点）为**硬件事实的最高仲裁真值**，归档于
`rk3588-ai-733-fnos-hardware-truth.dtb/.dts`，启动链在 `fnos-boot/`（boot.cmd + armbianEnv.txt）。

- 身份真值：`compatible="ai733,rk3588"` / `model="AI733 RK3588 Board"`。
  vendor.dtb 里的 `rk3588-evb7-lp4-v10` 是原厂沿用的 RK 公版模板名，非 AI733 真身份。
- 硬件事实：PCIe×2 okay / ×1 disabled、双 GMAC disabled、mcu_s105、各 i2c/串口/USB/PWM
  物理基址与 status、WiFi=AP6398S SDIO、loader=ddr-v1.18-9fa84341ce。
- `console=ttyS2,1500000` + `earlycon`（本线 fnOS 6.18 headless，与 AI-II 的 6.1 fiq 线刻意不同）。
- `tools/hardware-truth-gate.py` 做硬件事实子集交叉验证（关键节点存在性/物理基址/status），
  逐属性全等审计仍以 vendor.dtb 原厂取证件为地面真相——取证件保持原样不作改写。
