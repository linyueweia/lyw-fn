# AI733（RK3588）板级说明

## 板级事实

| 项 | 值 |
|---|---|
| SoC | RK3588 |
| DTB | `rk3588-ai-733.dtb`（飞牛树 `unifreq/linux-6.18.y` 现编） |
| 载荷窗口 | 16 MiB（`[17408, 17408+16MiB)`，标准 A 自建 `u-boot-rockchip.bin` 注入） |
| 成熟度 | 标准 |
| 特有件 | MCU 关机 hook（"点关机变重启"的正解）、换盘身份（`[identity]` renew PARTUUID/fs UUID）、ES8388 模拟音频（`analog-sound` / es8328） |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/rk3588-ai-733.dts` | 板级 DTS 源（与"能启动"树节点级一致；另按原厂/armbian 真值补回 ES8388 模拟音频：i2c7@11 + simple-audio-card，门禁按 board profile 断言） |
| `assets/` | `board.json`、`ai733-mcu-poweroff`（关机断电 hook） |
| `gates/dts-gate.sh` | DTB 硬门禁（唯一入口） |
| `gates/hardware-truth-gate.py` | 双真值判据（armbian 提取件 + 已能启动的第三方 fnOS 树） |
| `gates/uboot-payload-gate.py` | 历史载荷切片门禁（标准 A 后不再参与装配/镜像流程，仅作取证留档） |
| `refs/` | 三份 DTS/DTB 参照（armbian / fnOS 硬件真值 / vendor）+ `fnos-boot/` 引导真件 |
| `uboot/` | 标准 A 自建 U-Boot 配置（`defconfig.fragment` + `uboot.fragment` + README/SHA256SUMS，零二进制） |
| `docs/AI733-fnOS-配方.md` | 实机配方 |

## 与标准骨架的差异

| 差异 | 说明 |
|---|---|
| `[identity]` / `[env].identity_set` / `[env].kernel_name` 只在本板出现 | 换盘身份是**本板先做出来**的能力（两个同 UUID 系统会互相抢盘）。其余六块板没有这项需求，属于事实差异，不是骨架偏离；将来谁需要，照本板写法加即可 |
