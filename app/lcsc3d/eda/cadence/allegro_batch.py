# -*- coding: utf-8 -*-
"""把 .il 脚本真正变成 .dra/.psm/.pad：调用 Allegro 的无界面批处理。

Allegro 的 `.dra`/`.psm` 是它自己的二进制数据库，第三方写不出来，只能让
Allegro 自己落盘。Cadence 为此留了批处理入口：

    allegro.exe -nograph -s <script.scr>

`.scr` 里一行 `skill load("xxx.il")` 就够了。整条流水线是：

1. 复制一份空白 Package symbol 模板 `.dra` 到临时目录（不用正在被 GUI 打开的
   文件，否则会撞 `Failed to open design since it is locked`）；
2. `axlOpenDesignForBatch(模板, "wf")` → 设计类型天然是 SYMBOL；
3. `axlRenameDesign(封装名)` → 后面存盘、编译都用这个名字；
4. `load(器件的 .il)` → 焊盘、引脚、丝印、占位框、位号，存 `.dra` 并编译 `.psm`；
5. 多个器件就在同一个进程里把 2~4 步循环：**一次启动能出十几个封装**，启动开销
   （约 15 秒）只付一次；
6. `axlShell("exit")` 退出。

日志在临时目录的 `allegro.jrl` 里，`PART_DONE <名字>` / `BATCH_END` 是进度，
`No DRC errors detected` + `compiled:` 就是成功。

Allegro 每次启动都会带起一个 `AlgIPC.exe`，主进程被结束或被打断时它不会跟着走，
会一直空转（实测一台机器能堆到 37 个、吃掉一核多）。所以这里在收进程之后按
PID 差集清掉本次带出来的 `AlgIPC`，不碰用户自己开着的 Allegro。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from lcsc3d.services.output_transaction import output_change

DEFAULT_SPB = Path(r'C:\Cadence\SPB_17.4')
TEMPLATE_NAME = '_pkg_template.dra'
SHAPE_TEMPLATE_NAME = '_shape_template.dra'
REQUIRED_MIN_PSM_BYTES = 4096


class AllegroBatchError(RuntimeError):
    """批处理跑不起来（找不到 allegro.exe、超时、没有产物）。"""


@dataclass
class FootprintResult:
    name: str
    ok: bool
    dra: Path | None = None
    psm: Path | None = None
    pads: list = field(default_factory=list)
    figures: list = field(default_factory=list)   # 多边形焊盘的 shape symbol（.ssm）
    drc_clean: bool = False
    message: str = ''
    journal: str = ''


def spb_root(explicit=None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get('CDS_HOME') or os.environ.get('CDSROOT')
    return Path(env) if env else DEFAULT_SPB


def allegro_exe(explicit=None, root=None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_dir():
            path = path / 'allegro.exe'
        if not path.exists():
            raise AllegroBatchError('找不到 Allegro：%s' % path)
        return path
    path = spb_root(root) / 'tools' / 'bin' / 'allegro.exe'
    if not path.exists():
        raise AllegroBatchError('找不到 Allegro：%s（可用 --allegro 指定）' % path)
    return path


def template_path(explicit=None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise AllegroBatchError('找不到封装模板：%s' % path)
        return path
    path = Path(__file__).resolve().parent / 'templates' / TEMPLATE_NAME
    if not path.exists():
        raise AllegroBatchError('缺少封装模板 %s' % path)
    return path


def shape_template_path(explicit=None) -> Path:
    """多边形焊盘要用的 Shape 类型空白图纸（Allegro GUI 建的，不能由别的模板改出来）。

    Package 模板上 `axlSetSymbolType "shape"` 也能落出 .ssm，但那是假的：
    axlDBCreatePadStack 一律报 SPMHDB-273，把文件拷进站点 symbols 目录也一样。
    """
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise AllegroBatchError('找不到 shape 模板：%s' % path)
        return path
    path = Path(__file__).resolve().parent / 'templates' / SHAPE_TEMPLATE_NAME
    if not path.exists():
        raise AllegroBatchError('缺少 shape 模板 %s（多边形焊盘导出需要）' % path)
    return path


def _batches(env_root):
    """把 SPB 的两个 bin 目录塞进 PATH，Allegro 依赖 libutil 里的 dll。"""
    parts = [str(env_root / 'tools' / 'bin'), str(env_root / 'tools' / 'libutil' / 'bin')]
    return os.pathsep.join(parts + [os.environ.get('PATH', '')])


def _skill_str(text):
    return '"%s"' % str(text).replace('\\', '/')


def algipc_pids():
    """当前所有 AlgIPC.exe 的 PID 集合（拿不到就返回空集，绝不影响导出）。"""
    if os.name != 'nt':
        return set()
    try:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq AlgIPC.exe', '/FO', 'CSV', '/NH'],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
        pids = set()
        for line in out.stdout.decode('mbcs', 'replace').splitlines():
            cells = [cell.strip('"') for cell in line.split('","')]
            if len(cells) >= 2 and cells[0].strip('"').lower() == 'algipc.exe':
                pids.add(int(cells[1]))
        return pids
    except Exception:
        return set()


def kill_orphan_algipc(keep=(), pids=None):
    """结束不在 keep 里的 AlgIPC；pids 指定本次候选，None 表示磁盘上全部。

    返回真正结束掉的数量。任何异常都吞掉：清理失败不该让导出报错。
    """
    if os.name != 'nt':
        return 0
    keep = set(keep or ())
    candidates = algipc_pids() if pids is None else set(pids)
    killed = 0
    for pid in candidates - keep:
        try:
            subprocess.run(['taskkill', '/F', '/PID', str(pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            killed += 1
        except Exception:
            pass
    return killed


def build_batch_il(designs, template, shape_template=None, work=None):
    """一次进程建多个封装：先编译 shape symbol，再逐件开模板 → 改名 → 跑它的 .il。

    designs: [(封装名, 该件 .il 的绝对路径)]
    shape_template: Shape 类型的空白图纸；没有多边形焊盘时可给 None。
    work: 工作目录，用来把 shape symbol 目录挂进 psmpath（用户 pcbenv 的 env 把
        psmpath 整体覆盖成他自己的库目录，进程环境变量根本读不到，实测）。
    """
    lines = [';;; Allegro 无界面批量建封装（由 lcsc3d 生成）', '(progn',
             '  (axlMsgPut "BATCH_START")']
    if work is not None:
        lines.append(
            '  (axlMsgPut (strcat "PSMPATH -> " (axlSetVariable "psmpath" (strcat %s ";. symbols"))))'
            % _skill_str(work))
    if shape_template is not None:
        # 每件 .il 里的 cw_shapes() 给出多边形顶点；先在 Shape 图纸里逐个画出来编译成
        # .ssm，后面的 padstack 才能用 ?figure 引用。注意 cw_build 在 SHAPE 图纸里会
        # 自行空转，所以 load 是安全的。
        lines += [
            '  (axlMsgPut "SHAPE_START")',
            '  (foreach il (list %s)' % ' '.join(_skill_str(p) for _n, p in designs),
            '    (errset (axlOpenDesignForBatch %s "wf") t)' % _skill_str(shape_template),
            '    (errset (load il) t)',
            '    (let (shs)',
            '      (setq shs (car (errset (cw_shapes) t)))',   # errset 会把返回值再套一层列表
            '      (foreach sh shs',
            '        (when (and (listp sh) (stringp (car sh)))',
            '          (errset (progn',
            '            (axlOpenDesignForBatch %s "wf")' % _skill_str(shape_template),
            '            (axlDBChangeDesignExtents (nth 2 sh))',
            '            (let (p) (setq p (car (errset (axlPathStart (nth 1 sh) 0.0) t)))',
            '              (when p (axlDBCreateShape p t "ETCH/TOP")))',
            '            (axlMsgPut (sprintf nil "SHAPE %%s -> %%L" (car sh)',
            '              (axlCompileSymbol ?symbol (car sh) ?type "shape")))) t)))))',
            '  (axlMsgPut "SHAPE_END")',
        ]
    for name, part_il in designs:
        lines += [
            '  (axlMsgPut (sprintf nil "PART_OPEN %%s" %s))' % _skill_str(name),
            '  (axlMsgPut (sprintf nil "opened=%%L" (axlOpenDesignForBatch %s "wf")))'
            % _skill_str(template),
            '  (axlRenameDesign %s)' % _skill_str(name),
            '  (load %s)' % _skill_str(part_il),
            '  (axlMsgPut (sprintf nil "PART_DONE %%s" %s))' % _skill_str(name),
        ]
    lines += ['  (axlMsgPut "BATCH_END")', '  (axlShell "exit")', ')', '']
    return '\n'.join(lines)


def _collect(work, names):
    """按名字收集产物：.dra 按名字精确匹配，.psm 小写匹配，.pad 全拿。"""
    pads = sorted(work.glob('*.pad'))
    out = []
    for name in names:
        dra = work / ('%s.dra' % name)
        psm = work / ('%s.psm' % name.lower())
        if not psm.exists():  # Allegro 有时保留原大小写
            psm = work / ('%s.psm' % name)
        out.append((name, dra if dra.exists() else None,
                    psm if psm.exists() and psm.stat().st_size >= REQUIRED_MIN_PSM_BYTES else None))
    return out, pads


def _run_batch(exe, work, timeout, root, expect_done, check=None):
    """起一次 Allegro，等 journal 里出现 expect_done，再把进程收掉。"""
    script = work / 'build.scr'
    script.write_text('skill load(%s)\n' % _skill_str(work / 'auto.il'), encoding='ascii')
    env = dict(os.environ)
    env['PATH'] = _batches(root)
    out_log = work / 'stdout.log'
    journal = work / 'allegro.jrl'
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    before_ipc = algipc_pids()  # 本次启动前已有的 AlgIPC，收尾时不能碰
    with open(out_log, 'wb') as fh:
        proc = subprocess.Popen(
            [str(exe), '-nograph', '-s', str(script)],
            cwd=str(work), env=env, stdout=fh, stderr=subprocess.STDOUT,
            creationflags=flags,
        )
    deadline = time.time() + timeout
    done = False
    try:
        while time.time() < deadline:
            if check is not None:
                check()  # 用户取消时抛 Cancelled，下面 finally 会收掉进程
            text = journal.read_text('utf-8', 'replace') if journal.exists() else ''
            if expect_done in text:
                done = True
                break
            if proc.poll() is not None:
                done = True
                break
            time.sleep(1.0)
    finally:
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        # Allegro 走了，它拉起的 AlgIPC 常常还活着并空转；只清本次新增的那些
        kill_orphan_algipc(keep=before_ipc)
    text = journal.read_text('utf-8', 'replace') if journal.exists() else ''
    out = out_log.read_text('utf-8', 'replace') if out_log.exists() else ''
    return done, text, out


def _copy_output(source, target):
    """Track every generated library file so cancellation restores the previous library."""
    target = Path(target)
    with output_change(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def convert_batch(items, out_dir, allegro=None, template=None, root=None,
                  timeout=600, keep=None, check=None):
    """多个封装共用一个 Allegro 进程（启动一次，约 17 秒），逐件构建。

    items: [(封装名, .il 文本)]；返回 FootprintResult 列表，顺序与 items 一致。
    """
    items = list(items)
    if not items:
        return []
    root_path = spb_root(root)
    exe = allegro_exe(allegro, root_path)
    template_src = template_path(template)
    out_dir = Path(out_dir).expanduser()

    work = Path(keep) if keep else Path(tempfile.mkdtemp(prefix='lcsc3d-allegro-'))
    work.mkdir(parents=True, exist_ok=True)
    try:
        template = work / TEMPLATE_NAME
        shutil.copyfile(template_src, template)
        # 有 .ssm 需求才复制 Shape 模板：它只在多边形焊盘时用得上；缺模板不该毁掉普通封装
        try:
            shape_src = work / SHAPE_TEMPLATE_NAME
            shutil.copyfile(shape_template_path(), shape_src)
        except (AllegroBatchError, OSError):
            shape_src = None
        designs = []
        for name, text in items:
            part_il = work / ('%s.il' % name)
            part_il.write_text(text, encoding='utf-8')
            designs.append((name, part_il))
        batch = build_batch_il(designs, template, shape_src, work)
        (work / 'auto.il').write_text(batch, encoding='utf-8')
        done, journal, _out = _run_batch(exe, work, timeout, root_path, 'BATCH_END', check)

        found, pads = _collect(work, [name for name, _t in items])
        drc_clean = 'No DRC errors detected' in journal
        results = []
        for name, dra, psm in found:
            result = FootprintResult(name=name, ok=False, drc_clean=drc_clean,
                                     journal=journal)
            part_ok = 'PART_DONE %s' % name in journal
            if dra and psm and part_ok:
                result.ok = True
                result.dra = out_dir / dra.name
                _copy_output(dra, result.dra)
                result.psm = out_dir / psm.name
                _copy_output(psm, result.psm)
                result.message = 'DRC 干净' if drc_clean else 'DRC 有报错，封装已生成但需人工看一眼'
            else:
                bits = []
                if not part_ok:
                    bits.append('journal 里没有 PART_DONE')
                if not dra:
                    bits.append('缺 .dra')
                if not psm:
                    bits.append('缺 .psm')
                if not done:
                    bits.append('%ss 内没等到 BATCH_END' % timeout)
                result.message = '、'.join(bits)
            results.append(result)
        for pad in pads:
            target = out_dir / pad.name
            _copy_output(pad, target)
            for result in results:
                result.pads.append(target)
        # shape symbol 是库级资产（名字 fig_<padstack>），跟着引脚一起给到库里
        figures = sorted(work.glob('*.ssm'))
        for ssm in figures:
            target = out_dir / ssm.name
            _copy_output(ssm, target)
            for result in results:
                if target not in result.figures:
                    result.figures.append(target)
        return results
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


def convert_one(name, il_text, out_dir, **kwargs):
    """单件＝批量的一种特例，同样只起一次 Allegro。"""
    return convert_batch([(name, il_text)], out_dir, **kwargs)[0]


def convert_many(items, out_dir, **kwargs):
    """多个封装一次启动、一次跑完；Allegro 起不来时逐条返回失败而不是抛异常。"""
    try:
        return convert_batch(items, out_dir, **kwargs)
    except AllegroBatchError as exc:
        return [FootprintResult(name=name, ok=False, message=str(exc)) for name, _t in items]


def journal_errors(journal):
    """journal 里的 *Error* / ERROR 行，方便直接回给用户。"""
    return [line.strip() for line in journal.splitlines()
            if re.search(r'\*Error\*|^ERROR|Failed to open', line)]
