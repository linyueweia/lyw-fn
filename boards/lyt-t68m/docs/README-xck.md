> **历史存档（2026-12-20）**：本文是 T68M 起点仓 `xck-nas` 时代的原始说明，
> 文中描述的展开式 DTB、预构建载荷与旧流水线均已被统一标准 A/B/C 取代。
> 当前板级说明见 `docs/README.md`，流程标准见 `docs/标准适配流程.md`。

# xck-nas

为 **LYT T68M（RK3568）** 生成**完整设备树 DTB**（`rk3568-lyt-t68m.dtb`），并基于**飞牛官方通用基镜像**自动打包**完整 fnOS 固件镜像**（`.img.xz`）。

## 现状速览（2026-09）

- **DTB 基底**：飞牛 6.18 原生 **NanoPi R5S**（`rk3568-nanopi-r5s.dtb`，取自飞牛官方基镜像 BOOT 分区）展开式骨架 + **T68M 板级覆盖**。
- **NPU 已验证**：`iommu@fde4b000` compatible 为**双值**
  `"rockchip,rk3568-iommu" "rockchip,iommu-v2"`，同时匹配
  6.18 主线 rk3568-iommu v2 驱动与 Rockchip SDK 血统（与 SDK 官方 DTB 语义一致）。
- **最终产物哈希**：
  - `dts/rk3568-lyt-t68m.dts` → `3cc8ffc2d80d8e857678700e48172b0edd219544625f4a0f18702b2a5e9d2075`
  - `refs/rk3568-lyt-t68m.dtb` = `uboot/rk3568/lyt-t68m/rk3568-lyt-t68m.dtb` = `4f785bc7d9731763405a3a66605bf0ffa2c0035c28d8493f6dd4a3791beb6db6`
- **内核**：`6.18.18.c951-trim`（飞牛通用内核，含完整 Rockchip drivers），**rknpu v0.9.8**。
- 固件 rootfs **不扩容**，保持官方默认大小（`chore: 移除扩容逻辑`，commit `6bf3f10`）。

## 仓库能做什么

本仓库包含两条独立流水线：

| 流水线 | Workflow | 产物 | 触发方式 |
|--------|----------|------|----------|
| **完整固件打包** | `Build FnOS T68M Image` | `fnos_Mainland-PE_arm_12_LYT-T68M.img.xz` + SHA256SUMS（发布到 Release） | 手动触发 |
| **DTB 云编译** | `Build DTB only` | `rk3568-lyt-t68m.dtb`（artifact 保留 7 天；tag 推送自动发 Release） | 手动 / push `dts/**`、`build-dtb.sh` |

## DTB 移植血统与 NPU 修复

### 基底选择（重要）

本仓库 DTB **以飞牛 6.18 原生 NanoPi R5S 为骨架**，不使用其他方案的
DTB 作为骨架。移植流程：

1. 从飞牛 6.18 官方基镜像（`fnnas-official-arm64-image_rockchip.img`）BOOT 分区提取
   原生 DTB（`rk3568-nanopi-r5s.dtb`，SHA256 `95d4f336...`）并反编译为展开式 DTS；
2. 以 R5S 骨架为顶层顺序基准，将 T68M 板级节点（网口/PCIe/SATA2/SDIO/LED/regulator/PMIC 等）
   按「名+地址」配对替换或追加；
3. SoC 通用节点（含 NPU 集群、iommu、opp 表、时钟、电源域）默认**保留骨架值**，
   T68M 特有的板级电源/外设引用保留 T68M 值。

> 骨架与 T68M 的 SoC 级定义同源（飞牛 6.18 基镜像同一套 RK3568 SoC 展开），
> R5S 与 T68M 的 186 个公共顶层节点中 168 个语义完全一致，仅 18 个板级节点
> （SATA/Ethernet/PCIe/MMC/pinctrl/多媒体 opp 挂载等）按 T68M 硬件覆盖；
> NPU 核心 5 节点（`npu@fde40000`/`iommu@fde4b000`/`bus-npu`/opp 表）与 R5S 骨架
> 语义零差异。R5S 骨架独有的 `gpio-leds`（R5S 板载 LED）不适用于 T68M，已剔除；
> T68M 独有的 `leds`/`sdio-pwrseq`/`vcc3v3-minipcie-regulator` 正确保留。

> 排查记录：前期曾因融合脚本把 `iommu@fde4b000`（NPU 的 MMU）错误覆盖为
> 旧 T68M 固件的**单值** `"rockchip,rk3568-iommu"`——虽然能匹配主线，
> 但丢失 SDK 血统兼容且违背「骨架优先」原则。已修复为双值并重新全流程验证
> （commit `5a2ceb9`）。

