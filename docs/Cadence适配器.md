# Cadence 适配器（OrCAD Capture / Allegro）

本适配器把 LCSC3D 已有的中间层（`eda_ir`）落到 Cadence 两套文件上，数据来源、
坐标约定、错误策略与 AD / KiCad 目标完全一致，不重新解析 EasyEDA 字符串。

## 数据流

```
官方库 JSON → easyeda_import.parse_component() → eda_ir.Component
            → eda_targets.CADENCE.require()（能力检查）
            → eda/cadence_target.build_library() → Artifact 列表
```

- 符号：`eda_ir` → `eda/cadence/mapping.symbol()` → `writer_olb` 生成 Capture
  Library XML → 调用本机 SPB 的 `XMATIC_XML2OLB` 编译成 **`.olb`**（真文件，
  不是脚本）。
- 封装：`eda_ir` → `mapping.footprint()` → `writer_skill.generate_il()` →
  **`.il`**（Allegro SKILL 脚本，在 Allegro 里 `load` 一次生成 `.dra/.psm`）。

## 命令行

```bat
cd app
python cadence_cli.py --part C8734 --data tests\fixtures\C8734.json --out ..\out\cadence
```

批量出封装三件套用 `cadence_batch.py`，完整示例见 `docs/Cadence-快速上手.md`。

参数：`--lib` 库名（默认 `LCSC3D_Cadence`）、`--symbol-only`、`--footprint-only`。
退出码 0 表示至少产出一个文件且无错误。

## 实测结果（2026-12-14，本机 17.4）

| 器件 | 封装 | 符号 | 封装脚本 |
| --- | --- | --- | --- |
| C8734 STM32F103C8T6 | LQFP-48 | `LCSC3D_Cadence.olb` 10,240 B / 48 pin | 11,041 B / 48 个 `axlDBCreatePin` |
| C2040 RP2040 | LQFN-56 + EP | 11,264 B | 13,088 B |
| C20197 排阻 | 0603-8P | 7,168 B | 3,231 B |
| C163691 功率电感 | SMDRS1275 | 7,168 B | 1,783 B |

`.olb` 均通过回读校验：器件名、引脚数、`SymbolBBox` 与本体矩形重合。

## 关键约定

- **`SymbolBBox` 必须等于本体矩形**，不能把引脚台阶算进去。Capture 用这个包围盒
  判断引脚名摆在本体内侧还是外侧；撑大后右侧引脚名会被画到本体外面，看起来像
  「名字和编号反了」。`writer_olb.write_olb_xml(..., bbox_pins=False)` 是默认值。
- 坐标统一毫米、Y 向上；`writer_olb` 内部再换算成 Capture 的 0.254 mm 单位。
- 引脚编号用字符串原样保留；电气类型按 `eda_ir.Pin.electrical` 映射到 Capture
  的 1–9，未知值退 Passive。

## 首版边界（会被跳过并写入 warning，不静默丢失）

| 项 | 处理 |
| --- | --- |
| 多单元符号 | 明确报错，不拆成多个器件 |
| 符号折线/多边形 | 写成 `<Polyline>/<Polygon>`（含顶点），已通过反导计数验证 |
| 符号曲线（SVG 贝塞尔/弧） | 按 0.00127 mm 弦误差打散成折线，再走 `<Polyline>` |
| 丝印折线/多边形 | 导出为 `axlDBCreateLine` |
| 丝印圆弧（SVG 贝塞尔/弧） | 同样打散成折线，`axlDBCreateLine` 逐段画出 |
| 丝印圆/椭圆 | 用 32 段闭合折线近似 |
| 八角焊盘 | 按矩形导出 |
| 封装过孔 | 不导出 |
| 3D 模型 | 不支持（`model_placement=False`） |
| 非顶层焊盘 | 不导出 |

## GUI 接线（已完成）

目标下拉里多了 `Cadence Allegro`，选中后显示「符号库 .olb / 封装 .il / Lib 库名」，
输出目录沿用顶部的保存目录；选项写进 `Options.cadence_library_name` 并随设置持久化
（`cadence_symbol`、`cadence_footprint`、`cadence_library_name`）。Cadence 目标下
合并/追加、封装工程导入都不出现，`library_mode()` 固定返回 `individual`。
落盘由 `eda/cadence_export.py:export_batch` 负责：符号整批一个 `.olb`，封装每器件
一个 `库名/封装名.il`。

仍未接：`ui/export_targets.py` 的「追加 · 已有库与 PCB 工程」对话框（Cadence 首版
没有追加语义，选中 Cadence 时不会打开它）。
