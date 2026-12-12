# 04 DTS / NPU：两种"不报错的错"

飞牛线上最贵的错都不是"编不过"，而是**编得过、跑起来怪**。

## ① 面板 LED 常亮不闪

出厂 dump 的 `gpio-leds/led-green` 是 `linux,default-trigger = "default-on"`：
灯亮着，但不闪。用户第一反应是"系统卡了"，实际系统好得很。

修法（任选，都不改硬件）：

| 目标 | trigger | 备注 |
|---|---|---|
| 稳定可见的闪 | `timer` | 内核默认 500ms 亮 / 500ms 灭；`delay_on/off` 可运行时调 |
| 随负载跳 | `heartbeat` | 空载时几乎看不出在闪（别用它做"系统还活着"的指示） |

运行时可先验证（不用重刷）：

```bash
echo timer > /sys/class/leds/<label>/trigger
```

`<label>` 是 DTS 里的 `label`（本例 `LIGHT_BOARD_BLUE`），
也是 `board.json` `led[].sysfs` 要填的名字。

**判据**：`boards/ai-733/gates/dts-gate.sh` 对本仓产物要求 trigger ∈ {timer, heartbeat}；
`refs/` 下的原厂真件不要求（它本来就该是 `default-on`）—— 同一份判据按 profile 切换，
不是各写一套。

## ② NPU `core_mask` 钉错：静默超时死循环

`rknnlite` 上游默认 `NPU_CORE_AUTO`（源码注释原文 *"run on NPU core randomly"*），
驱动据此随机挑核。而 RK3588 的 NPU 在 DTB 里有两种形态：

- **三核聚合**（主节点 `reg` 三段 pc/cna/core + 三个中断，分核 `fdac`/`fdad` disabled）→ 三核都能用；
- **只启用 core0** → 只能单核。

钉错的两个方向都"不报错"：

| 错误 | 现场表现 |
|---|---|
| DTB 只有 core0，却钉 `ALL` | 挑到 core1/2 → 完成中断永不触发 → 等满 142s → RKNPU job timeout → soft reset 死循环，`trim.img2vec` 卡在 `rknpu_submit_ioctl`（连 stop 都停不掉） |
| 三核全开，却钉 `CORE_0` | 只跑单核，吞吐掉 ~22%（实测 9.41 → 7.32 inf/s） |

修法：DTB 一个字节不动，首启 oneshot 改用户态库的默认值
（`/vol1/@appcenter` 里 `rknnlite/api/rknn_lite.py`）。**幂等**、`/vol1` 没挂就立刻退出不轮询
（第一版 90 秒轮询把 `ai_manager` 一起堵了）。

**判据**：`common/rknn-core-gate.py` 把"契约声明钉几核"与"DTB 实际暴露几核"绑在一起判；
自测用 dtc 造三份最小 DTB（三核聚合 / 单核 / 三节点分开）打正负例。

## ③ 顺带：`&{/绝对路径}` 与 `;};`

dtc 反编译产物有两个文本特征，写文本门禁时必须容忍：

- `clocks = <&{/clock-controller@fdd20000} 0xbd>;` —— 绝对路径引用，
  里面的 `{}` **不是**作用域大括号；
- 行尾 `reg = <…>;};` —— 属性与收尾大括号同行。

不容忍的后果是"5 块板全红、而它们都能编过"，见 [01](01-判据自己失效.md)。
