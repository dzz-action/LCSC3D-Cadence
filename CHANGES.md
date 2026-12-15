# 本分支相对上游的改动

- 上游项目：[Travelerrrrrr/LCSC3D](https://github.com/Travelerrrrrr/LCSC3D)
- 基线版本：**v2.5.1**（`main` 分支，上游 `app/version_info.txt` 原为 2.5.1；本分支现发布为 2.6.0）
- 上游许可：**AGPL-3.0**（本分支继承，见 `LICENSE`；修改声明见 `NOTICE`）

Cadence 功能接入按文件逐项与上游 v2.5.1 比对：**新增 17 个文件、修改 3 个上游文件、删除 0 个**。
AD / KiCad 两条导出路径的代码未改动，Cadence 是并列的第三条目标。v2.6.0 另同步了程序版本、发行文档、仓库入口与自动更新源，并补齐 Cadence 英文界面和相关回归测试。

## 一、新增：Cadence 目标层（`app/lcsc3d/eda/cadence/`）

| 文件 | 作用 |
| --- | --- |
| `__init__.py` | 包入口，导出 Cadence 目标 API |
| `ir.py` | Cadence 版 EDA 中间表示：`Component` / `Footprint` / `Pad` / `Pin` / `BodyRect` / `BodyEllipse` / `BodyPolyline` / `BodyPolygon` / `Text`，以及 padstack 命名规则 |
| `mapping.py` | 上游 `eda_ir` → Cadence IR 的映射：坐标 Y 轴翻转、焊盘形状、丝印几何、封装名（`PCB Footprint`） |
| `writer_olb.py` | Capture 符号库 `.olb` 的 XML 写入器（矩形、折线、多边形、椭圆/弧线打散、引脚号与引脚名、文本） |
| `olb_import.py` | `.olb` 回读校验（引脚数、包围盒），用于验收 |
| `writer_skill.py` | Allegro SKILL 脚本生成器：padstack 创建、引脚创建、丝印、Place Bound、位号文本、`axlCompileSymbol` |
| `allegro_batch.py` | 无界面批处理驱动：`allegro.exe -nograph` + journal 轮询、单进程多器件编译、超时强杀、`AlgIPC.exe` 残留回收 |
| `naming.py` | Allegro 文件名规则（只允许一个点，`.` 统一替换为 `P`） |
| `templates/_pkg_template.dra` | 空白 `Package symbol` 模板，批量编译时按件复制使用 |

## 二、新增：目标接入、CLI 与测试

| 文件 | 作用 |
| --- | --- |
| `app/lcsc3d/eda/cadence_target.py` | 目标适配器：能力声明、`build_library()`、`conversion_warnings()` |
| `app/lcsc3d/eda/cadence_export.py` | 导出编排：写出 `.olb` 与 `.il`，按开关调用 `_compile_footprints()` 生成三件套并回填 `result.files` |
| `app/cadence_cli.py` | 命令行：单件/少量器件 → `.olb` + `.il`（只用标准库，无需第三方依赖） |
| `app/cadence_batch.py` | 命令行：批量出三件套，支持 `--compile` / `--clean-algipc` / `--timeout` / `--keep-work` |
| `app/tests/test_cadence_target.py` | 离线回归，9 项（含真实 `.olb` 编译、批量脚本生成、journal 错误提取、AlgIPC 清理不误伤） |
| `app/tests/check_cadence_compile.py` | 走应用 `export_batch` 的端到端验收脚本 |
| `app/tests/check_cadence_gui.py` | 离屏检查 GUI 开关接线 |
| `docs/Cadence适配器.md` | 数据流、映射约定、实测结果、边界 |
| `docs/Cadence-快速上手.md` | 一键出三件套的实机流程（应用内 / 命令行 / 手工兜底） |

## 三、Cadence 功能接入修改的上游文件（3 个）

| 文件 | 改动 |
| --- | --- |
| `app/lcsc3d/eda/eda_targets.py` | 追加 `CADENCE` 目标声明（符号 + 封装 + 3D 能力位）。原有 AD / KiCad 常量未动 |
| `app/lcsc3d/services/backend.py` | `Options` 增加 `cadence_compile_footprints` / `cadence_allegro` / `cadence_compile_timeout`，并在 `__post_init__` 校验（勾编译但没勾封装 `.il` 时报错） |
| `app/lcsc3d/ui/main.py` | Cadence 行增加“直接出 `.dra/.psm/.pad`”复选框；`_sync_cadence_compile()` 实现勾编译自动带起 `.il`、取消封装自动关编译；设置持久化；导出参数下传 |

## 四、能力现状

**符号（`.olb`，OrCAD Capture）**

- 本体：矩形 / 折线 / 多边形 / 椭圆与弧线（弧线按短弦打散成折线），本体一律空心（Capture 的 `fillStyle=1`）
- 引脚：编号、名称、电气类型、上/下/左/右四向，最近一次修正是**朝向翻转**（Capture 按 Y 向下绘制，源数据 Y 向上，整体翻 Y 后 pin1 才落到左上）
- 属性：`PCB Footprint` 使用 `allegro_name()` 生成名，与封装文件名对齐
- 多 unit：一个器件一个 `Package`、每个 unit 一个 `LibPart`（名字加字母、`isHomogeneous=0`），与官方 `Gate.olb` / `OPAmp.olb` 的结构一致；已用真实 4 单元 FPGA 验证

**封装（`.dra` / `.psm` / `.pad`，Allegro）**

- padstack：圆形 `CIRCLE`、正方形 `SQUARE`、矩形 `RECTANGLE`；通孔带钻孔与 BOTTOM 层
- 异形（多边形）焊盘：走 shape symbol —— 顶点编译成 `fig_<padstack>.ssm`，padstack 用 `?figure` 引用；
  `.ssm` 与 `.dra/.psm/.pad` 一起交付，实测 GUI 里轮廓与立创一致
- 引脚：位置、编号、旋转
- 丝印：直线、折线、多边形、圆/椭圆（32 段近似）、圆点
- Place Bound、位号文本、`axlCompileSymbol` 出 `.psm`
- 形状缺口：八角焊盘仍按矩形导出 —— 见 CI-003（可直接复用多边形的 shape symbol 通道）

**驱动**

- 整批 `.il` 交给**一次** Allegro 启动编译：复制模板 → `axlOpenDesignForBatch(模板, "wf")` → `axlRenameDesign` → `load(器件 .il)`，循环后 `axlShell "exit"`
- 按 journal 里的 `PART_DONE` / `BATCH_END` 轮询，超时强杀；收尾只清理“本次启动新增”的 `AlgIPC.exe`
- 实测 4 件（C8734 / C20197 / C5879483 / C31966）一次启动 45~49 秒出齐，`.dra` 199~220 KB、`.psm` 10~34 KB，DRC 全干净

## 五、实测中踩到并已写进代码的坑

1. Capture 符号本体 `fillStyle` 必须是 **1** 才是空心，0 是实心（会显示成黄橙色块）
2. Capture 符号编辑器 Y 轴向下，与源数据相反，必须整体翻 Y，否则 pin1 落左下
3. Allegro 文件名只允许一个点，`L9.7` / `P0.50` 会被判 `Illegal file extension`，统一换成 `P`
4. `axlDBCreatePadStack` 对等宽高图形用 `RECTANGLE` 报 `(SPMHA1-102) Illegal figure size`，必须用 `SQUARE`
5. 竖向焊盘不能用 `OBLONG_X`，否则 LQFP 上下两排叠成一整条
6. `make_axlPinText ?text` 必须传 `make_axlTextOrientation` 对象，传字符串会报 `Invalid Text Block` 并静默丢引脚（48 脚只建成 14 个）
7. `axlDBCreateLine` 参数顺序是 `(points width layer)`，写反会静默失败
8. `-nograph` 批处理不能等 Allegro 自己退出，要按 journal 轮询再强杀；每次启动都会留下一个 `AlgIPC.exe` 空转
9. 模板 `.dra` 必须复制到工作目录再用，直接用被 GUI 占用的 `.dra` 会 `Failed to open design since it is locked`
10. Capture 的 `Place Part → Add Library` 按钮是自绘控件，无法用 UI 自动化点；`axlDBCreateSymbol` 只接受 refdes，无法凭空建件
11. Shape 图纸默认范围极小，画多边形前必须 `axlDBChangeDesignExtents`，否则 `axlDBCreateShape`
    报 `(SPMHA1-68) Line segments are outside of the extents` 并返回 nil
12. 多边形轮廓不闭合会报 `(SPMHDB-190) SHAPE boundary is illegal` / `(SPMHA1-273) Shape intersects with itself`，
    编译出的 `.ssm` 也是空的；发送顶点时必须首尾同点
13. `axlDesignType(nil)` 对所有 `.dra` 都返回 `"SYMBOL"`，细分类型要用 `axlDesignType(t)`（`"PACKAGE"` / `"SHAPE"`）
14. `errset` 的返回值会再套一层列表，`(foreach x (errset (f) t) …)` 遍历到的是"结果列表"本身，要 `(car (errset …))`
15. Allegro 的 `psmpath` 以 `pcbenv\env` 为准（用户写了 `set psmpath = …` 就是整体覆盖），
    进程环境变量 `PSMPATH` 不起作用，要 `axlSetVariable "psmpath"` 在会话里追加

## 六、修复记录

**CI-001 圆形焊盘被导出成方形（已修）**

- `mapping.py`：`ellipse` / `oval` 且宽高相等时归一为 `ROUND`（EasyEDA 没有 round 类型，用等宽高的椭圆表达“圆”）
- `writer_skill.py`：`CIRCLE` 的 `figureSize` 改为宽高都写。依官方文档把另一维写 0（`0.5:0.0000`）
  会被 17.4 拒绝：`*WARNING* (axlDBCreatePadStack): Figure CIRCLE and size (5000 0)`，
  `axlDBCreatePadStack` 返回 nil、`.pad` 不落盘、引脚引用不到 padstack，表现是整个焊盘消失
- `writer_skill.py`：`axlDBCreatePadStack` 返回 nil 时打 `WARN: padstack ... failed`，不再静默当成功
- 新增回归 `test_round_pad_normalised_from_ellipse`；实机验收见 `KNOWN-ISSUES.md` CI-001

**CI-005 多 unit 符号整颗被拒（已修）**

- `mapping.py`：删掉 `cadence_multi_unit` 拦截，每个源单元独立翻成一份 IR 单元；空单元跳过并给警告
- `writer_olb.py`：`_package()` 拆成 `_package()` + `_libpart()`。多单元时一个 `Package` 下挂
  `名字+A/B/C/D` 多个 `LibPart`、`isHomogeneous=0`；每个 `LibPart` 自带 `NormalView`、`SymbolBBox`
  与只映射本单元的 `PhysicalPart`；用户属性只挂在 A 单元上
- 结构依据：反导出 `Gate.olb`（`MC10102A..D`）与 `OPAmp.olb`（`LTC1442A/B`）逐字段核对，
  `olb.xsd` 中没有 unit 字段，只能从真实库取证
- 新增回归 `test_multi_unit_symbol_written_as_lettered_libparts`、`test_single_unit_symbol_keeps_plain_name`
  （删除原先断言"多单元必须被拒"的用例）；实机验收见 `KNOWN-ISSUES.md` CI-005

**CI-002 异形（多边形）焊盘退化成矩形（已修）**

- `writer_skill.py`：新增 `padstack_names()`（同名不同轮廓补 4 位哈希后缀）、`figure_name()`、
  `shape_symbols()`；`_pad_frame()` 支持 `?figure "fig_xxx"`；`generate_il()` 顶部多出 `cw_shapes()`
  纯数据函数（顶点换算成模板单位 mil 并首尾闭合）
- `writer_skill.py`：`cw_build()` 的图纸类型判断补上 `axlDesignType(t) == "PACKAGE"`。
  原来只判 `axlDesignType(nil) == "SYMBOL"`，而它对 Shape 图纸同样返回 `"SYMBOL"`，
  会让封装脚本在 Shape 图纸里跑起来，往 `PACKAGE GEOMETRY` 画东西报 `SPMHDB-182`
- `allegro_batch.py`：新增 `shape_template_path()`；`build_batch_il()` 增加 **shape 阶段**
  （开 Shape 模板 → 撑图纸范围 → 画多边形 → `axlCompileSymbol(?type "shape")`），
  并在会话开头 `axlSetVariable "psmpath"` 追加工作目录（用户 `pcbenv\env` 会把 `psmpath` 整体覆盖，
  进程环境变量无效）；`.ssm` 随结果一起复制进库目录（`FootprintResult.figures`）
- `cadence_export.py`：`.ssm` 计入导出文件清单
- 新增 `templates/_shape_template.dra`（Allegro GUI 建的**真 Shape 类型**空白图纸；用 Package 模板
  + `axlSetSymbolType` 转出来的 `.ssm` 一律被 `axlDBCreatePadStack` 判 `SPMHDB-273`）
- 新增回归 `test_polygon_pad_written_as_shape_symbol`、`test_polygon_same_bbox_different_outline_gets_distinct_names`；
  实机验收见 `KNOWN-ISSUES.md` CI-002

**CI-011 位号/值离本体太远、小本体引脚名叠字（已修，v0.2 第二轮）**

- `writer_olb.py`：位号/值从 `y1 - 10` / `y2 + 10`（mm，等于空 10 mm）改成 `REF_GAP` / `VAL_GAP` mm；
  第二轮按用户实测反馈再调：`REF_GAP = 2.75`、`VAL_GAP = 0.5`，且**一律以本体范围定位**，
  不再以 `SymbolBBox` 定位（BBox 被引脚撑大时器件名会凭空离本体一截）
- `writer_olb.py`：`_names_too_tight()` 改为决定**引脚名是否显示**——放不下最长引脚名时写
  `IsPinNamesVisible = 0`，整块隐藏引脚名（引脚号照旧），彻底避免三角形运放里 5 个名字叠字
- 实测证伪并废弃的原方案：撑大 `SymbolBBox` 并不能把引脚名挪到本体外；改 OLB 的
  `DefaultValues/DefaultFont` 字号无效；`Edit Pins` 没有字号入口。详见 `KNOWN-ISSUES.md` CI-011
- 新增回归 `test_reference_and_value_hug_body`、`test_tight_body_hides_pin_names`、
  `test_big_body_bbox_covers_pins`

**CI-012 超大符号左侧引脚在编辑器里移不出来（回滚了错误尝试）**

- 曾把 `SymbolBBox` 默认改成圈到引脚端头（`bbox_pins=True`），想借此让编辑器滚到伸出本体的引脚。
  用户实测立刻发现**右侧引脚的名字与编号左右互换**：名字被画到本体外、编号挤进本体内侧
- A/B 复核（同一份图形，只有 BBox 不同）确认是 BBox 引起的，已回滚为"BBox 只圈本体"，
  并用当前代码重编 `GCMP5.olb` 目视确认右侧名字回到本体内、编号在本体外
- 超大符号在编辑器里看不全这件事本身仍是编辑器限制（画布固定大小 + 缩放 21% 下限），
  真解只能拆 section，详见 `KNOWN-ISSUES.md` CI-012

**CI-013 焊盘缺阻焊/助焊开窗（已修）**

- `writer_skill.py`：padstack 除 `TOP`/`BOTTOM` 外，补 `SOLDERMASK_TOP/BOTTOM` 与
  `PASTEMASK_TOP`（通孔不做助焊）；新增 `SOLDER_MASK_EXPANSION = 0.05`（mm/边）
- 原因：只写 `REGULAR` 铜层时 Allegro 不会自动补开窗，Padstack 编辑器里全是 None，
  板厂照此做会把焊盘盖住
- 验证：同组焊盘带/不带 mask 行各跑一次批处理，`.pad` 体积差 28 字节（2 条层记录），日志无告警

**CI-014 v2.6.0 早期 EXE 直接编译不生效（已修，v2.6.0 替换构建）**

- `LCSC3D.spec` 补齐 `_pkg_template.dra` 与 `_shape_template.dra`，修复 EXE 找不到 Allegro 模板；
  `verify_bundle.py` 同步校验这些资源，防止再次漏包
- `cadence_export.py` 改为编译阶段结束后统一回填错误，失败原因现在显示在器件结果中，不再静默成功
- `allegro_batch.py` 的 `.dra/.psm/.pad/.ssm` 复制纳入 `output_change` 事务，取消时恢复原文件、清理新增文件
- 新增 `LCSC3D.exe --self-test-cadence <目录>` 离线全链路验收，真实覆盖普通封装与多边形焊盘；
  增加失败回显、资源声明和回滚回归测试

## 七、环境与版本要求

| 依赖 | 要求 | 说明 |
| --- | --- | --- |
| Cadence SPB（OrCAD Capture + Allegro） | **17.4** | 实测版本 **17.4 S039**。本分支导出的符号库用的是 **Capture Library XML 17.4** 格式，封装用的是 17.4 的 Allegro SKILL 接口 |
| 未验证版本 | 16.6 / 17.2 / 23.1 | 16.6 的 Capture XML 格式不同，17.4 之前的 SKILL API（`axlOpenDesignForBatch`、`axlCompileSymbol` 等）子集也不一样，**不保证可用**，未做任何适配 |
| Python | 3.11+ | 只有源码运行需要；上游的 `LCSC3D.exe` 打包版不需要 |
| 操作系统 | Windows 10 / 11 x64 | 与上游一致 |

**SPB 安装路径的解析顺序**（代码里的唯一硬编码点都在这里）：

1. 环境变量 `SPB_ROOT`（`olb_import.py`）或 `CDSROOT` / `CDS_HOME`（`allegro_batch.py`）
2. 兜底默认值 `C:\Cadence\SPB_17.4`（`allegro_batch.py:38`、`olb_import.py:18`）

所以装在别的盘或别的版本目录时，设这两个变量即可，不必改代码。

**具体用到哪些可执行程序与组件**：

- 符号：`<SPB>\tools\bin\tclsh.exe` + `orDb_Dll_Tcl64.dll`，调用 Capture 自带的 `XMATIC_XML2OLB`（XML → `.olb`），**不启动 Capture GUI**
- 封装：`<SPB>\tools\bin\allegro.exe -nograph -s <script.scr>`，脚本里 `skill load` 一次生成 `.dra` / `.psm` / `.pad`
- 3D：Allegro 的 `Setup → Step Package Mapping`（手工，见 KNOWN-ISSUES CI-006）

## 八、未包含在仓库里的东西

- 生成的库文件与中间产物（`out/`、`_chk*/`）
- 本地 Python 环境（`.venv/`）
- 用户级 Cadence 配置（`pcbenv/env` 等）与任何账号凭据、日志
- 器件 STEP 模型（体积大且属于第三方数据，按需自行下载）