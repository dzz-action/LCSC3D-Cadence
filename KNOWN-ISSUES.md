# 已知问题台账（Cadence / Allegro 分支）

本文件记录本分支（`LCSC3D-Cadence`）在把立创元件导出到 Cadence 时**已经确认或高度可疑**的缺陷，
用于定档和后续回档。基线版本 v2.5.1，验证环境 Cadence SPB 17.4 S039 + Windows 10/11 x64。

状态说明：`待修` / `已定位待复现` / `已接受` / `待验证`。

## 汇总

| 编号 | 严重度 | 问题 | 影响面 | 状态 |
| --- | --- | --- | --- | --- |
| CI-001 | P0 | 圆形焊盘被导出成方形焊盘（BGA/圆盘） | 封装侧全覆盖，BGA 类器件基本不可用 | 已修复（待真机复核） |
| CI-002 | P0 | 异形焊盘（多边形焊盘、带凸耳的散热盘）退化为矩形 | 封装侧，带异形 PAD 的器件 | 已定位待复现 |
| CI-003 | P1 | 八角焊盘按矩形导出 | 封装侧 | 已接受（有告警） |
| CI-004 | P1 | 封装内的过孔（Via）不导出 | 封装侧 | 待修 |
| CI-005 | P1 | 多 unit 符号的器件整颗拒绝导出 | 符号侧 | 已修复（v0.2） |
| CI-006 | P1 | 3D 模型只能手工在 Allegro 里关联 | 封装侧 | 待做 |
| CI-007 | P2 | 非顶层焊盘不导出 | 封装侧 | 已接受（有告警） |
| CI-008 | P2 | 引脚编号文字不做自动避让，长编号会压住焊盘/相邻引脚名 | 封装侧观感 | 已接受 |
| CI-009 | P2 | Capture → 网表 → Allegro 导入的端到端流程未跑通验证 | 全链路 | 待验证 |
| CI-010 | P1 | 只在 Cadence SPB 17.4 S039 上验证过，其它版本未测 | 全部 | 已知边界 |

---

## CI-001 圆形焊盘被导出成方形焊盘

**现象**：FPGA（BGA/圆形焊盘阵列）器件导出到 Cadence 后，所有焊盘是**正方形**，立创网页上是圆形。
AD 目标导出同一个器件形状正确，只有 Cadence 目标错。

**根因（代码路径已确认）**：

1. `app/lcsc3d/eda/cadence/mapping.py:36-41` 的 `PAD_SHAPES` 把 EasyEDA 的 `ellipse` 无条件映射成 `PadShape.ELLIPSE`，
   `oval` 映射成 `PadShape.OBLONG`，丢失了“圆”的语义。
2. `app/lcsc3d/eda/cadence/writer_skill.py:47-55` 的 padstack 图形判定只有三支：
   ```
   ROUND        -> CIRCLE
   w == h       -> SQUARE        # ← 圆焊盘被这里吃掉
   其它         -> RECTANGLE
   ```
   圆形焊盘在数据里是 `ellipse` 且 `w == h`，因此命中 `SQUARE` 分支，输出正方形。
3. 该判定存在的原因是 Allegro 侧的真实约束：`axlDBCreatePadStack` 对宽高相等的图形用 `RECTANGLE`
   会报 `(SPMHA1-102) Illegal figure size`（17.4 实测），所以等宽高一律走 `SQUARE`。
   修的时候不能简单回退这条约束，必须在 `mapping` 阶段先把“圆”判定出来。

**修复（已完成，两层都有问题）**：

1. `mapping.py`：`ellipse` / `oval` 且 `|w - h| < 1e-6` 时归一为 `PadShape.ROUND`，
   `writer_skill.py` 的 `ROUND -> CIRCLE` 分支即可出圆形 padstack。
2. `writer_skill.py`：**`CIRCLE` 的 `figureSize` 必须宽高都写**。原实现写 `0.5:0.0000`（依官方文档
   “圆只需给直径、另一个可为 0”），17.4 实测直接拒绝：

   ```
   *WARNING* (axlDBCreatePadStack): Figure CIRCLE and size (5000 0)
   ```

   `axlDBCreatePadStack` 返回 nil、`.pad` 不落盘、引脚引用不到 padstack —— 表现比“变方”更糟，是整个焊盘消失。
   探针实测：`0.5:0` 失败、`0:0.5` 失败、**`0.5:0.5` 成功**。现已改为写双值。
3. 顺带加了失败可见性：`axlDBCreatePadStack` 返回 nil 时 journal 里打 `WARN: padstack ... failed`，
   不再静默“成功”。

**验收证据**（合成封装 `CHK-RND`，0.5 mm 圆盘 + 0.5×0.3 椭圆，走 `allegro_batch.convert_one`）：

