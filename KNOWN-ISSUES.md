# 已知问题台账（Cadence / Allegro 分支）

本文件记录本分支（`LCSC3D-Cadence`）在把立创元件导出到 Cadence 时**已经确认或高度可疑**的缺陷，
用于定档和后续回档。基线版本 v2.5.1，验证环境 Cadence SPB 17.4 S039 + Windows 10/11 x64。

状态说明：`待修` / `已定位待复现` / `已接受` / `待验证`。

## 汇总

| 编号 | 严重度 | 问题 | 影响面 | 状态 |
| --- | --- | --- | --- | --- |
| CI-001 | P0 | 圆形焊盘被导出成方形焊盘（BGA/圆盘） | 封装侧全覆盖，BGA 类器件基本不可用 | 已修复（待真机复核） |
| CI-002 | P0 | 异形焊盘（多边形焊盘、带凸耳的散热盘）退化为矩形 | 封装侧，带异形 PAD 的器件 | 已修复（v0.2） |
| CI-003 | P1 | 八角焊盘按矩形导出 | 封装侧 | 已接受（有告警） |
| CI-004 | P1 | 封装内的过孔（Via）不导出 | 封装侧 | 待修 |
| CI-005 | P1 | 多 unit 符号的器件整颗拒绝导出 | 符号侧 | 已修复（v0.2） |
| CI-006 | P1 | 3D 模型只能手工在 Allegro 里关联 | 封装侧 | 待做 |
| CI-007 | P2 | 非顶层焊盘不导出 | 封装侧 | 已接受（有告警） |
| CI-008 | P2 | 引脚编号文字不做自动避让，长编号会压住焊盘/相邻引脚名 | 封装侧观感 | 已接受 |
| CI-009 | P2 | Capture → 网表 → Allegro 导入的端到端流程未跑通验证 | 全链路 | 待验证 |
| CI-010 | P1 | 只在 Cadence SPB 17.4 S039 上验证过，其它版本未测 | 全部 | 已知边界 |
| CI-011 | P2 | 位号/器件名离本体 10 mm；小本体符号（三角形运放）引脚名互相叠字 | 符号侧观感 | 已修复（v0.2） |
| CI-012 | P3 | 大符号（FPGA 单 unit 155×150 mm）在符号编辑器里只显示右侧大部分 | 符号侧观感 | 已定性：窗口沿用上次缩放 130%，按 `O` 缩到 73% 即完整 |
| CI-013 | P1 | 封装焊盘没有阻焊/助焊开窗（SOLDERMASK_TOP / PASTEMASK_TOP 全是 None） | 封装侧 | 已修复（v0.2） |
| CI-014 | P0 | v2.6.0 早期 EXE 勾选直接编译只生成 `.il`，且失败原因不显示 | 便携程序封装编译 | 已修复（v2.6.0 替换构建） |

---

## CI-014 v2.6.0 早期 EXE 直接编译不生效（已修复，v2.6.0 替换构建）

**现象**：在早期打包的 v2.6.0 中勾选“直接出 `.dra/.psm/.pad`”，只得到 `.olb` 和 `.il`，没有三件套，也没有明确错误。

**根因**：`app/LCSC3D.spec` 未把 `lcsc3d/eda/cadence/templates/_pkg_template.dra` 与
`_shape_template.dra` 加入 EXE；Allegro 批处理因此缺少模板。另一个结果回填顺序问题导致编译错误在器件结果生成后才写入，界面表现为静默失败。

**修复**：打包配置纳入两个模板，`verify_bundle.py` 逐字节核对 EXE 内模板与源码；编译结束后统一回填全部错误；
`.dra/.psm/.pad/.ssm` 通过 `output_change` 写入，取消时恢复原文件并删除本次新增文件。

**验收**：`LCSC3D.exe --self-test-cadence <隔离目录>` 使用离线器件数据、真实界面选项和本机 Allegro，
验证普通封装及合成多边形焊盘的 `.olb/.il/.dra/.psm/.pad/.ssm` 全链路；模板缺失、编译失败或结果漏报均返回失败。
单元回归覆盖失败回显、打包声明和原文件回滚。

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

## CI-002 异形焊盘退化为矩形（已修复，v0.2）

