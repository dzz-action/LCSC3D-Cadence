# 本分支相对上游的改动

- 上游项目：[Travelerrrrrr/LCSC3D](https://github.com/Travelerrrrrr/LCSC3D)
- 基线版本：**v2.5.1**（`main` 分支，`app/version_info.txt` 为 2.5.1）
- 上游许可：**AGPL-3.0**（本分支继承，见 `LICENSE`；修改声明见 `NOTICE`）

按文件逐项与上游 v2.5.1 比对：**新增 17 个文件、修改 3 个文件、删除 0 个**。
AD / KiCad 两条导出路径的代码未改动，Cadence 是并列的第三条目标。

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

## 三、修改上游文件（仅 3 个）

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
- 引脚：位置、编号、旋转
- 丝印：直线、折线、多边形、圆/椭圆（32 段近似）、圆点
- Place Bound、位号文本、`axlCompileSymbol` 出 `.psm`
- 形状缺口：圆形焊盘退化成方形、异形（多边形）焊盘退化成矩形 —— 见 CI-001 / CI-002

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