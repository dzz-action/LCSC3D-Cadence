# Cadence 导出：从零到三件套

本文是 Cadence 目标的实机流程。命令里的路径请替换成自己的目录，文中用 `<工作目录>` 指代。

## 前提

- **Cadence SPB 17.4**（OrCAD Capture + Allegro 都要装），实测版本 **17.4 S039**。
  17.2 / 16.6 / 23.1 **未验证**：符号用的是 Capture Library XML 17.4 格式，封装用的是 17.4 的 SKILL 接口。
- 默认安装路径 `C:\Cadence\SPB_17.4`。装在其它位置或别的版本目录时，设环境变量：
  - `SPB_ROOT` —— 符号编译用（`tclsh.exe` + `XMATIC_XML2OLB`）
  - `CDSROOT` 或 `CDS_HOME` —— 封装编译用（`allegro.exe`）
- 不需要安装 Altium Designer 或 KiCad。导出 Cadence 时两者都不参与。

## 产物是什么

| 目标 | 产物 | 用途 |
| --- | --- | --- |
| 符号库 | `<库名>.olb` | OrCAD Capture 里 `Place Part → Add Library` 直接加载 |
| 封装脚本 | `<封装名>.il` | Allegro 里 `skill load` 一次，自动建库 |
| 封装三件套 | `<封装名>.dra` / `.psm` / `.pad` | Allegro 直接可用的封装库 |

`.dra` 是封装图纸，`.psm` 是编译后的符号供 PCB 调用，`.pad` 是焊盘栈。三者加 `.il` 一起放在
同一个目录、并把该目录配进 `pcbenv/env` 的 `psmpath` / `padpath` / `devpath`，就是一个自包含的库目录。

带异形（多边形）焊盘的器件还会多出 `fig_<padstack>.ssm`——这是 shape symbol，多边形焊盘的轮廓就
存在里面。它必须和 `.pad` 放在同一个库目录里：`pcbenv/env` 里的 `psmpath` 要包含该目录，否则打开
封装时焊盘会解析不到（`SPMHDB-273`）。

## A. 应用内一键生成（推荐）

1. `导出到` 选 **Cadence Allegro**。
2. 勾 `符号库 .olb`、`封装 .il`，再勾 **`直接出 .dra/.psm/.pad`**（勾这一项会自动带起 `.il`）。
3. 填 Lib 库名，选输出目录，点开始导出。

整批 `.il` 会交给**一个** Allegro 进程编译，产物落在 `输出目录\Lib名\`。单个器件失败只写进该器件的
`export_errors`，不影响其它器件，也不影响已经生成的 `.il`。

实现路径：`ui/main.py` 的开关 → `Options.cadence_compile_footprints` →
`eda/cadence_export.py::_compile_footprints` → `eda/cadence/allegro_batch.py`。

## B. 命令行批量（排查用）

```bat
cd <工作目录>\app
python cadence_batch.py --parts C8734,C20197,C5879483,C31966 ^
    --fixtures tests\fixtures --out ..\out\cadence --lib LCSC3D --compile
```

只出 `.olb` + `.il`（不启动 Allegro）：

```bat
python cadence_cli.py --part C8734 --data tests\fixtures\C8734.json --out ..\out\cadence
```

## C. 手工兜底（批处理起不来时）

1. 先导出 `.il`（GUI 或 CLI）。
2. Allegro：`File → New`，Drawing Type 选 `Package symbol`，名字随意。
3. 把 `.il` 放到固定槽位 `pcbenv\cad_current\cw.il`，按 **F9**（`pcbenv\allegro.ilinit`
   里绑定了这个槽位，只 load 固定文件，不写死器件）。
4. 首次保存会弹 `File Exists. Overwrite?`，选 Yes；命令窗出现 `=== cw_build done`
   与 `compiled: "...psm"` 即为三件套齐。

## 批量驱动的原理与两个坑

`allegro.exe -nograph -s build.scr`，`.scr` 里只有一行 `skill load("auto.il")`；`auto.il` 按器件展开：

```
复制 templates/_pkg_template.dra 到工作目录
axlOpenDesignForBatch(副本, "wf")      # wf：不弹确认、不锁文件
axlRenameDesign(封装名)
load(器件 .il)                          # 建 padstack / 引脚 / 丝印 / 占地 / 位号
...                                     # 同一进程内循环下一件
axlShell "exit"
```

1. **模板必须复制后再用**。直接用被 GUI 打开的 `.dra` 会 `Failed to open design since it is locked`。
2. **不要等 Allegro 自己退出**。驱动按 journal 里的 `PART_DONE` / `BATCH_END` 轮询取结果，
   超时强杀；收尾只清理“本次启动新增”的 `AlgIPC.exe`（Allegro 每次启动都会留一个在后台空转）。

journal 里的 `GTSys_Int` 报错来自第三方插件 `DianLuJL/Script/GTAllegro`，与本导出无关，可忽略。

## 名字规则（会直接影响 PCB 导入）

Allegro 文件名只允许一个点，立创封装名里的 `L9.7` / `P0.50` 会被判 `Illegal file extension`。
因此 `allegro_name()` 把点统一换成 `P`：`TSSOP-38_L9.7-W4.4-P0.50-LS6.4-BL`
→ `TSSOP-38_L9P7-W4P4-P0P50-LS6P4-BL`。符号里的 `PCB Footprint` 属性同步使用这个名字，
否则网表导入时找不到封装。

## 符号在编辑器里看不全？（先按 O 缩小）

符号编辑器窗口打开时**沿用上一次窗口的缩放比例**，不是按符号尺寸自动适配。小器件一路看到 130%
没问题，切到大器件（FPGA 单个 unit 就有 145~155 mm 宽）就会只剩右边一大片。

- 滚轮/滚动条在符号编辑器里是**平移**，不是缩放，所以"滚轮缩小"不会生效；
- 缩小按 `O`（或工具栏 Zoom Out 放大镜、`View → Zoom → Out`），放大按 `I`；缩放下限 23%；
- 按一次 `O` 从 130% 降到 **97%**，左侧引脚就全出来了；145~155 mm 的 unit 在 97% / 73% 都能看全；\n- 130% 时左侧约 11 mm 平移也到不了（平移到尽头会停住），看左边先降比例。

这是编辑器交互行为，不是导出数据的问题，`.olb` 不需要改。

## 3D 模型

Cadence 侧的 3D 不是按文件名自动匹配，而是把一条**映射记录**挂在封装（`symdef`）或器件（`compdef`）上，
记录里存 STEP 的相对路径与旋转/偏移。手工做法：

1. Allegro 打开 `<封装名>.dra`（Drawing Type 为 `Package symbol`）。
2. `Setup → Step Package Mapping...`，**Mode 选 `Package`**（写进库，全库生效；`Part` 只对当前板子）。
3. 选中封装名 → `Path` 指到 STEP 所在目录 → `Add Mech...` 选 STEP → 调 `Rotation X/Y/Z`（度）与
   `Offset X/Y/Z`（mil，1 mm ≈ 39.37 mil）→ **Apply**。
4. `Ctrl+S` 存盘；`View → 3D Canvas` 核对是否正压在焊盘上。

把 STEP 放进库目录，并在 `pcbenv/env` 里加上 `set steppath = <库目录>`，整个库目录搬到别的机器也能用。
当前映射仍需手工完成，尚未自动化（见 `KNOWN-ISSUES.md` CI-006）。
