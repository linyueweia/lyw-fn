# 03 systemd / mask：查不到就"不动"，是最贵的静默

## 形态一：裸服务名 stat 不到 → 静默跳过

契约写的是人话：`mask = ["nut-monitor", "exim4"]`，
文件系统里叫 `nut-monitor.service`、`/etc/init.d/exim4`。
按原样 `stat` 找不到 → 逻辑走"不在镜像里（跳过）"分支 → **等于没 mask**。

现场表现不是报错，是每次开机 `exim4.service` failed（TLS 证书报错），
日志里看不到"你没 mask 它"。

正确做法：按 systemd 的解析规则补后缀，并同时看 SysV：

```python
UNIT_SUFFIXES = (".service", ".socket", ".timer", ".mount", ".target", ".path", ...)
def canon(u): return u if u.endswith(UNIT_SUFFIXES) else u + ".service"
```

`mask` 写链的名字也必须是**完整单元名**（`exim4 → exim4.service`），
否则 systemd 不认这条 mask。

## 形态二：masked 之后 SysV 脚本仍被算「存在」

已写 `etc/systemd/system/exim4.service → /dev/null`，
但 `unit_files()` 还会看到 `/etc/init.d/exim4` → 判成"原生存在"
→ 重复 mask 时把已 masked 的服务当成新出现的服务，自证永远过不了。

systemd 的实际语义：看到 `…/<x>.service → /dev/null` 就不会再让
`systemd-sysv-generator` 现场生成同名单元。所以 `unit_files()` 必须先判 mask 链存在 → 返回空。

> 这条在 Windows 上看不出来（建不了 symlink，用例被跳过），Linux 一跑就红
> —— 见 [01](01-判据自己失效.md)。

## 形态三：enable 链到"以为的"目录

fnOS 把部分单元放在 `/etc/systemd/system`，一律链 `/usr/lib/systemd/system/...`
会得到一条指向不存在文件的死链 → 开机照样不启动（AI733 踩过）。
`rootfs-ops.py enable` 现在遍历三处路径，链到**单元真实所在目录**，
`assert` 里再反查一次"链的目标存在不存在"。

## 形态四：顺手把有用的服务也关了

`must_not_mask` 是**负向断言**：mask 完之后还要回头看它没被 mask。
H88K/T68M 都踩过阴影（把 `pwm-fancontrol` 一起 mask → 风扇彻底不转）。
契约里 `[assemble].must_not_mask` 必填，缺了 `board.py` 直接判红。

## 判据

- `rootfs-ops.py`：`mask` 双形态（unit 三路径 + SysV）命中才写链；`assert` 检查
  mask 结果、`must_not_mask`、注入件 sha/权限、enable 链与死链；
- `image-gate.sh` ⑤：挂镜像独立复核同一组事实（不信任装配的声称）。
