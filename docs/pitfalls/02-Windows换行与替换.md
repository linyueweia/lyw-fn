# 02 Windows 换行：`\n` 匹配不到 CRLF，替换静默不生效

## 症状

改完文件、自检全绿、提交推送、CI 编出来的产物**还是旧行为**。

实例（2026-12-12，AI733 面板绿灯）：

```python
s.replace('''...gpios = <0x171 0x0e 0x00>;\n\t\tlinux,default-trigger = "default-on";''', ...)
```

本机工作副本是 CRLF，模式里写的是 `\n` → **匹配不到**；`str.replace` 找不到时
不报错、返回原串，脚本照样打印 `ok`。于是：

- `dts-lint` 绿（DTS 确实合法）；
- 契约/生成物/编排自检全绿（都没看这一行）；
- CI 编出来的 DTB 里 `linux,default-trigger` 仍是 `default-on`
  → 门禁 `✗ 面板绿灯 trigger=default-on（常亮不闪）` 才把这事抓住。

## 根因与做法

| 场景 | 做法 |
|---|---|
| 读改写文本 | `open(p, encoding='utf-8', newline='')` 读写，显式拼 `\r\n`／`\n` |
| 只要改一行 | 单行唯一匹配（先 `assert s.count(x) == 1`），改完 grep 复核 |
| 入库 | `.gitattributes` 强制 `* text=auto eol=lf`，脚本/配置一律 LF |

**为什么必须 LF**：`#!/usr/bin/env bash\r` 在 Linux 上是 `bad interpreter`，
表现为"本地跑得好、CI 一执行就报错"这种最难查的形态。
`/d/Hermes/...` 这类 git-bash 路径在 Windows 原生 python 里也不通用（`/tmp` 同理），
脚本里别混用。

## 判据

- 文本改写的脚本必须**改完读回来断言**（`env-edit.py` 就是这么写的：
  写完 `parse()` 再核对 fdtfile / kernelfile / 无 initrdfile）；
- 提交后 `git ls-files --eol | grep -v i/lf` 只允许出二进制件。