### NPU 子系统验证清单（全部通过）

| 维度 | 结论 |
|------|------|
| 电源链 | `rknpu-supply` → PMIC `DCDC_REG4`（`vdd_npu`，500–1350mV，init 900mV）；`bus-npu bus-supply` → `DCDC_REG1`（vdd_logic）；OPP 最高档 1000mV，余量 350mV |
| 电源域 | `power-domain@6`（reg=06，status=okay），关联时钟 ACLK/HCLK/PCLK_NPU_PRE 与主线 cru.h 全命中 |
| 时钟链 | `CLK_NPU=35 / ACLK_NPU=40 / HCLK_NPU=41 / SCMI_CLK_NPU=2`，resets=SRST_A/H_NPU(43/44)，init-freq 900MHz |
| efuse | `npu-opp-table` 6 个 nvmem-cells 全部正确指向：`npu-leakage@1c`/`core-pvtm@2a`/`mbist-vmin@9`/`npu-opp-info@42`/spec-serial@7/remark-spec-serial@56 |
| OPP 表 | 8 档（200MHz@850mV → 1000MHz@1000mV），`opp-supported-hw` 掩码 0xfb/0xf9，与骨架/SDK 三方一致 |
| 引用完整性 | 257 个 phandle 全唯一、565 节点无重复、无悬空引用、NPU/iommu/bus-npu status 全 okay |
| 归属核对 | NPU 核心 5 节点与 R5S 骨架**语义零差异**；与 SDK 官方 DTB（RK3568 平台参考）交叉验证一致 |

## 这个 DTB 包含什么

完整展开式 DTB（自包含，不依赖内核 dtsi），包含：

- **网络**：`gmac0`/`gmac1` 双千兆 + 2×PCIe RTL8125 双2.5G（`fe270000`/`fe280000`）
- **NPU/多媒体集群**：`npu@fde40000` + `npu-opp-table` + `bus-npu`/`bus-npu-opp-table` +
  `rkvdec` + `rkvenc` + `jpegd` + `iep` + `mpp-srv` + 相关 iommu/sram，全部 status=okay
- **SATA2**（`sata@fc800000`）+ **SDIO WiFi AIC8800**（`sdmmc2` + `sdio_pwrseq`）
- **PCIe**：按 iStoreOS v2 策略**禁用 `pcie2x1`**，释放 `combphy2` 给 SATA2
- **LED**：GPIO4_C5（红/state）+ GPIO4_C6（绿/power），default-state=on
- **PMIC**：RK809（`pmic@20`）完整 regulators（vdd_logic/vdd_gpu/vdd_npu/LDO 9 路）+ 独立 TCS4525（vdd_cpu）

> 注：主线上游 `rk3568.dtsi` 不含 RK3568 NPU 节点，因此直接拿主线风格
> `#include` 源码编译会缺 NPU。本仓库改用**展开式完整 DTS** 作为源，
> 任何 dtc 版本均可 100% 无损复现该 DTB（往返编译 sha256 一致）。

## 固件打包流程（Build FnOS T68M Image）

```
飞牛官方通用基镜像 (linyueweia/fnnas-base-images v1.0.0, .img.gz)
        │  gunzip 解压
        ▼
   fnnas-arm64/fnnas-arm64.img
        │  buildfnos.sh（DEVICE=lyt-t68m）
        ├── dd 写入 idbloader.img  @ LBA 64（32KB）
        ├── dd 写入 u-boot.itb     @ LBA 16384（8MB）
        ├── 挂载 BOOT 分区（ext4）
        │     ├── 覆盖 fnEnv.txt（fdtfile=rk3568-lyt-t68m.dtb, kernelfile=vmlinuz-6.18.18.c951-trim）
        │     ├── 覆盖 extlinux/extlinux.conf
        │     └── 强覆盖 dtb/rockchip/rk3568-lyt-t68m.dtb（4f785bc7 最终版）
        ├── 挂载 rootfs 分区（btrfs）
        │     └── 不扩容，保持官方默认大小
        ▼
   out/fnos_Mainland-PE_arm_12_LYT-T68M.img
        │  xz -9 压缩
        ▼
   out-compressed/fnos_Mainland-PE_arm_12_LYT-T68M.img.xz + SHA256SUMS
        │  action-gh-release
        ▼
   Release: fnos_t68m_<run_number>
```

**基镜像**：`linyueweia/fnnas-base-images` Release `v1.0.0` 的
`fnnas-official-arm64-image_rockchip.img.gz`——飞牛官方通用基镜像
（rockchip arm64），含全量 dtb + 通用内核 `6.18.18.c951-trim`，无设备绑定。