**现象**：中心散热焊盘是“矩形 + 上下凸耳”这类异形（立创上 11 脚大焊盘可见），导出后变成一个纯矩形，
凸耳部分丢失。

**根因**：`mapping.py` 已经把轮廓点收进 `CadencePad.points`、形状标成 `PadShape.POLYGON`，但
`writer_skill._pad_frame()` 从来没用过 `pad.points`，只按 `w/h` 出 `CIRCLE`/`SQUARE`/`RECTANGLE`，
多边形于是被画成同尺寸矩形。

**修法（Allegro 只有这一条路）**：多边形焊盘必须走 **shape symbol（`.ssm`）+ padstack 的
`?figure "ssm名"`**。现在整条链路是：

1. `writer_skill.shape_symbols()` 把每个不同的多边形整理成 `(figure 名, 顶点, 外框)`；
   `_pad_frame()` 对有 figure 的 padstack 写 `?figure "fig_smd_p152x342"`，`?figureSize` 给外框。
2. `.il` 顶部多出一个 `cw_shapes()` 纯数据函数，顶点已换算成模板单位（mil）并**首尾闭合**。
3. `allegro_batch` 在同一个 Allegro 会话里先跑 **shape 阶段**：开 `_shape_template.dra`（GUI 建的
   真 Shape 图纸）→ 撑大图纸范围 → `axlPathStart` → `axlDBCreateShape` →
   `axlCompileSymbol(?type "shape")`，把 `fig_*.ssm` 编译到工作目录；再跑原来的封装阶段。
4. 会话开头 `axlSetVariable "psmpath"` 把工作目录追加进搜索路径，`.ssm` 才找得到。
5. 导出时 `.ssm` 与 `.dra/.psm/.pad` 一起落进库目录（用户后续在 Allegro 里打开时，只要库目录在
   `psmpath` 里就能解析到这些 shape）。

**踩过的坑（都是实测，别再走一遍）**：

- 用户 `pcbenv\env` 里写了 `set psmpath = C:/…/Mylib/LCSC3D`，**整体覆盖**了站点 `env` 的
  `. symbols …`，进程环境变量 `PSMPATH` 完全无效。必须在会话里 `axlSetVariable "psmpath"`。
- Shape 图纸默认范围很小，`axlDBCreateShape` 直接报 `(SPMHA1-68) Line segments are outside of the
  extents`、返回 nil。必须先 `axlDBChangeDesignExtents`（示例 `'((-1000 -1000) (1000 1000))`）。
- 轮廓不闭合 → 编译 `.ssm` 报 `(SPMHDB-190) SHAPE boundary is illegal` /
  `(SPMHA1-273) Shape intersects with itself`，padstack 随后 `SPMHDB-273`。
- `axlDesignType(nil)` 对**所有** `.dra` 都返回 `"SYMBOL"`（Shape 图纸也是）。只判这一条会让
  `cw_build` 在 Shape 图纸里跑起来，往 `PACKAGE GEOMETRY` 上画 TEXT/SHAPE 全报 `SPMHDB-182`。
  现在同时判 `axlDesignType(t)` 是否为 `"PACKAGE"`。
- `errset` 会把返回值再套一层列表，`(foreach sh (errset (cw_shapes) t) …)` 拿到的是“整个列表的
  列表”，必须 `(car (errset …))`。
- 图纸单位仍是 mils（改用毫米图纸后编译出的 `.ssm` 不可用），所以顶点在 Python 侧换算。

**验收（2026-12-15）**：合成封装 `CHK-VSON10`（异形散热盘 + 矩形 + 圆焊盘）无界面一次跑完：
`.dra/.psm` 正常、`smd_p152x231.pad` 与 `fig_smd_p152x231.ssm` 同批产出、DRC 干净；在 Allegro GUI
里打开 `.dra` 目视确认异形焊盘轮廓正确（带凸耳的多边形，不是矩形）。

**残留风险**：`?figureSize` 用的是焊盘外框（来自官方 `size`），比真实轮廓大时会略微放宽 DRC
判定；跨器件同名不同轮廓的多边形焊盘只在单器件内做去重（补 4 位哈希后缀）。