```
files: CHK-RND.dra, chk-rnd.psm, smd_c50x50.pad, smd_e50x30.pad
smd_c50x50.pad  → CIRCLE: True   RECTANGLE: False
smd_e50x30.pad  → CIRCLE: False  RECTANGLE: True
```

新增回归 `test_round_pad_normalised_from_ellipse`（锁住 IR 归一化 + `?figureSize 0.5000:0.5000`）。
真实 BGA 器件还需你自己再导一次确认。

**复现**：取任一 BGA 器件（圆形焊盘阵列）导出 `封装 .il` / `.dra`，在 Allegro 里看 pad 形状，或直接看 `.il` 里
`?figure 'SQUARE` 的条目。

**影响**：焊盘面积、阻焊开窗、钢网与视觉全部偏离；BGA 类器件当前不可用。

---

## CI-002 异形焊盘退化为矩形

**现象**：中心散热焊盘是“矩形 + 上下凸耳”这类异形（立创上 11 脚大焊盘可见），导出后变成一个纯矩形，
凸耳部分丢失。

**根因（代码路径已确认）**：

1. `mapping.py:187-190` 对 `polygon` 焊盘会收集轮廓点，放入 `CadencePad.points`，形状为 `PadShape.POLYGON`。
2. 但 `writer_skill.py` 的 `_pad_frame()` **完全没有使用 `pad.points`**：它只按 `w/h` 和 `shape` 出
   `CIRCLE` / `SQUARE` / `RECTANGLE` 三种 figure，`FIGURE` 表（`writer_skill.py:23-28`）里也没有 `POLYGON` 项。
3. 结果：多边形焊盘被当成同尺寸矩形画出来；如果多边形焊盘的 `size` 为空，还会退化成按另一轴向取值的矩形。

**修复方案**：Allegro 的多边形焊盘只能走 **shape symbol（`.ssm`）+ padstack 的 `?figure "ssm名"`**，
官方文档在 `axlDBCreatePadStack` 的 `figure` 参数里写明：

> For shape symbol use the name of the ssm (minus extension and path) to figure. … the symbol must
> be located through PADPATH. Also the `?figureSize` attribute must be the extents of the symbol or larger.

**2026-12-15 实测进展（卡在哪一步）**：

- `axlSetSymbolType "shape"` + `axlPathStart(整串点) → axlDBCreateShape(path t "ETCH/TOP")` +
  `axlCompileSymbol(?symbol "xxx" ?type "shape")` 这条路**可以无界面跑通**，确实落出一个 `.ssm`
  （约 10 KB）。要点：`axlPathStart` 必须传**整串点**，只传一个点会返回 nil，随后 `axlPathLine`
  拿到 nil 会让脚本报错、`axlShell "exit"` 执行不到，Allegro 就挂住（表现为 journal 0 字节）。