**关键校验（Verify 步骤）**：注入完成后校验产出镜像 BOOT 分区中的
`rk3568-lyt-t68m.dtb` sha256 必须与源 DTB 完全一致，否则构建失败。

## 使用

### 1. 打包完整 fnOS 固件（推荐）

**Actions → Build FnOS T68M Image → Run workflow** 手动触发。
构建完成后 Release 产出 `.img.xz` + SHA256SUMS，直接下载刷写。

### 2. GitHub Actions 云编译 DTB

**Actions → Build DTB only → Run workflow** 手动触发；或 push 修改 `dts/`
或 `build-dtb.sh` 时自动触发。产物以 artifact 形式保留 7 天，tag 推送自动发 Release。

### 3. 本地手动编译

编译 DTB 不需要交叉工具链，仅需 clone 内核源码 + 宿主 gcc/dtc：

```bash
./build-dtb.sh          # 自动：克隆 unifreq/linux-6.18.y → make ARCH=arm64 dtbs
sha256sum rk3568-lyt-t68m.dtb   # 应等于 4f785bc7...
```

## 目录结构

```
dts/rk3568-lyt-t68m.dts           # 展开式完整设备树源码（不含 #include，自包含）SHA256 3cc8ffc2...
refs/rk3568-lyt-t68m.dtb          # 完整预编译 dtb（SHA256 4f785bc7...）
refs/rk3568-nanopi-r5s-official.dtb  # R5S 官方原生 dtb（骨架来源，SHA256 95d4f336...）
build-dtb.sh                      # DTB 编译脚本（仅编译，不打包固件）
buildfnos.sh                      # fnOS 固件打包脚本（基镜像 + u-boot + dtb）
uboot/rk3568/lyt-t68m/            # T68M 设备目录（u-boot/fnEnv/extlinux/dtbfinal）
.github/workflows/build-dtb.yml       # GitHub Actions 云编译（仅 DTB）
.github/workflows/build-fnos-t68m.yml # GitHub Actions 打包完整固件
```

### uboot/rk3568/lyt-t68m/（T68M 设备目录）

| 文件 | 说明 |
|------|------|
| `idbloader.img` | first-stage bootloader（RK3568 通用，182KB） |
| `u-boot.itb` | FIT 格式 u-boot（RK3568 通用，1.1MB） |
| `fnEnv.txt` | 引导变量：`fdtfile=rockchip/rk3568-lyt-t68m.dtb` + `cma=256M`（对齐官方 R5S） |
| `extlinux.conf` | 系统引导配置（earlycon @ fe660000，console=ttyS2,1500000） |
| `rk3568-lyt-t68m.dtb` | 最终设备树（4f785bc7，与 dist/ 一致，76481B） |

## NPU（rknpu）支持与启用方式

T68M 的 NPU 由**飞牛内核自带的 out-of-tree 驱动**提供，与官方机型（NanoPi R5S / EasePi R1）**完全同源**，
本仓库**未对 NPU 做任何特殊改动**：

- **驱动**：`/usr/lib/modules/<kver>/updates/trim/rk_vcodec/rknpu.ko`（随固件自带）
- **开机自加载**：`/etc/modules-load.d/trim-rk_vcodec.conf` → `rga3` / `rknpu` / `rk_vcodec`
  （与官方 R5S、EasePi R1 固件中的内容**逐字一致**）
- **DTB**：NPU 节点（`npu@fde40000` / `iommu@fde4b000` / `bus-npu` / `npu-opp-table` / `power-domain@6`）
  与飞牛 6.18 原生 NanoPi R5S 官方 DTB **逐属性一致**（含 6 个 nvmem cell 与全部 phandle 引用）
- **运行态**：`/proc/rknpu/{version,freq,volt,load,power,reset}` 齐全，驱动 **v0.9.8**

### 启用 NPU 的正确步骤（与官方一致）

NPU 的**用户态运行时 `librknnrt.so` 与 AI 模型由飞牛官方的「飞牛AI引擎」应用提供** ——
官方固件同样不内置（这对 R5S / EasePi R1 也一样），因此本仓库固件**不做注入**。

1. **系统版本 ≥ 1.2.0604**
   （1.2.0302 时应用中心尚未上架该引擎，`appcenter-cli install trim.ai-runtime-rk3568` 会返回 `Application not found`）；
2. **安装引擎**：应用中心 → 安装 **「飞牛AI引擎(RK356x)」**
   （应用 ID：`trim.ai-runtime-rk3568`，约 1.9G；CLI 等价命令 `appcenter-cli install trim.ai-runtime-rk3568`）；