**复现**：取带异形散热焊盘的器件（如 VSON-10 的 `smd_p152x342`，1.52×3.42 带凸耳）导出封装，
对比立创网页上的焊盘轮廓。

---

## CI-003 八角焊盘按矩形导出

`mapping.py:178-180`：`octagon` 直接降级为 `RECTANGLE`，并在转换告警里提示“八角焊盘按矩形导出”。
现状可接受（面积相近、视觉有差异），但 CI-002 打通后已有更省事的路：把八角的 8 个顶点算出来塞进
`CadencePad.points`，直接复用 shape symbol 通道，不必再写新的 figure 逻辑。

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

## CI-011 位号/器件名离符号太远、小本体引脚名叠字（已修复，v0.2）

**现象**（用户实测截图）：20 脚方框符号的 `U?` 悬在本体上方约 10 mm、器件名在本体下方约 10 mm；
三角形运放（SGM8968 这类 5 脚小本体）里 `-IN` / `+IN` / `OUT` / `V+` / `V-` 五个名字全叠在
2.5 mm 见方的本体里。

**根因**：

1. `writer_olb._libpart()` 写的是 `_display_prop(view, 'Part Reference', x1, y1 - 10)`，
   注释里以为 10 是 XML 单位（0.01 inch ≈ 0.254 mm），但 `_display_prop` 收的是 **mm**，
   等于上方空出 10 mm。官方 `LTC1442.olb` 的实际取值是位号上方 5.08 mm、值下方 2.54 mm。
2. 起初以为「Capture 按 `SymbolBBox` 决定引脚名画在本体里还是本体外」，**这条已被实测证伪**：
   同一份三角形运放做成 `GCMP.olb`（BBox 只圈本体）与 `GCMP_P.olb`（BBox 撑到引脚外端），
   在 Capture 里渲染完全一致，名字都画在本体内侧。又试了改 OLB 的 `DefaultValues/DefaultFont`
   （index 17–23 的 height 8 → 5）重编译，字号毫无变化；`Edit Pins` 对话框也只有
   Pin Name / Number / Ignore / Order / Group / Shape / Type / Visible，**没有字号入口**。
   结论：Capture 的引脚名字号固定、位置固定在本体内侧，XML 侧没有任何旋钮。

**修法（策略 B，用户 2026-12-15 选定）**：

- 位号/值贴本体写：`REF_GAP = 2.75`、`VAL_GAP = 0.5` mm，并以 **本体范围**（`include_pins=False`）
  为基准，不再跟 `SymbolBBox` 走——BBox 一旦被引脚撑大，器件名就会凭空离本体一截。
- 新增 `_names_too_tight()`：按「1.27 mm 字高、单字符约 0.9 mm 宽」估算，任一侧放不下最长引脚名时
  该 LibPart 写 `IsPinNamesVisible = 0`，**整块隐藏引脚名**（引脚号照旧显示），避免几毫米见方的
  本体里塞 5 个名字必然叠字。引脚名数据仍完整保存在 Pin 里，网络表与 DRC 不受影响，
  需要时在 Capture 的 `Pin Name Visible` 勾回来即可。

**回归**：`test_reference_and_value_hug_body`、`test_tight_body_hides_pin_names`、
`test_big_body_keeps_bbox_on_body`。

## CI-012 超大符号在 Capture 符号编辑器里显示不全（已定性：编辑器窗口上限，非文件问题）

FPGA 这类器件（`PGL25G-6IMBG324`，单 unit 58+58 脚、100 mil 间距）本体本身就是 **155 × 150 mm**，
这是立创原图的真实尺寸，不是导出放错比例：58 个引脚 × 2.54 mm ≈ 147 mm，与实测 BBox 吻合。

**先排除的两个假设**：

- **原点没在本体中心？不是。** 反导出用户库（`cur.olb.xml`）逐个 unit 扫全部图元（Rect / Ellipse /
  引脚 start、hotpt / `SymbolDisplayProp`），四个 unit 全部关于原点对称：A `x ±285, y ±140`、
  B `x ±305, y ±295`、C `x ±290, y ±155`、D `x ±55, y ±245`（单位 0.254 mm），没有任何离群图元。
- **BBox 太小滚不到？不是。** 见下节回滚记录。

