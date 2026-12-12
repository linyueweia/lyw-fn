# 04 DTS / NPU：两种"不报错的错"

飞牛线上最贵的错都不是"编不过"，而是**编得过、跑起来怪**。

## ① 面板 LED 常亮不闪

出厂 dump 的 `gpio-leds/led-green` 是 `linux,default-trigger = "default-on"`：
灯亮着，但不闪。用户第一反应是"系统卡了"，实际系统好得很。

### 第一层：把 `default-on` 改成 `timer`（2026-12-12 上午，**只修了一半**）

### 第二层：DTB 写了 `timer`，灯照样常亮（同日晚实机二验）

> 本文档早先在这里写着"`timer`：内核默认 500ms 亮 / 500ms 灭"。**这句话是错的**，
> 而且正是因为信了它，第一版改完 DTB 就收工了。

事实：`timer` 触发器的 `blink_delay_on/off` **没有 DT 绑定**，内核注册 LED 时两者都是 0，
而核心逻辑对 0/0 的处理是 **solid-on（常亮）**，不是"闪"：

| DTB 里写的 | 触发器 | delay | 实机表现 |
|---|---|---|---|
| `default-on`（原厂） | 无 | — | 常亮 |
| `timer` | timer | 0 / 0 | **常亮（和没改一样）** |
| `timer` + 用户态写 500/500 | timer | 500 / 500 | 闪 |
| `heartbeat` | heartbeat | 无参 | 会跳，但按负载跳，空载几乎看不出 |

所以"闪"是一个**动作**，不是一条声明：必须有人去 sysfs 写 delay。
修法是 `common/led-blink.{sh,service}` —— 开机读 `board.json` 的 `led[]`
（`sysfs` / `trigger` / `delay_on` / `delay_off`）写进 `/sys/class/leds/<sysfs>/`，
写完**回读** trigger 与 delay，不符退 1（`systemctl --failed` 里看得见）。
写不进时兜底 timer → heartbeat → 报错。

运行时可先验证（不用重刷）：

```bash
echo timer > /sys/class/leds/<label>/trigger
echo 500   > /sys/class/leds/<label>/delay_on
echo 500   > /sys/class/leds/<label>/delay_off    # ← 灯从这里开始闪
```

### 第三层：**触发器是模块**，开机没有人加载它（同日晚 TF 实机三验）

`led-blink` 装好、服务 `enabled`+`active`、日志还写着 `✓` —— 灯却只是"偶尔短闪"。
`journalctl` 里它走的是兜底：

```
· LIGHT_BOARD_BLUE: 内核没有 timer 触发器（可用: none … heartbeat …）→ 退 heartbeat
```

本仓内核 `CONFIG_LEDS_TRIGGER_TIMER=m`（模块），而 `gpio-leds` 探针比**任何**用户态都早：
DTB 的 `default-trigger = "timer"` 在模块还没加载时求值 → 找不到触发器 → **静默失效**，
`trigger` 停在 `none`。等我们的单元跑起来，列表里依然没有 `timer` → 按设计退 `heartbeat`。
heartbeat 空载时短闪长灭，人眼看上去就是"还没修好"。

### 第四层：这盏灯**本来就该由飞牛自己管**（同日夜，最终解）

继续挖才发现：飞牛自带 `led-set.service` → `/usr/trim/bin/system_setled.sh`，
**它也读 `/boot/board.json` 的 `led[]`**，也支持 `timer`。我们一直在重复造轮子，
而且造出来的那份和它对不上：

```bash
delayon=$(jq -r ".led[$i].delayon // empty" "$BOARD_JSON")    # 飞牛取的是 delayon
delayoff=$(jq -r ".led[$i].delayoff // empty" "$BOARD_JSON")  # 我们写的是 delay_on
```

写成 `delay_on/off` 时 `jq` 取到空串 → `[ -n "$delayon" ]` 不成立 → **一个 delay 都不写**
→ 0/0 常亮，而日志照样打 `configured successfully`。这是"错的字段名 + 成功日志"的组合，
比报错难查得多。

它还有一条硬判断：

```bash
echo "$trigger" > .../trigger 2>/dev/null
[ $ret != 0 ] && { echo "Warning: Skipping trigger '$trigger' ... due to missing kernel module"; return 1; }
```

即：**模块不在位时它整条跳过**（服务状态仍是成功）。这就是 r40 的实际状态。

于是最终形态不是"我们写得更好"，而是**把控制权还回去，只补它缺的两样**：

| 件 | 作用 |
|---|---|
| `board.json` 的 `led[]` 用 `delayon` / `delayoff`（+ `default: 1`） | 飞牛按它设置 |
| **`common/ledconf.py`**（构建期按 `led[].trigger` 自动生成） | 落 `/etc/modules-load.d/fnos-ledtrig.conf` + `led-set.service.d/` 的 `After=systemd-modules-load.service`（模块先就位、顺序钉死；上游两者都只是 sysinit 的 Wants，没有 ordering） |
| ~~`common/led-blink.{sh,service}`~~ | **已删除**：一个节点不要两个负责点 |

> `ledconf.py` 由**声明**驱动：`timer`/`oneshot`/`netdev` 等模块触发器才生成，
> `heartbeat`/`default-on`/`disk-activity` 等内建的一件不生成。所以这是共享层能力，
> 不是 ai-733 的板级件 —— 新板只要 board.json 写模块类 trigger 就自动适配。

开机实测（TF 上真重启，`journalctl` 摘录）：

```
[    3.456301] systemd-modules-load: Inserted module 'ledtrig_timer'
20:27:40     Starting led-set.service
20:27:42     LED 'WORK-LED' configured successfully      ← 无 Warning
trigger=timer  delay_on=200  delay_off=200               ← 开机即生效
采样 0111100001110000…                                   ← 4亮4灭, 0.4s 一周期
```

运行时可先单独验（不用刷机）：

```bash
cat /sys/class/leds/<label>/trigger          # 方括号里应是 timer
cat /sys/class/leds/<label>/delay_on         # 应等于 board.json 的 delayon
sudo systemctl restart led-set.service       # 日志应 configured successfully 且无 Warning
```

`<label>` 是 DTS 里的 `label`（本例 `LIGHT_BOARD_BLUE`），也是 `board.json` `led[].sysfs`。

**判据（三条，缺一条就回到"全绿但灯不闪"）**：

1. `boards/ai-733/gates/dts-gate.sh`：产物 DTB 的 trigger ∈ {timer, heartbeat}；
   `refs/` 下的原厂真件不要求（它本来就该是 `default-on`）—— 同一份判据按 profile 切换；
2. `common/board-json-check.py`：`trigger = timer` 时 `delayon/delayoff` 必须为正，
   **出现 `delay_on`/`delay_off` 键直接判红**（飞牛读不到），自测 4 例
   （带 delayon 绿 / 不带红 / 写成 delay_on 红 / heartbeat 绿）；
3. `common/image-gate.sh`：两个 conf 与 enable 符号链接按通用注入判据核 sha 与权限。

> 前两条在**读我们自己的声明**（DTB 文本、JSON 字段），第三条才碰到"件真的在镜像里"。
> 灯的物理状态没有任何离线判据能看 —— 所以第 1、2 条必须把"声明不成立"变成红，
> 让机器至少能拦住"写了但不成立"这一类。详见 [10](10-声明得对不等于机器上真发生.md)。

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