3. **打开加速**：相册 → 设置 → AI 设置 → 打开 **「AI 硬件加速」**；
4. **验证**：
   ```bash
   cat /proc/rknpu/version     # RKNPU driver: v0.9.8
   cat /proc/rknpu/load        # 跑 AI 任务时应 > 0%
   ```
   实测：T68M 开启后 `/proc/rknpu/load` 可达 **60%+**。

> 引擎安装后会把 `librknnrt.so` 自动部署到 `/usr/lib/`、`/ld_lib/`、`/vol1/@sysappmeta/ai-manager/solib/` 三处，
> **无需手工放置**。

## 已知约束

- 禁用 `pcie2x1` 后，原 PCIe2x1/miniPCIe 通道上的非 SATA2 设备不可用。
- GPU 用飞牛主线开源驱动（panfrost）。
- 引导：`fdtfile=rockchip/rk3568-lyt-t68m.dtb`；串口 `console=ttyS2,1500000`。
- 内核 `6.18.18.c951-trim`，rknpu v0.9.8，CMA `1G`（2026-10-15 定案：rknpu 单次要 173/339MB 连续 DMA，`256M` 池小于 339MB 请求必失败，闭源驱动失败路径整机挂死——与 lyw-kf K1 线同案取证，详见 lyw-kf 仓 TROUBLESHOOTING.md 6e 章）。
- 硬件看门狗：注入 `lyt-t68m-watchdog.service`（开机自启持续喂 `/dev/watchdog0`，官方 fnOS 零管理），内核挂死时硬件超时硬复位自愈，不再人工断电。

## 验证（开机后）

```bash
dmesg | grep -E "sata|sdmmc2|wifi|r8125|gmac|usb|npu|rknpu"
lspci -tv                            # 2.5G 网卡 RTL8125
cat /sys/block/sata*/device/model    # SATA2 子板硬盘
cat /sys/kernel/debug/rknpu/version  # NPU 可用性（rknpu v0.9.8）
cat /sys/class/devfreq/fdab0000.npu/cur_freq   # NPU 当前频率（应 ≈900MHz）
```

## 转码死机防护：媒体层对齐官方（2026-10-19）

**背景**：K1 线 2026-10-19 实测定案（lyw-kf 仓 TROUBLESHOOTING 6f）——fnOS 相册浏览/转码视频时，
移植 DTB 与官方 RK3568 设备的三类差异会被 10-18 更新后的新 `rk_vcodec.ko`（of_match 按官方形态写）
引爆：解码任务收不到中断（`rk_vcodec: timing: irq : invalid`）→ `mpp_rkvdec2 resetting...` 风暴 →
整机挂死（硬件看门狗 89s 自愈）。T68M 与 K1 同 SoC 同 fnOS 体系，逐项体检结论：

| 项 | T68M（修复前） | 官方标尺（仓内 r5s-official） | 处置 |
|---|---|---|---|
| IOMMU compatible（8 节点） | 7 双串 + `fe043e00` 单串 | 同 | 无缺陷 ✓ |
| `vepu@fdee0000` | `rockchip,vpu-encoder-v2` | 同 | 无缺陷 ✓ |
| rkvdec 锁频 / `disable-auto-freq` | 396/396/396/600 + 有 | 同 | 无缺陷 ✓ |
| **rkvdec/rkvenc OPP 链接** | **挂 2 个（全文件 9）** | **官方 7（CPU×4+GPU+NPU+bus-npu）** | **已删（本轮唯一改动）** |
| mpp-srv / sram / 媒体单元清单 | 与官方一致 | 同 | 无缺陷 ✓ |

**改动**：`dts/rk3568-lyt-t68m.dts` 删 `operating-points-v2 = <0x105>`（rkvdec）与 `<0x104>`（rkvenc）；
`dist/` 与 `uboot/`（镜像实际烧入）两份预编译 DTB 同步（76555→76523 B，新旧反解 diff 恰好只少这 2 行）。

**门禁**：新增 `gates/dts-gate.sh`（MEDIA-DTS GATE(T68M)）——断言 OPP=7 基线、IOMMU 形态、
vepu 官方名、rkvdec 锁频、媒体单元齐全、EEE 官方默认、NPU iommu 串；接入 **build-dtb.yml**（现编产物 +
dist + uboot 三份全验，堵住 uboot 拷贝陈旧没人管的洞）与 **build-fnos-t68m.yml**（uboot 拷贝＝镜像
实际烧入件，依赖补 `device-tree-compiler`）。负例实测：修复前的 DTB 精确报 3 处 FAIL（rc=1）、
修复后 ALL PASS（rc=0）。