**真正原因（2026-12-15 实测定位）**：符号编辑器窗口打开时**沿用上一次窗口的缩放比例**，不是按符号
自动适配。实测同一份 `USER.olb` 里：`BIGL_CHK`（155 × 150 mm）新开窗口是 `Scale=67%`，正常显示；
而 `PGL25G`（真实 FPGA，144.78 × 71.12 mm 的 A 单元）打开时是 `Scale=130%`，左侧约 11 mm 被切在
画布外。此时滚轮/滚动条做的是**平移**（状态栏坐标在变、Scale 不变），而平移被画布边界夹住，所以
表现为"滚轮缩小也看不全、左边移不出来"——滚轮根本不是缩放。

**正确操作**：按 `O` 键（或工具栏 Zoom Out 放大镜、`View > Zoom > Out`）逐级缩小，状态栏
`Scale=` 依次 130% → 97% → 73% → … → **23%（下限，再按按钮变灰）**；**按一次 O 到 97% 左侧引脚就全出来**，
73% 时 155 mm 的 unit 也完整可见（本体 + 两侧引脚名/编号全在画布内）。放大是 `I` 键。130% 时左侧约
11 mm 无论如何平移都到不了（左右平移到尽头都停在同一点），所以看左边只能先把比例降到 ≤97%。

结论：这是编辑器"记住上次缩放 + 滚轮只平移"的交互行为，与 `.olb` 内容无关，不需要改导出数据。引脚
导入正常（用户已在原理图里核对过）。

**试过但走不通（已回滚）**：把 `SymbolBBox` 从"只圈本体"改成"圈到引脚端头"，想借此让编辑器能滚到
伸出本体的引脚。实测（同一份图形，`GCMP.olb` 本体 BBox vs `GCMP2.olb` 引脚 BBox）**右侧引脚的
名字会被画到本体外、编号被挤进本体内侧**，左右不对称，用户一眼就看出来了。已回滚为"BBox 只圈本体"，
用当前代码重编 `GCMP5.olb` 复核：右侧名字在本体内、编号在本体外，与左侧对称正确。
结论：BBox 只能等于本体，别拿它当视野调节旋钮。

绕开方式：符号编辑器里按 `O` 缩到 ≤73% 即可看全（缩放下限 23%，见上）；原理图页本身可平移缩放。

## CI-013 焊盘没有阻焊 / 助焊开窗（P1，已修复 v0.2）

**现象**：导出封装的 padstack 里，`SOLDERMASK_TOP`、`PASTEMASK_TOP` 等层全是 `None`（用户在
Padstack 编辑器里截图确认），等于板厂拿到的焊盘被阻焊盖死、SMT 也没有钢网开口。

**根因**：`writer_skill._pad_frame` 只给 `TOP`（通孔再加 `BOTTOM`）建了 `REGULAR` pad，从没写过
mask 层。Allegro 不会替你补：没显式定义的层就是"没有开窗"，不像有些 EDA 会自动按全局规则生成。

**修法**：

- 贴片盘：`TOP` + `SOLDERMASK_TOP` + `PASTEMASK_TOP`；
- 通孔盘：`TOP` + `BOTTOM` + 两面 `SOLDERMASK`，不做助焊（通孔靠波峰/手焊，不需要钢网）；
- 阻焊外扩 `SOLDER_MASK_EXPANSION = 0.05 mm/边`（嘉立创等板厂默认，接近 Cadence 常用 4 mil）；
- 助焊取焊盘原尺寸（不做内缩）；
- 异形（多边形）盘的 `.ssm` 几何是固定的，开窗只能原样引用同一 figure，即"开窗=焊盘轮廓"，
  不外扩——需要外扩得再生成一个放大的 shape symbol，当前不做。

**验证**：同一组焊盘做两次批处理，去掉 mask 行的那份 `.pad` 比带 mask 的小 28 字节（2 条层记录），
证明层确实写进去了；批处理日志无告警、DRC 干净。回归 `test_padstack_has_solder_and_paste_mask`。

---

**补版本需要做的事**：找一个目标版本的安装，跑 `tests/check_cadence_compile.py` 与
`tests/test_cadence_target.py`，把差异记回本文件。
