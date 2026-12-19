# lyw-fn —— 飞牛 fnOS 多板统一适配框架

> **一仓七板**：把原先五个「一板一仓」的飞牛适配仓（AI733 / DC-A588 / H88K / K1 / T68M）
> 收成**同一套契约 + 同一套装配器 + 同一套判据 + 同一套 CI**，随后在同框架内新增
> G68 Plus 与 LubanCat-4 V1，当前共 **7 块标准板**（全部通过标准 A/B/C 与流程门禁）。
> 加一块新板 = 用 `tools/new-board.py` 生成 `boards/<id>/` 骨架 + 填 `board.toml` 事实，**不改任何脚本**。
>
> **统一标准（2026-12-20 起，七板一致）**：
> - **A. U-Boot 仓内自建**：不再存放任何预构建载荷二进制。`common/build-uboot.sh`
>   用主线 U-Boot `v2026.04` + rkbin DDR/BL31 + binman 统一构建，RK3568 / RK3588 各一套
>   `generic-<soc>_defconfig + 每板 defconfig.fragment + generic DTB`，产出 `u-boot-rockchip.bin`。
>   与飞牛官方公开 `u-boot-rockchip-spi.bin`（同版本串口径）一致。
> - **B. DTS 全量覆盖内核源码树**：全部板级 DTS 都是源码形态（`#include "rk3568.dtsi"` /
>   `"rk3588.dtsi"` + 只写差异），禁止 dtc 反编译 dump；`tools/dts-source-lint.py` 判源码形态，
>   `tools/dts-coverage.py` 判全量覆盖（基线节点不能丢，GPU/NPU/VPU/RGA/MPP-SRV/JPEG 必须 okay，
>   RK3588 另含 JPEG 编码与 AV1，两路 SoC 均含 crypto；电源/LED/PWM/USB/HDMI/音频/时钟/
>   存储/网络/温控齐全），构建期强制运行。
> - **C. 一套流程（唯一标准，7 板 + 新增板同等适用）**：全部板必须走
>   [`docs/标准适配流程.md`](docs/标准适配流程.md) 的 F1–F8 流水线（取证 → 事实表 → 标准 B DTS →
>   契约 → 判据 → 编译覆盖 → 装配镜像 → 实机验收），逐项清单见
>   [`docs/新板适配清单.md`](docs/新板适配清单.md)，操作命令见
>   [`docs/从原厂固件到板级适配.md`](docs/从原厂固件到板级适配.md)。
>   流程产物由 `tools/flow-lint.py` 强制判（接入 `verify-all.sh` 与 CI），流程图/字段/编排全部共享。
> - **新增板一键脚手架**：`tools/new-board.py`（`collect` / `init` / `check` / `--selftest`）——
>   生成骨架 + 原厂取证 + 对照表 + 契约 + 判据 + 登记 workflow，并跑全套静态门禁。

## 为什么合并（不是"整理仓库"，是消灭一类缺陷）

一板一仓时代，同一段逻辑有 5 份实现，于是同一类坑被踩 5 次、修 4 次、漏 1 次：

| 坑 | 表现 | 曾经的代价 |
|---|---|---|
| 整份覆盖 `fnEnv.txt` | `kernelfile` 写死在仓库里，换基镜像后按名找不到内核 | 刷进去必黑屏 |
| board.json 内联副本 | 副本缺 `fan` 段，`pwm-fancontrol` 每开机 failed | 风扇不转，没人知道为什么 |
| payload 窗口写偏 | 32MiB 件从 LBA34 起写，溢出 17408B 进 p1 | 静默不启动 |
| GPT 备份表错位 | 烧到大卡后内核整表拒绝 | 卡死 `Waiting for root device` |
| 分片拿不到 diff | 浅克隆下 `git diff` 必 128，被当成"只改了文档" | run 40 秒假绿，什么都没验 |