**看门狗（本仓 10-15 起已内置，无需补）**：`assets/lyt-t68m-watchdog.{sh,service}` 由 `buildfnos.sh`
构建期注入 → `multi-user.target.wants` 使能 → **三件自检缺一 `exit 1`**（构建期硬失败）；
脚本 `fd 常开` 喂狗 + `Restart=always`，RK3568 DW 狗无 magic close（K1 实测 MAGICCLOSE=0）
→ 进程/内核死后超时硬复位自愈。

**验收边界（如实）**：T68M 存量 fnOS 机 `192.168.10.223` 当前离线、`.1` 跑的是 iNextOS（不同产品线），
本轮验收止于「门禁负/正例 + 新旧 diff 等价」；实机转码复测待 `.223` 上线后按 K1 判据补
（`journalctl -k -b | grep -c 'resetting\.\.\.'` = 0、相册连播流畅、`ffmpeg hevc_rkmpp` EXIT=0）。

## 变更记录

| commit | 内容 |
|--------|------|
| （本次） | **fix**: 媒体层对齐官方 —— rkvdec/rkvenc 去 OPP 链接（官方 OPP 基线=7，多的正是这两个）；新增 `gates/dts-gate.sh` 媒体门禁并接入 build-dtb 与 fnOS 两个 workflow（含 uboot 拷贝防陈旧）；dist+uboot 两份预编译 DTB 现编同步（76555→76523 B） |
| （本次） | **docs**: README 补充 NPU 启用流程（系统 ≥ 1.2.0604 + 安装 `trim.ai-runtime-rk3568`「飞牛AI引擎(RK356x)」+ 相册开启 AI 硬件加速；固件侧无需 NPU 特改） |
| （本次） | **feat**: DTB 基底切换至飞牛 6.18 原生 NanoPi R5S 骨架（460 节点三方归属全对齐，仅 phandle 编号重排；剔除 R5S 板载 gpio-leds，保留 T68M leds/sdio-pwrseq/minipcie regulator） |
| `5a2ceb9` | **fix**: NPU `iommu@fde4b000` compatible 恢复双值（对齐骨架，兼容主线+SDK 血统） |
| `bd08181` | **feat**: T68M DTB 移植至 6.18 EasePi R1 骨架（历史基底，已被 R5S 取代） |
| `6bf3f10` | **chore**: 移除扩容逻辑（rootfs 保持官方默认大小） |
| `0b20045` | **docs**: README |
| `6a7be17` | **ci**: 使用自家通用基镜像源，去除旧方案字样 |

---

## 刷写完必做：GPT 按目标盘适配（否则卡在 `Waiting for root device`）

镜像只写到盘的头部，GPT 主头里的 `alternate_lba` / `last_usable` 仍指向**镜像文件末尾**。
刷进比镜像大的卡（几乎所有 TF/SD 卡）后：

- **U-Boot 宽容**：照样从 `mmcblk1:1` 读 `boot.scr`，引导看起来完全正常；
- **Linux 内核严格**：`alternate_lba` 不在设备末尾就拒绝整张分区表 → `mmcblk1:` 后面
  **不列 p1 p2** → 卡死 `Waiting for root device PARTUUID=...`（无 panic、无报错、干等）。

**刷完对目标盘跑一次**（三仓通用同一份工具）：

```sh
# 1) 按目标盘真实容量重算 GPT 全部字段（主/备头 + 分区项 + 保护 MBR），并把 rootfs 的 PARTUUID 换新
python3 common/gpt-fix.py /dev/sdX --apply --renew-partuuid=2

# 2) 判据
fdisk -l /dev/sdX                    # 必须能看到 p1 / p2
python3 common/gpt-fix.py /dev/sdX    # 必须输出「GPT 全字段自洽（主/备/MBR）」
```

`--renew-partuuid=2` 的作用：本仓镜像与板上 eMMC 里的系统同源时 `rootfs` 的 PARTUUID 相同，
内核会**先挂到 eMMC 那个**（起的是旧系统而不是卡上的）。换掉 GUID 即可，
`boot.cmd` 用 `part uuid` 现场取值，**不需要改任何引导文件**。

构建期已有同一道门禁（装配末尾 `gpt-fix.py --apply`），保证**镜像自身**自洽；
上面这一步是**设备侧**适配，两者都要跑。

> 2026-10-27 实机两次踩坑：T68M 与 K1 都表现为「U-Boot 正常、内核干等根设备」，
> 日志特征 = `mmcblk1: mmc1:… 14.7 GiB` 之后**没有** `mmcblk1: p1 p2` 这一行。
