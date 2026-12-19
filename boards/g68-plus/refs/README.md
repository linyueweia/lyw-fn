# G68 Plus 真值参照件（只做对照，不参与装配）

| 件 | 来源 | 用途 |
|---|---|---|
| `rk3568-nsy-g68-plus.dts.factory-spi` | 原厂 SPI 备份 @0x300800 的 DTB 反编译（734 节点提取件，来自 lyw-os 同板真值） | 交叉复核板级硬件事实：双 RGMII 网口 / RTL8367S / MT7916 PCIe / 灯 / 串口 |
| `rk3568-nsy-g68-plus.dtb.fnos-ref` | 第三方 G68 飞牛固件 `fnos_Mainland-PE_arm_1.1.31_nsy-g68-plus_1353.img` 的 BOOT:/dtb/rockchip/ 提取件（129207 B，sha256 见 SHA256SUMS） | 验证"能启动的飞牛 DTB"与本仓板级事实一致；**仅参照，不整棵抄** |

指纹见同目录 `SHA256SUMS`。

## 边界

- 板级 DTS 源（`dts/rk3568-nsy-g68-plus.dts`）取自飞牛 6.18 内核树自带同板 DTS，不是这两份参照件的拷贝；
- 第三方镜像是别人个人适配的成品，这里只用它做"能启动真值"的旁证（标准 A 之后不再作为载荷来源），
  其 DTS/rootfs/脚本一概不引入本仓；
- 同一块板在 `lyw-os`（iNextOS 6.1）与 `lyw-fn`（飞牛 6.18）的 DTS 字符串不同，
  只共享板级硬件事实，绝不互抄 compatible/iommu/驱动串。