所以本仓的判据不是"多写几个检查"，而是**把同一事实的表述收敛成一处**：
板级事实只在 `boards/<id>/board.toml`，装配只有 `common/assemble.sh`，
判据只有 `common/image-gate.sh` + 各板 `gates/`，编排只有 `build.yml` + 模板。

## 路线：官方基镜像 + 三件替换（与 iNextOS 整机构建是两条线）

| # | 件 | 位置 | 做法 |
|---|---|---|---|
| 1 | u-boot 载荷 | `[17408B, window)` | 板级引导件，覆盖 idbloader+FIT，**不碰母本 GPT** |
| 2 | 板级 DTB | p1 `/dtb/rockchip/<dtb>` | **飞牛内核树**（`unifreq/linux-6.18.y`）编译产物 |
| 3 | 引导 env | p1 `fnEnv.txt`（+ `armbianEnv.txt`） | 以**镜像自带**为底稿，只改 `fdtfile`/`kernelfile` |

rootfs、内核、包源、在线更新通道**全部保持官方**。这是飞牛线的根本约束：
改 rootfs 就等于自己造一个不能 OTA 的发行版。

> 与 `lyw-os`（iNextOS 六板）的关系：**只共享板级事实，不共享 DTB 字符串、不共享内核**。
> iNextOS 用 `linux-rk35xx-vendor` 6.1，飞牛用 `unifreq/linux-6.18.y`；
> 同一块板的 iommu compatible 在两棵树里都不叫同一个名字，互抄必翻车。

## 板清单

| 板 | SoC | DTB | 载荷窗口 | 成熟度 | 特有件 |
|---|---|---|---|---|---|
| `dc-a588` | RK3588 | `rk3588-dc-a588.dtb` | 16MiB | **基线（范式）** | MAC 派生服务、NPU 钉核 |
| `ai-733` | RK3588 | `rk3588-ai-733.dtb` | 16MiB | 标准 | MCU 关机 hook（点关机变重启的正解）、换盘身份 |
| `hinlink-h88k` | RK3588 | `rk3588-hlink-h88k.dtb` | 32MiB | 标准 | 官方 T6 同形态（三核聚合 + MMU 合 bank） |
| `kickpi-k1` | RK3568B2 | `rk3568-kickpi-k1.dtb` | 32MiB | 标准 | 树外模块 maxio/WiFi/BT + OTA 自愈 |
| `lyt-t68m` | RK3568 | `rk3568-lyt-t68m.dtb` | 32MiB | 标准（已对齐源码 DTS） | 硬件看门狗保命件 |
| `g68-plus` | RK3568 | `rk3568-nsy-g68-plus.dtb` | 32MiB | 标准 | NVMe/PCIe 引导配置 |
| `lubancat-4-v1` | RK3588S | `rk3588s-lubancat-4-v1.dtb` | 16MiB | 标准 | 主线 U-Boot 内存布局 |

## 目录