- 但把这个 `.ssm` 交给 `axlDBCreatePadStack(?figure "xxx")` 时被拒：

  ```
  ERROR(SPMHDB-273): Unable to load shape symbol chk_therm (Check PSMPATH setting for this symbol).
  *WARNING* (axlDBCreatePadStack): Illegal figure type or shape name "chk_therm"
  ```

  把同一个 `.ssm` 放进站点目录 `share\pcb\pcb_lib\symbols\`（必然在搜索路径里）仍然同样报错，
  说明**不是路径问题，是文件本身不被当成合法的 pad shape**：用 Package 模板 + `axlSetSymbolType`
  现场转出来的图纸，存成的 `.ssm` 内部类型恐怕仍是 package symbol。

**下一步（需要一次 GUI）**：用 Allegro 的 `File → New → Shape Symbol` 建一份**真正的 shape 类型
空白图纸**，存成 `templates/_shape_template.dra`。之后复用现有批处理套路：复制模板 → 清空 →
`axlDBCreateShape` 画多边形 → `axlCompileSymbol(?type "shape")` → padstack 用 `?figure "<ssm名>"`
引用，同时把工作目录加进 `PSMPATH`。

**复现**：取带异形散热焊盘的器件（如 VSON-10 的 `smd_p152x342`，1.52×3.42 带凸耳）导出封装，
对比立创网页上的焊盘轮廓。

**影响**：散热焊盘面积与形状失真，影响热设计与 DRC（可能与相邻焊盘间距判定不符）。

---

## CI-003 八角焊盘按矩形导出

`mapping.py:178-180`：`octagon` 直接降级为 `RECTANGLE`，并在转换告警里提示“八角焊盘按矩形导出”。
现状可接受（面积相近、视觉有差异），若后续要做可走多边形 padstack 同一条路径。

## CI-004 封装内的过孔不导出

`mapping.py:198-199`：`Via` 只写一条告警 `封装过孔未导出`。带散热过孔阵列的功率封装会缺失过孔。

## CI-005 多 unit 符号整颗拒绝导出（已修复）

**现象**：含多个 unit 的器件（FPGA 按 bank 拆成 4 个 unit、双运放等）导出时 `.olb` 直接失败，
日志是 `download.cadence_failed` + `"symbol_units": 4`，整包状态变"部分完成"，只有符号库缺，
封装和 STEP 正常。

**根因**：`mapping.py` 里有一条显式拦截（`code='cadence_multi_unit'`）。

**Capture 里的多 unit 到底长什么样**：查了 `Gate.olb`（581 个 Package）、`OPAmp.olb`（723 个）
的官方库，规律是——

* 一个器件 = 一个 `<Package>`，`Defn` 上 `isHomogeneous="0"`（单单元才是 `1`）；
* 每个 unit = 一个 `<LibPart>`，`CellName` = Package 名 + 字母（`MC10102` → `MC10102A/B/C/D`）；
* 每个 unit 自带 `NormalView`（自己的图形、引脚、`SymbolBBox`）和自己的 `PhysicalPart`
  （只映射本单元的引脚）。

`olb.xsd` 里没有任何 "unit / section / partition" 字段，所以这条结构只能从真实库里反推，
`XMATIC_OLB2XML` 是唯一的取证手段。

**改法**：`mapping.symbol()` 不再拒绝，逐个 unit 产出 IR 单元；`writer_olb._package()` 改成
一个 Package 挂 N 个 LibPart（名字加字母、`isHomogeneous=0`），用户属性只挂在第一个单元上。

**验收**：4 单元合成件 `CHK-MU4` 编译成 `.olb` 再反导出，回来是 1 个 Package / 4 个 LibPart A–D，
`isHomogeneous=0`，每单元引脚与 `PhysicalPart` 一一对应；真实器件 `C5373549`
（`PGL25G-6IMBG324`，BGA-324）出库后 4 单元共 324 脚（54/116/59/95），与封装脚数一致。

## CI-006 3D 模型只能手工关联

Cadence 侧 STEP 不是按文件名自动匹配，而是“映射记录挂在 symdef/compdef 上 + 相对路径 + 旋转/偏移”的显式结构
（入口 `Setup → Step Package Mapping...`，SKILL 侧对应 `axlStepSet`，路径由环境变量 `STEPPATH` 解析）。
因此目前只能在 Allegro 里逐个手工映射：打开 `.dra` → Step Package Mapping → Mode = Package → 选 STEP → Apply → 存盘。

计划：用 `axlStepSet` 批量灌映射，并做一个“STEP 尺寸 ↔ 焊盘包络”的自动校验（需要 OCC/FreeCAD 解析 STEP 真实包围盒）。

## CI-007 非顶层焊盘不导出

`mapping.py:184-186`：`layer not in ('top_copper', 'multi')` 的焊盘跳过并告警。

## CI-008 引脚编号文字不自动避让

引脚编号使用固定 textBlock 与 0 偏移，编号较长或引脚密集时会压到焊盘或相邻引脚名。已确认接受现状。

## CI-009 端到端未验证

符号（`.olb`）与封装（`.dra/.psm/.pad`）分别验证过，但
“Capture 里 Add Library → 放件 → 核对 `PCB Footprint` 属性 → 出网表 → Allegro 导入”这条完整链路尚未跑通。
封装的 `PCB Footprint` 属性名与 `allegro_name()` 生成名一致（点替换为 `P`），理论上可匹配，但缺实测记录。

## CI-010 版本适配范围只有 17.4

**支持范围**：Cadence SPB **17.4**，实测于 **17.4 S039**。

**未验证**：17.2、16.6、23.1。原因是两条链路都绑了具体版本：

- 符号：导出的 XML 是 **Capture Library XML 17.4** 格式，经 `<SPB>\tools\bin\tclsh.exe` 调用
  `XMATIC_XML2OLB` 编译。16.6 的 XML 结构与编译器不同，大概率直接编译失败。
- 封装：SKILL 用到 `axlOpenDesignForBatch`、`axlRenameDesign`、`axlCompileSymbol`、
  `axlDBCreatePadStack` 等接口，17.4 与更早版本的行为已有差异（例如 `axlDBCreatePadStack`
  的图形约束），未逐版本核对。

**安装路径**：默认 `C:\Cadence\SPB_17.4`，可用 `SPB_ROOT`（符号）、`CDSROOT` / `CDS_HOME`（封装）覆盖。

**补版本需要做的事**：找一个目标版本的安装，跑 `tests/check_cadence_compile.py` 与
`tests/test_cadence_target.py`，把差异记回本文件。