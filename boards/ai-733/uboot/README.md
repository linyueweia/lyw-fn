# uboot/ — AI733（RK3588）u-boot 载荷

## ai733-fnos-loader.bin.gz

产地：`linyueweia/ai-ff` @`435d5bee1a2775ee30caa07d450ef3000ced26ab` 的 `uboot/ai733-fnos-loader.bin.gz`
（2026-12-12 搬进本仓；旧仓已于 2026-12-12 删库，装配只认仓内这份，零网络）。

- 内容：原厂 idbloader + `u-boot.itb` 拼接件，gzip 压缩
- gzip 文件 sha256 = `7025d3d6…`（契约 `[payload].sha256_source`）
- 解压后喂进镜像的字节 sha256 = `f5ef1b74…`（契约 `[payload].sha256`）
- 注入目标：官方 fnOS 基镜像 `[17408, 17408+16MiB)` —— 起点 = LBA34（GPT 分区项区结束）
- 能力核对（字符串在位）：`RKNS@0x8000`、`FIT@0x800000`