```
boards/<id>/
  board.toml          # 唯一真源：身份 / DTB / 内核树 / 载荷 / env / mask / 注入件 / 判据
  dts/                # 板级 DTS + 板级 dtsi（编译时铺进内核树）
  assets/             # board.json、服务单元、板级脚本（装配时注入）
  refs/               # 厂商真件 / 官方参照 DTB（只做对照，不参与装配）
  gates/
    dts-gate.sh       # DTB 判据**唯一入口**（标准槽位；板内可再拆 dts-*.sh）
    static.sh         # 板级静态判据（[gates].repo 声明后才跑）
    ...               # 板级追加判据（镜像侧追加用 [gates].image_extra）
  hooks/              # 本板独有逻辑（有条件分支的才放这里，且必须被 [hooks] 声明）
  patches/            # 对源件的一次性改造（**不参与装配**，产物已落到 dts/）
  docs/               # README.md（板级索引，固定名）+ 配方与排障
  uboot/              # 源码配置：defconfig.fragment / uboot.fragment / README.md / SHA256SUMS（零二进制）
common/
  board.py            # 契约读取/校验（唯一入口）
  build-dtb.sh        # 飞牛内核树编 DTB
  build-uboot.sh      # 标准 A：仓内自建 U-Boot（主线 v2026.04 + rkbin + binman）
  assemble.sh         # 三件替换装配主流程
  image-gate.sh       # 镜像层独立复核（不信任装配的声称）
  fetch-base.sh       # 基镜像（fnnas-base-images 产线发布件）
  payload-inject.py   # 载荷窗口注入（长度/尺寸/魔数三重硬约束）
  env-edit.py         # 引导 env 的 read-modify-write（唯一实现）
  p1-contract.sh      # 反查 boot.scr 真契约，与 [env] 双向自证（所有板共用，装配阶段无条件跑）
  rootfs-ops.py       # mask / 注入 / enable / fstab 锚定（唯一实现）
  identity.sh         # 换盘身份（fs UUID + PARTUUID + boot.scr CRC 重签）
  manifest.py         # 装配清单（门禁对照用）
  gpt-fix.py          # GPT 校验/修复/换 PARTUUID
  repo-static.sh      # 仓内静态材料门禁（所有板共用：eMMC 劫持/extlinux/整链大件/固定 /tmp）
  fix-rknn-core.sh    # NPU 钉核（所有 RK3588 板共用；差异只在 board.json 的 npu[0].core_mask）
  rknn-core-gate.py   # NPU 钉核判据：契约 core_mask 必须与 DTB 核形态一致
  lib/need-root.sh    # 需要 root 的脚本统一入口（自己 exec sudo 重启，不指望调用方记得）
tools/                # 契约门禁、工作流生成、分片策划、编排推演、链接审计、提权入口检查
  framework-lint.py   # 标准板骨架判据（六条：目录/DTB入口/说明件/事实表/内核口径/载荷标准）
  flow-lint.py        # 标准适配流程合规判据（refs 真值/文档/配方/判据自测/工作流，全板一视同仁）
  new-board.py        # 新增板一键脚手架（collect/init/check：取证+骨架+对照表+门禁）
  uboot-lint.py       # 标准 A：自建 U-Boot 契约/版本/零预构建件门禁
  dts-source-lint.py  # 标准 B：DTS 必须 include 内核 SoC dtsi，禁止 dump
  dts-coverage.py     # 标准 B：全量节点/加速器/外设覆盖门禁（驱动/静态自测）
  doc-path-lint.py    # 文档点名的仓内件必须真在（整合漏搬的机器判据）
  offline-read/       # Windows 免驱离线读盘（ext4/btrfs 取证）
templates/            # 每板工作流模板（生成物）
docs/框架标准.md     # **标准骨架**：三件替换 / 七件套 / 字段表 / 门禁三层 / 统一加板流程
docs/标准适配流程.md # **唯一标准适配流程** F1–F8（全部现有板 + 新增板强制遵循）
docs/从原厂固件到板级适配.md # 流程详细操作手册（含"只有原厂系统"采集/取证/写 DTS/验收）
docs/新板适配清单.md # F1–F8 逐项打勾清单
docs/迁移对照.md      # 旧仓 → 本仓逐项对照（含「刻意没搬」的理由）
docs/pitfalls/        # 统一坑库（飞牛线）
```

## 板级契约（`board.toml`）要点

```toml
[dtb]    name / dts                    # 产物名与源；name 不许带路径（内核 Makefile 按裸名登记）
[kernel] repo / ref                    # 必须飞牛树；ref 可写 commit
[payload] build="uboot" + offset/window/require_magic
[uboot]  source/tag/rkbin/defconfig/defconfig_fragment/dtb/uboot_fragment   # 仓内自建
[env]    files / kernel_name / unset   # 底稿取镜像自带；fdtfile 由 [dtb].name 推导，契约里禁写
[assemble] mask / must_not_mask        # 必须显式给「绝不能 mask」清单（风扇/网络）
[[inject]] src → dst (mode)            # 板级件注入
[[enable]] unit + wants                # 开机自启（链到单元真实路径，不是硬写 /usr/lib）
[hooks]  pre_build / payload_post / p1 / rootfs / post
[gates]  dts / image_extra
```

