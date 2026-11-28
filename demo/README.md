# Demo drawings

七套在 AutoCAD 2025 上生成的演示图纸，用来试工具，不用从空图开始：

| 文件 | 内容 |
|---|---|
| `dsh-demo-mech.dwg` | 机械：GB 图框 + 标题栏 + 零件视图与标注 |
| `dsh-demo-elec.dwg` | 电气：原理图符号（断路器/接触器/电机）+ 端口连线 |
| `dsh-demo-process.dwg` | 工艺：P&ID 设备（容器/泵/换热器/阀）+ 管线 |
| `dsh-demo-process-v2.dwg` | 工艺第二版：更完整的流程与标注 |
| `dsh-demo-table.dwg` | 真 `ACAD_TABLE`：BOM / 设备表 |
| `dsh-demo-xdata.dwg` | 符号带 XDATA 元数据，演示标签不会被邻近文字抢走 |
| `dsh-autocad-2025-demo.dwg` | 综合演示图 |

## 怎么用

```text
autocad_app action=open path=D:\tools\dsh-autocad-toolkit\demo\dsh-demo-process.dwg
autocad_recognize                       # 先看清结构：符号、标签、异常
autocad_sentry action=snapshot label=base
autocad_edit op=move handles=["..."] delta=[100,0]
autocad_sentry action=verdict label=base
```

> 这些图纸是演示用途，不是交付件；里面的标注/图层只用于说明能力，不代表规范样例。
> 打开前建议复制一份，工具会真实修改它们。