`common/board.py verify` 会把「缺 [uboot] 字段 / 残留旧预构建载荷字段 / offset≠17408 /
契约里写死 fdtfile / 缺 must_not_mask / 没有 DTS 判据」逐条判红，并有 17 个负例自测。

## 标准范式（七板统一，十条）

这十条是「什么样的适配才算合规」的判据；**每条都有机器门禁**，不是口号：

| # | 标准 | 谁判 |
|---|---|---|
| S1 | U-Boot 仓内自建（主线 v2026.04 + rkbin + binman），放 `uboot/` 读 `build/uboot/<id>/`，从 `17408` 写，不碰母本 GPT | `uboot-lint.py` + `board.py` + `image-gate.sh`③ |
| S2 | env 用 read-modify-write：底稿取镜像自带，只改 `fdtfile`/`kernelfile`；**且必须与 boot.scr 真契约一致** | `env-edit.py` + `board.py`（禁写 fdtfile/kernelfile）+ `p1-contract.sh`（反向查脚本读哪份 env） |
| S3 | rootfs 只 mask/注入/enable/fstab，**不换内核、不换包源** | `rootfs-ops.py` + `image-gate.sh`⑤ |
| S4 | 板级事实只在 `board.toml`；有判断的逻辑只在 `hooks/` 且被 `[hooks]` 声明 | `contract-gate.py`（共享层禁按板名分支）+ `board.py`（钩子文件必须在） |
| S5 | DTB 判据接收 `$OUT/<dtb>`，不读仓内 `dist/`；同 SoC 有参照件就走 `[gates].parity` | `build-dtb.sh` + `board.py` |
| S6 | 板级 DTS 是**源码形态**（`#include` 内核 SoC dtsi + 只写差异），禁止 dump 平铺 | `dts-source-lint.py` + `[gates].parity` + 各板媒体判据 |
| S7 | 仓位不留整链材料（`idbloader`/`u-boot.itb`/`extlinux.conf`） | `common/repo-static.sh` |
| S8 | `board.json` 单一来源 + 判据（`model`/`led`/`fan`/`npu`） | `board-json-check.py` |
| S9 | NPU 钉核只有一份实现，板级差异只是 `[rknn].core_mask`，且必须与 DTB 核形态一致 | `rknn-core-gate.py` + `fix-rknn-core.sh` |
| S10 | 板级 DTS 必须**全量覆盖**飞牛内核树基线节点与功能（GPU/NPU/VPU/RGA/MPP-SRV/JPEG/AV1/crypto + 电源/LED/PWM/USB/HDMI/音频/时钟/存储/网络/温控） | `dts-coverage.py`（构建期强制） |

**当前七板全部为标准板**：不再有 legacy 例外；如确有临时偏离必须挂 `legacy` + 清单，否则判红。

## 加一块新板（统一流程，源码 DTS + 仓内自建 U-Boot）

**唯一标准流程见 [`docs/标准适配流程.md`](docs/标准适配流程.md)（F1–F8），
逐项打勾表见 [`docs/新板适配清单.md`](docs/新板适配清单.md)，详细操作见
[`docs/从原厂固件到板级适配.md`](docs/从原厂固件到板级适配.md)。**

一条命令生成合规骨架（目录 / refs 取证 / DTS 骨架 / `board.toml` / `gates` / U-Boot 片段 /
工作流登记）并跑静态门禁：

```bash
python3 tools/new-board.py init <id> --soc rk3588 --name "<板名>" \
    --dtb <原厂或官方真值.dtb>            # 或 --image <原厂固件.img/.img.gz> 自动提取
python3 tools/new-board.py check <id> --kernel-tree /path/to/linux-6.18.y   # 现编 + 动态覆盖
bash tools/verify-all.sh
```

原厂系统上还没有真值 DTB 时，先用 `python3 tools/new-board.py collect` 生成只读采集脚本。
手工步骤与字段表见 [`docs/框架标准.md`](docs/框架标准.md) §4；逻辑都在 `common/` 与钩子槽位里，
**不需要读任何别的板的脚本找逻辑**。`tools/flow-lint.py` 会强制检查流程产物是否齐备。

## CI

| 入口 | 触发 | 干什么 |
|---|---|---|
| `飞牛 · 全部板子（按改动分片）` | push / 每周定时 / 手动多选 | gate → 按改动分片的 DTB 矩阵 + U-Boot 矩阵 → （仅手动）镜像矩阵 |
| `飞牛 · <板名>` ×7 | 仅手动，板写死 | gate → DTB + U-Boot → 镜像 + 镜像自证 |

- **push 只跑改动涉及的板**；改 `common/`/`tools/`/`templates/`/`.github/` 才全量；
- **`gate` 的 checkout 固定 `fetch-depth: 0`** —— 分片靠 `git diff`，浅克隆会让它静默变成 0 板；
- **并发组按板**（`dtb-<board>` / `image-<board>`），单板 dispatch 不会互相顶掉。

## 门禁（四层，缺一层就静默）

| 层 | 工具 | 拦什么 |
|---|---|---|
| 契约 | `common/board.py verify` + `tools/contract-gate.py` | 字段缺失/走样、工作流孤儿、共享层按板名分支、legacy 板没写偏离清单 |
| 仓位 | `common/repo-static.sh` + `boards/<id>/gates/repo-static.sh` | eMMC 劫持路径、厂商 PARTUUID、extlinux 残留、整链大件、固定 `/tmp` 名 |
| DTB | `common/build-dtb.sh` + `boards/*/gates/` | SoC 级串不对、节点缺失、panfrost/panthor 抢绑、/chosen 带 bootargs |
| 引导 | `common/p1-contract.sh` | boot.scr 要读的 env 缺失、我们写的 env 全都不生效、生效那份的 `fdtfile` 指向别的 DTB、内核名与脚本口径分叉、按 `$soc` 分支却没给 `soc=`（串口哑掉） |
| 镜像 | `common/image-gate.sh` | GPT、载荷窗口逐字节、三件落盘、mask 双形态、注入件 sha/mode、fstab 锚定 |
| 提权 | `common/lib/need-root.sh` + `tools/root-entry-lint.py` | 用到 losetup/mount 的脚本没自备提权（CI 上多板同红那种）；`--selftest` 排在提权之后（自测从此要 sudo） |
| 编排 | `tools/plan-boards.py` + `tools/workflow-plan-lint.py` | 依赖 skipped 连带假绿、浅克隆分片失效、生成物漂移 |

每道门禁都自带负例自测（`--selftest`）：**判据不能红，就等于没查**。

## 本地自检

```bash
bash tools/verify-all.sh            # 离线全绿（不需要 root、不需要内核树）
bash common/build-dtb.sh ai-733     # 需要网络 + dtc（Linux）
bash common/build-uboot.sh ai-733    # 需要网络 + aarch64 交叉编译器（Linux）
bash common/assemble.sh ai-733      # 需要 root（losetup/mount）
bash common/image-gate.sh ai-733 out/ai-733/<img>
```

实机验收记录见各板 `docs/README.md`（配方与排障在 `docs/`，含串口判据与急救路径；标注为历史存档的文档仅作取证参考）。

坑库：[`docs/pitfalls/`](docs/pitfalls/README.md) —— 每条都必须能落到一条会红的判据上
（"跳过 ≠ 通过"、"误报 = 等于没有"、"钉错 core_mask 不报错只超时"）。

## 与旧仓的对应关系

见 [`docs/迁移对照.md`](docs/迁移对照.md)。**旧仓可以删了**：载荷已进 `boards/<id>/uboot/`、
实机配方已进各板 `docs/`、文档点名件由 `tools/doc-path-lint.py` 逐条核对（331 处）。
删库前的三条硬门与「迁了什么/刻意没搬什么」都在那份文档里。
