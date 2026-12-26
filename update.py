#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 服务器增量备份系统 - 一键更新脚本（跨平台 · 纯下载覆盖）。

设计要点：
  - **纯 Python 全平台兼容**：仅依赖标准库（urllib / zipfile / threading），
    Windows / macOS / Linux 双击或 `python update.py` 均可直接运行，不依赖 git。
  - **只走下载覆盖**：直接把 GitHub 最新源码 ZIP 解压后覆盖到项目，
    不使用 git，也不用停服务。
  - **data/ 绝不覆盖、绝不删除**：`data/` 是本系统的运行期数据（SQLite 元数据、
    DuckDB 日志、restic 仓库、密码文件、会话密钥），整棵目录在覆盖与清理两个环节
    都被强制跳过；即使新版本里带了同名文件也不会写入。
  - **自动清理已删除文件**：覆盖只会新增/覆盖，随后按新版清单删除「GitHub 上已
    删除」的文件与目录；`data/`、`.uploads/` 等运行期数据在保护名单中，强制跳过。
  - **多线程同时测速**：所有镜像同时发起探测，单个镜像 2 秒超时，
    整个测速环节最大 2 秒（用屏障同步起跑 + 统一截止时间收敛）。
    若所有镜像测得的速度都是 0 或返回非 ZIP，会自动重新测速（最多重试 3 轮）。
  - **镜像路径正确拼接**：每个镜像声明自己的 URL 模板（前缀型代理 / 主机替换型 /
    官方直连），统一用 `{repo}` / `{branch}` 占位符拼接，杜绝路径拼错。
  - **始终下载最新版本**：直接下载分支归档，不再查询 commit SHA；
    请求携带 `Cache-Control: no-cache`，尽量避免镜像 / CDN 返回缓存旧包。
  - **失败不降级回退**：只用测速最快的合法镜像下载一次，不切换其它镜像、
    不回退其它分支；任何一步失败都「完全重新执行」整轮流程（重新测速 + 重新下载），
    默认**无限重试**并带退避等待，直到成功或手动 Ctrl+C 中止。
  - **依赖安装支持 uv**：优先 `uv pip install --python <当前解释器>`，
    其次 `python -m pip`，最后 `ensurepip` 自举，兼容 `uv run python update.py`
    以及虚拟环境里没有 pip 的精简 Python。
  - **镜像注册表可扩展**：`DIRECT_PROVIDERS` / `_PREFIX_PROXIES` / `_HOST_MIRRORS`
    三类入口统一展开成「带 `{repo}` / `{branch}` 的模板」，新增镜像只加一行。

用法:
    python update.py                 # 直接更新（无确认）
    python update.py --dry-run       # 只预演：打印将覆盖 / 将删除的内容，不写盘
    python update.py --branch dev    # 指定分支（默认 main，失败不会回退其它分支）
    python update.py --no-pip        # 不执行依赖安装
    python update.py --quiet         # 不在终端打印任何日志（也可设 RB_UPDATE_QUIET=1）
"""

import os
import sys
import time
import shutil
import zipfile
import tempfile
import threading
import subprocess
import urllib.request
import urllib.parse
from datetime import datetime

# ── 配置 ──────────────────────────────────────────────────────────────
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
GITHUB_REPO = 'kute0213/bhxz-restic-backup'
DEFAULT_BRANCH = 'main'
REQUIREMENTS_FILE = os.path.join(PROJECT_ROOT, 'requirements.txt')

USER_AGENT = 'Mozilla/5.0 (compatible; ResticBackup-Updater/2.0)'

# 设置：是否在终端打印任何日志。改为 False 可让脚本完全静默（适合面板托管，
# 避免 GBK 控制台编码问题），命令行 `--quiet` 或环境变量 RB_UPDATE_QUIET=1
# 可临时覆盖该设置。无论是否静默，退出码仍然有效：0 成功，非 0 失败。
PRINT_LOGS = True

# 测速：单个镜像探测超时 & 整个测速阶段总预算（秒）
MIRROR_TIMEOUT = 2.0
SPEEDTEST_BUDGET = 2.0
# 所有镜像测速结果不可用时，单轮测速内部的重测轮数（外层主流程本身是无限重试）
SPEEDTEST_ATTEMPTS = 3
# 主流程重试轮数：None 表示无限重试（默认），仅在测试 / 特殊场景下传入有限值
UPDATE_ATTEMPTS = None
# 每轮失败后的退避等待（秒）：按轮次线性递增，封顶 RETRY_BACKOFF_MAX
RETRY_BACKOFF_BASE = 2.0
RETRY_BACKOFF_MAX = 15.0
# 探测时读取的字节数（用于计算下载速度，避免拉取整个压缩包）
PROBE_BYTES = 128 * 1024
# 正式下载时的单次 socket 超时（大文件较宽松）
DOWNLOAD_TIMEOUT = 120

# 新版源码必须包含的标记文件 / 目录，缺失说明压缩包不对，直接放弃该镜像
REQUIRED_MARKERS = ('cli.py', 'requirements.txt', 'app/settings.py')

# 覆盖时整体跳过的根级内容（运行期数据 / 本地配置，绝不覆盖）
EXCLUDE_ROOT = {
    'data', '.uploads',
    '.git', '.gitignore',
    '.venv', 'venv', 'env', 'ENV',
    '.env', '.env.local', '.env.example',
    '.trae', '.vscode', '.idea',
    'start.bat', 'start.ps1', 'start.sh',
}

# 任意层级跳过的缓存 / 垃圾文件名
SKIP_NAMES = {'__pycache__', '.pytest_cache', '.DS_Store', 'Thumbs.db'}

# 任意层级跳过的文件后缀（本地生成物，不能当成代码覆盖或清理）
SKIP_SUFFIX = (
    '.pyc', '.pyo', '.so', '.swp', '.swo', '.zip', '.log',
    '.db', '.db-journal', '.db-wal', '.db-shm',
    '.sqlite', '.sqlite3', '.duckdb', '.duckdb.wal', '.duckdb.bak',
)

# 清理「GitHub 上已删除的文件」时**绝不删除**的路径（相对项目根，posix 风格）。
# data/ 是本系统的备份与运行数据，一旦误删等于丢失备份仓库与仓库密码；
# 它们本来就不在仓库里，不能被当成「新版已删除」而误删。
PROTECTED_PATHS = {
    'data', 'data/config', 'data/db', 'data/logs', 'data/repos',
    'data/passwords', 'data/temp', 'data/exports', 'data/cache',
    '.uploads',
    '.git', '.venv', 'venv', 'env', 'ENV',
    '.env', '.env.local', '.env.example',
    '.trae', '.vscode', '.idea',
    'start.bat', 'start.ps1', 'start.sh',
}
# 任意层级都不删除的目录 / 文件名
PROTECTED_NAMES = {'__pycache__', '.pytest_cache', '.DS_Store', 'Thumbs.db'}

# ── 镜像源注册表 ──────────────────────────────────────────────────────
# 统一用 `{repo}` / `{branch}` 占位符描述归档路径，三种接入方式：
#   1) 官方直连：完整 URL 模板；
#   2) 前缀代理：`<代理前缀> + 官方归档 URL`；
#   3) 主机替换：把 github.com 换成镜像域名。
# 新增镜像只需往对应列表追加一行，build_mirrors() 会自动展开成探测任务。
_GH_ARCHIVE = 'https://github.com/{repo}/archive/refs/heads/{branch}.zip'
_GH_CODELOAD = 'https://codeload.github.com/{repo}/zip/refs/heads/{branch}'

# 官方 / 直连型：直接给出完整模板
DIRECT_PROVIDERS = [
    ('GitHub 官方', _GH_ARCHIVE),
    ('GitHub codeload', _GH_CODELOAD),
]

# 前缀型代理：在其后拼接完整 GitHub 归档地址
_PREFIX_PROXIES = [
    'https://ghproxy.net/',
    'https://ghfast.top/',
    'https://gh-proxy.com/',
    'https://ghproxy.cc/',
    'https://mirror.ghproxy.com/',
    'https://github.moeyy.xyz/',
    'https://gh.llkk.cc/',
    'https://gh.ddlc.top/',
    'https://hub.gitmirror.com/',
    'https://ghproxy.1888866.xyz/',
    'https://slink.ltd/',
    'https://ghps.cc/',
    'https://gh-proxy.net/',
    'https://github.boki.moe/',
    'https://gh.h233.eu.org/',
    'https://ghproxy.imciel.com/',
    'https://gh.jasonzeng.dev/',
    'https://gh-proxy.ygxz.in/',
    'https://gh.xxooo.cf/',
    'https://ghproxy.cfd/',
    'https://ghfile.geekertao.top/',
    'https://cf.ghproxy.cc/',
    'https://gh.6yit.com/',
    'https://gh-proxy.1024520.xyz/',
    'https://ghp.ci/',
    'https://gh-proxy.kkgithub.com/',
    'https://gh.xxooo.eu.org/',
    'https://gh-proxy.cf/',
    'https://cors.isteed.cc/',
    'https://gh.sixyin.com/',
    'https://ghproxy.googlegnu.com/',
    'https://gh.301l.com/',
    'https://ghproxy.crazypeace.net/',
]

# 主机替换型镜像：直接替换 github.com 主机
_HOST_MIRRORS = [
    'https://kkgithub.com/',
    'https://hub.nuaa.cf/',
    'https://hub.fastgit.xyz/',
    'https://ghproxy.189862.xyz/',
]


def build_mirrors():
    """展开镜像注册表，返回 [(显示名, URL 模板), ...]。

    三种接入方式最终都归一为「带 `{repo}` / `{branch}` 占位符的完整模板」，
    下游探测与下载只依赖模板，无需关心镜像来源，扩展新镜像无需改任何逻辑。
    """
    mirrors = list(DIRECT_PROVIDERS)
    seen = {template for _, template in mirrors}
    for prefix in _PREFIX_PROXIES:
        template = prefix + _GH_ARCHIVE
        if template in seen:
            continue
        seen.add(template)
        mirrors.append((prefix.rstrip('/').replace('https://', ''), template))
    for host in _HOST_MIRRORS:
        template = host + '{repo}/archive/refs/heads/{branch}.zip'
        if template in seen:
            continue
        seen.add(template)
        mirrors.append((host.rstrip('/').replace('https://', ''), template))
    return mirrors


def build_url(template, branch):
    """按模板拼接下载 URL（正确转义 repo / branch）。"""
    return template.format(
        repo=GITHUB_REPO,
        branch=urllib.parse.quote(branch, safe=''),
    )


# ── 终端颜色（Windows 兼容） ──────────────────────────────────────────
def _enable_ansi():
    if sys.platform == 'win32':
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
        except Exception:
            pass


_enable_ansi()
GREEN = '\033[0;32m'
YELLOW = '\033[1;33m'
CYAN = '\033[0;36m'
RED = '\033[0;31m'
NC = '\033[0m'


# ── 终端输出（编码安全 + 全局静默开关） ────────────────────────────────
_QUIET = False


def _configure_output():
    """初始化终端输出：处理 Windows GBK 编码，并读取静默开关。

    中文 Windows 控制台默认是 GBK（cp936），无法编码 ``░`` / ``█`` 等字符，
    直接输出会抛 ``UnicodeEncodeError`` 并中断更新。这里保留控制台原有编码
    （保证中文可读），只把错误处理策略改为 ``replace``，让不支持的字符降级
    为 ``?`` 而不是异常；进度条字符另按编码能力自动选择 ASCII 版本。
    """
    global _QUIET

    env = os.environ.get('RB_UPDATE_QUIET', '').strip().lower()
    _QUIET = (not PRINT_LOGS) or env in ('1', 'true', 'yes', 'on') \
        or '--quiet' in sys.argv or '-q' in sys.argv

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except Exception:
            # 非文本流 / 旧版本 Python 不支持 reconfigure 时忽略
            pass


def _encodable(text):
    """判断当前输出编码能否表示指定字符。"""
    try:
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        text.encode(encoding)
        return True
    except Exception:
        return False


def _out(text='', end='\n'):
    """统一的终端输出入口（静默模式下直接丢弃）。"""
    if _QUIET:
        return
    try:
        sys.stdout.write(text + end)
        sys.stdout.flush()
    except Exception:
        pass


_configure_output()

# 进度条字符：GBK 控制台不支持 ░/█ 时退回 ASCII
BAR_FILLED = '█' if _encodable('█') else '#'
BAR_EMPTY = '░' if _encodable('░') else '-'


def log(msg, color=NC):
    """带时间戳的日志输出（静默模式下不输出）。"""
    if _QUIET:
        return
    ts = datetime.now().strftime('%H:%M:%S')
    line = f'[{ts}] {msg}'
    if color and sys.stdout.isatty():
        line = f'{color}{line}{NC}'
    try:
        print(line)
        sys.stdout.flush()
    except Exception:
        # 极端情况下（编码 / 管道已关闭）也不能让日志本身中断更新
        pass


def append_update_log(message):
    """把更新结果写入 data/logs/update.log，便于静默运行后追溯（不回写 data 其它内容）。"""
    try:
        log_dir = os.path.join(PROJECT_ROOT, 'data', 'logs')
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, 'update.log'), 'a', encoding='utf-8') as handle:
            handle.write(f'{datetime.now().isoformat(timespec="seconds")} {message}\n')
    except OSError:
        pass


# ── 多线程测速 ────────────────────────────────────────────────────────
def _probe(index, mirror, barrier, results, branch):
    """探测单个镜像：下载速度 + 内容合法性（是否 PK 开头的 ZIP）。"""
    try:
        barrier.wait(timeout=SPEEDTEST_BUDGET)
    except Exception:
        return

    name, template = mirror
    url = build_url(template, branch)
    try:
        start = time.monotonic()
        req = urllib.request.Request(url, headers={
            'User-Agent': USER_AGENT,
            'Range': f'bytes=0-{PROBE_BYTES - 1}',
            # 探测也要求最新内容，避免镜像缓存旧包后再拿去下载
            'Cache-Control': 'no-cache',
            'Pragma': 'no-cache',
        })
        resp = urllib.request.urlopen(req, timeout=MIRROR_TIMEOUT)
        try:
            data = resp.read(PROBE_BYTES)
        finally:
            resp.close()
        elapsed = max(time.monotonic() - start, 1e-6)
        if not data:
            results[index] = None
            return
        results[index] = {
            'name': name,
            'template': template,               # 保留模板，便于切换分支时重建 URL
            'url': url,
            'bytes': len(data),
            'elapsed': elapsed,
            'speed': len(data) / elapsed,       # bytes/s
            'is_zip': data[:2] == b'PK',        # 是否为合法 ZIP 内容
        }
    except Exception:
        results[index] = None


def speedtest(branch):
    """并发探测全部镜像，返回按速度降序排列的可用镜像列表。

    整个测速环节被限制在 SPEEDTEST_BUDGET 秒内：所有线程经屏障同时起跑，
    主线程按统一截止时间 join，超时线程（守护线程）直接放弃。
    """
    mirrors = build_mirrors()
    log(f'正在同时测速 {len(mirrors)} 个镜像源（超时 {SPEEDTEST_BUDGET:.0f} 秒）...', CYAN)

    barrier = threading.Barrier(len(mirrors))
    results = [None] * len(mirrors)
    threads = []
    start = time.monotonic()

    for i, mirror in enumerate(mirrors):
        t = threading.Thread(
            target=_probe,
            args=(i, mirror, barrier, results, branch),
            daemon=True,
        )
        t.start()
        threads.append(t)

    deadline = start + SPEEDTEST_BUDGET
    for t in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        t.join(remaining)

    used = time.monotonic() - start
    available = [r for r in results if r]
    # 能返回合法 ZIP 的优先，其次按速度降序
    available.sort(key=lambda r: (r['is_zip'], r['speed']), reverse=True)
    zip_count = sum(1 for r in available if r['is_zip'])
    log(f'测速完成，用时 {used:.2f} 秒，有响应 {len(available)} 个，'
        f'合法 ZIP {zip_count} 个', GREEN if zip_count else RED)
    return available


def _usable(results):
    """筛出「探测到合法 ZIP 且速度 > 0」的镜像，按速度降序返回。

    镜像返回 HTML 错误页时 ``is_zip`` 为 False，直接拿去下载必然失败
    （日志里的「返回内容非 ZIP」），所以这里在候选阶段就剔除。
    """
    usable = [r for r in results if r and r.get('is_zip') and r.get('speed', 0) > 0]
    usable.sort(key=lambda r: r['speed'], reverse=True)
    return usable


def speedtest_with_retry(branch, attempts=SPEEDTEST_ATTEMPTS):
    """测速；没有「速度 > 0 且返回合法 ZIP」的镜像时自动重新测速。

    网络抖动、镜像临时限速时常出现「连接成功但速度为 0」，或者镜像返回 HTML
    错误页。这里最多重试 ``attempts`` 轮，仍无可用镜像时返回空列表，由主流程
    重新执行整轮更新（无限重试）。
    """
    attempts = max(1, int(attempts))
    for round_no in range(1, attempts + 1):
        usable = _usable(speedtest(branch))
        if usable:
            return usable
        if round_no < attempts:
            log('没有速度大于 0 且返回合法 ZIP 的镜像，正在重新测速'
                f'（第 {round_no + 1}/{attempts} 轮）...', YELLOW)
    log('本轮未探测到可用镜像（速度均为 0 或返回非 ZIP）', YELLOW)
    return []


# ── 进度显示（下载 / 解压共用） ────────────────────────────────────────
def _fmt_size(n):
    """把字节数格式化为易读单位（B / KB / MB / GB）。"""
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f}{unit}' if unit == 'B' else f'{n:.1f}{unit}'
        n /= 1024
    return f'{n:.1f}GB'


def _print_progress(got, total, speed):
    if _QUIET:
        return
    done = int(got * 20 / total) if total > 0 else 0
    bar = BAR_FILLED * done + BAR_EMPTY * (20 - done)
    if total > 0:
        text = f'  {bar} {got * 100 // total:3d}%  {_fmt_size(got)}/{_fmt_size(total)}  {_fmt_size(speed)}/s'
    else:
        text = f'  {bar}  {_fmt_size(got)}  {_fmt_size(speed)}/s'
    try:
        sys.stdout.write('\r' + text)
        sys.stdout.flush()
    except Exception:
        pass


# ── 下载与校验 ────────────────────────────────────────────────────────
def download_zip(url, dest):
    """下载 ZIP 并做基础校验，返回 (success, error_msg)。"""
    try:
        req = urllib.request.Request(url, headers={
            'User-Agent': USER_AGENT,
            # 要求最新内容：避免镜像 / CDN 直接返回缓存的旧 ZIP
            'Cache-Control': 'no-cache',
            'Pragma': 'no-cache',
        })
        resp = urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT)
    except Exception as e:
        return False, f'连接失败: {e}'

    try:
        code = resp.getcode()
        if code != 200:
            return False, f'HTTP {code}'
        total = int(resp.headers.get('Content-Length') or 0)
        got = 0
        started = time.monotonic()
        with open(dest, 'wb') as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                elapsed = max(time.monotonic() - started, 1e-6)
                _print_progress(got, total, got / elapsed)
        _out()
    except Exception as e:
        _out()
        return False, f'下载中断: {e}'
    finally:
        resp.close()

    if got == 0:
        return False, '下载内容为空'

    # ZIP 魔数校验：镜像返回 HTML 错误页时在此拦截
    with open(dest, 'rb') as f:
        if f.read(2) != b'PK':
            return False, '返回内容非 ZIP（镜像可能返回错误页）'

    # 压缩包完整性校验（CRC）
    try:
        with zipfile.ZipFile(dest, 'r') as zf:
            bad = zf.testzip()
        if bad is not None:
            return False, f'压缩包损坏: {bad}'
    except zipfile.BadZipFile as e:
        return False, f'压缩包无法解析: {e}'

    return True, ''


def _find_source_dir(extract_dir):
    """定位解压后的项目根目录（兼容有无外层 `<repo>-<branch>/` 两种结构）。"""
    for entry in os.listdir(extract_dir):
        full = os.path.join(extract_dir, entry)
        if os.path.isdir(full) and _looks_like_project(full):
            return full
    if _looks_like_project(extract_dir):
        return extract_dir
    return None


def _looks_like_project(path):
    """新版源码必须同时包含 cli.py / requirements.txt / app/settings.py。"""
    return all(os.path.exists(os.path.join(path, marker)) for marker in REQUIRED_MARKERS)


# ── 文件同步（合并覆盖 + 清理已删除） ────────────────────────────────
def _skip(name):
    """判断是否跳过该文件 / 目录名。"""
    if name in SKIP_NAMES:
        return True
    if name.lower().endswith(SKIP_SUFFIX):
        return True
    return False


def _protected(rel):
    """判断相对路径（posix 风格）是否受保护、绝不参与覆盖与清理。"""
    if rel in PROTECTED_PATHS:
        return True
    parts = rel.split('/')
    if parts[0] in PROTECTED_PATHS:
        return True
    return parts[-1] in PROTECTED_NAMES


def _has_protected_child(rel):
    """rel 之下是否存在受保护路径（用于避免整目录删除时误删保护内容）。"""
    prefix = rel + '/'
    return any(p.startswith(prefix) for p in PROTECTED_PATHS)


def _merge_copy(src, dst, rel='', dry_run=False, stats=None):
    """把 src 目录内容合并覆盖到 dst：同名覆盖，目标多余文件先保留。

    采用「合并」而非「删除后重建」，可保留 node_modules、venv 等运行期产物；
    目标多余文件由 ``_prune_tree`` 统一清理。
    """
    stats = stats if stats is not None else {'copied': 0, 'skipped': 0}
    if not os.path.isdir(dst):
        if not dry_run:
            os.makedirs(dst, exist_ok=True)
    for entry in os.listdir(src):
        child_rel = f'{rel}/{entry}' if rel else entry
        if entry in EXCLUDE_ROOT and not rel:
            stats['skipped'] += 1
            continue
        if _skip(entry) or _protected(child_rel):
            stats['skipped'] += 1
            continue
        s = os.path.join(src, entry)
        d = os.path.join(dst, entry)
        if os.path.isdir(s):
            _merge_copy(s, d, child_rel, dry_run, stats)
        else:
            if not dry_run:
                if os.path.isdir(d):
                    shutil.rmtree(d, ignore_errors=True)
                shutil.copy2(s, d)
            stats['copied'] += 1
    return stats


def _rm_path(path):
    """删除文件或目录，返回删除的文件数（失败返回 0）。"""
    try:
        if os.path.isdir(path):
            n = sum(len(files) for _, _, files in os.walk(path))
            shutil.rmtree(path, ignore_errors=True)
            return n
        os.remove(path)
        return 1
    except OSError:
        return 0


def _prune_tree(src_dir, dst_dir, rel='', dry_run=False, removed=None):
    """递归清理 dst_dir 中「新版 src_dir 已不存在」的文件与目录。

    合并覆盖只会新增/覆盖，无法反映「GitHub 上已删除」，此函数负责补齐：
      - `data/` 等运行期数据在 PROTECTED_PATHS 中被强制跳过，绝不触碰
      - 任意层级的 SKIP_NAMES / SKIP_SUFFIX 命中项同样跳过
      - 新版已移除的目录会被整棵删除；但若其下仍有受保护路径，
        则改为递归清理，保证保护内容不被连带删除
    返回被删除（或预演将删除）的相对路径列表。
    """
    removed = removed if removed is not None else []
    try:
        names = os.listdir(dst_dir)
    except OSError:
        return removed

    for name in names:
        child_rel = f'{rel}/{name}' if rel else name
        if _skip(name) or _protected(child_rel):
            continue
        d = os.path.join(dst_dir, name)
        s = os.path.join(src_dir, name)
        if os.path.isdir(d):
            if os.path.isdir(s) or _has_protected_child(child_rel):
                # 新版无此目录但目录内有需保护的内容：递归清理，保留保护项
                _prune_tree(s, d, child_rel, dry_run, removed)
            else:
                removed.append(child_rel)
                if not dry_run:
                    _rm_path(d)
        elif not os.path.exists(s):
            removed.append(child_rel)
            if not dry_run:
                _rm_path(d)
    return removed


def apply_update(src_dir, dry_run=False):
    """把新代码合并覆盖到项目目录（保留运行期数据），并清理已在 GitHub 删除的文件。

    返回 (覆盖文件数, 被删除 / 将删除的相对路径列表)。
    """
    action = '预演覆盖' if dry_run else '正在覆盖'
    log(f'{action}项目文件（data/ 已整体跳过）...', CYAN)
    stats = _merge_copy(src_dir, PROJECT_ROOT, '', dry_run)
    log(f'覆盖完成：{stats["copied"]} 个文件，跳过 {stats["skipped"]} 项', GREEN)

    removed = _prune_tree(src_dir, PROJECT_ROOT, '', dry_run)
    if dry_run:
        preview = removed[:20]
        if preview:
            log(f'预演将删除 {len(removed)} 个文件：', YELLOW)
            for item in preview:
                log(f'  - {item}', YELLOW)
            if len(removed) > len(preview):
                log(f'  ... 其余 {len(removed) - len(preview)} 个未列出', YELLOW)
        else:
            log('预演无需删除任何文件', GREEN)
    else:
        log(f'已清理 {len(removed)} 个 GitHub 上已删除的文件' if removed else '无过时文件需要清理', GREEN)
    return stats['copied'], removed


# ── 依赖安装（uv → pip → ensurepip） ──────────────────────────────────
def _find_uv():
    """定位 uv 可执行文件；找不到返回 None。

    `uv run python update.py` 时 uv 通常已在 PATH 里；某些面板只把 uv 放在
    用户目录或虚拟环境 Scripts 目录，这里一并兜底查找。
    """
    found = shutil.which('uv')
    if found:
        return found

    bin_dir = os.path.dirname(sys.executable)
    candidates = [
        os.path.join(bin_dir, 'uv.exe' if os.name == 'nt' else 'uv'),
        os.path.join(os.path.dirname(bin_dir), 'bin', 'uv'),
        os.path.expanduser(os.path.join('~', '.local', 'bin', 'uv.exe' if os.name == 'nt' else 'uv')),
        os.path.expanduser(os.path.join('~', '.cargo', 'bin', 'uv.exe' if os.name == 'nt' else 'uv')),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _run_quiet(cmd):
    """静默执行命令，返回退出码（异常返回 -1）。"""
    devnull = subprocess.DEVNULL if _QUIET else None
    try:
        return subprocess.call(cmd, cwd=PROJECT_ROOT, stdout=devnull, stderr=devnull)
    except Exception:
        return -1


def install_requirements():
    """安装 / 更新 Python 依赖，返回是否成功。

    依次尝试：uv（兼容 `uv run` 与纯 venv）→ `python -m pip` →
    `ensurepip` 自举后再用 pip。这样即使虚拟环境里没有 pip（Windows 精简
    venv 常见）也能装上依赖，不再只是打印一条「警告」了事。
    """
    if not os.path.isfile(REQUIREMENTS_FILE):
        return True
    log('正在检查 Python 依赖...', CYAN)

    uv = _find_uv()
    if uv:
        # --python 指向当前解释器，确保装进运行本脚本的同一个环境
        if _run_quiet([uv, 'pip', 'install', '--python', sys.executable,
                       '-r', REQUIREMENTS_FILE, '-q']) == 0:
            log('依赖已通过 uv 同步完成', GREEN)
            return True
        log('uv 安装依赖失败，改用 pip 重试', YELLOW)

    if _run_quiet([sys.executable, '-m', 'pip', 'install',
                   '-r', REQUIREMENTS_FILE, '--quiet']) == 0:
        log('依赖检查完成', GREEN)
        return True

    log('当前环境缺少 pip，尝试用 ensurepip 自举', YELLOW)
    if _run_quiet([sys.executable, '-m', 'ensurepip', '--upgrade']) == 0:
        if _run_quiet([sys.executable, '-m', 'pip', 'install',
                       '-r', REQUIREMENTS_FILE, '--quiet']) == 0:
            log('依赖检查完成', GREEN)
            return True

    log('依赖安装失败：请安装 uv（推荐）或修复 pip 后重新运行', RED)
    return False


# ── 主流程 ────────────────────────────────────────────────────────────
def parse_args(argv):
    """解析参数：--branch <名称> / --dry-run / --no-pip。

    只返回单个分支名：不再自动回退到 main / master，失败后由主流程整轮重来。
    """
    branch = DEFAULT_BRANCH
    dry_run = False
    no_pip = False
    for i, arg in enumerate(argv):
        if arg in ('--branch', '-b') and i + 1 < len(argv):
            branch = argv[i + 1]
        elif arg.startswith('--branch='):
            branch = arg.split('=', 1)[1]
        elif arg == '--dry-run':
            dry_run = True
        elif arg == '--no-pip':
            no_pip = True
    return branch, dry_run, no_pip


def update_via_download(ranked, branch, dry_run=False):
    """用测速最快的镜像下载并覆盖。

    不做任何失败回退：只尝试一次首选镜像，失败即返回 False，
    由主流程「完全重新执行」（重新测速 + 重新下载）。
    """
    usable = _usable(ranked)
    if not usable:
        log('无可用镜像源（速度均为 0 或返回非 ZIP），本轮放弃', RED)
        return False

    item = usable[0]
    log(f'使用镜像: {item["name"]} ({_fmt_size(item["speed"])}/s)', GREEN)

    tmp_dir = tempfile.mkdtemp(prefix='rb_update_')
    zip_path = os.path.join(tmp_dir, 'update.zip')
    try:
        # 始终下载分支最新归档，无需先查询 commit SHA
        url = build_url(item['template'], branch)
        log(f'尝试下载（分支 {branch}）：{item["name"]}', CYAN)
        ok, err = download_zip(url, zip_path)
        if not ok:
            log(f'  下载失败: {err}', YELLOW)
            return False

        extract_dir = os.path.join(tmp_dir, 'extracted')
        os.makedirs(extract_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path, 'r') as zf:
            zf.extractall(extract_dir)

        src_dir = _find_source_dir(extract_dir)
        if not src_dir:
            log('  解压后未找到有效项目目录（缺 cli.py / app/settings.py），换下一个源', YELLOW)
            return False

        copied, removed = apply_update(src_dir, dry_run=dry_run)
        if not dry_run:
            append_update_log(
                f'updated repo={GITHUB_REPO} branch={branch} copied={copied} removed={len(removed)}'
            )
        return True
    except Exception as e:
        log(f'更新失败: {e}', RED)
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _wait(seconds):
    """退避等待（独立成函数，便于测试时替换为不等待）。"""
    if seconds > 0:
        time.sleep(seconds)


def main(max_rounds=None):
    """更新主流程。

    ``max_rounds`` 为 None（默认，取 UPDATE_ATTEMPTS）时无限重试；
    传入整数则最多执行该轮数，便于测试与特殊场景。
    """
    _out()
    log('╔══════════════════════════════════════════════╗', CYAN)
    log('║   备份系统 - 一键更新（data/ 永不覆盖）       ║', CYAN)
    log('╚══════════════════════════════════════════════╝', CYAN)
    log(f'项目目录: {PROJECT_ROOT}')
    log(f'仓库: {GITHUB_REPO}')
    _out()

    branch, dry_run, no_pip = parse_args(sys.argv[1:])
    if dry_run:
        log('当前为预演模式：只显示将覆盖与将删除的内容，不修改任何文件', YELLOW)

    if max_rounds is None:
        # 预演只跑一轮：失败直接返回，不做无限重试
        max_rounds = 1 if dry_run else UPDATE_ATTEMPTS
    if max_rounds is None:
        log('失败将无限重试，按 Ctrl+C 可随时中止', CYAN)

    # 失败不回退到其它镜像 / 分支：任何一步失败都「完全重新执行」整轮流程，
    # 即重新测速（镜像排名可能变化）后再次下载，直到成功。
    attempt = 0
    updated = False
    while True:
        attempt += 1
        if max_rounds is not None and attempt > max_rounds:
            log(f'已完整执行 {max_rounds} 轮仍失败，请检查网络后重试', RED)
            return False

        if attempt > 1:
            delay = min(RETRY_BACKOFF_MAX, RETRY_BACKOFF_BASE * (attempt - 1))
            _out()
            log(f'第 {attempt - 1} 次执行失败，{delay:.0f} 秒后完全重新执行'
                f'（第 {attempt} 轮，Ctrl+C 可中止）...', YELLOW)
            _wait(delay)

        # 1. 多线程同时测速（无可用镜像时自动重新测速）
        ranked = speedtest_with_retry(branch)
        if not ranked:
            log('本轮未探测到可用镜像', RED)
            continue

        # 2. 下载并覆盖
        if update_via_download(ranked, branch, dry_run=dry_run):
            updated = True
            break
        log('本轮下载失败', YELLOW)

    if not updated:
        return False

    if dry_run:
        _out()
        log('预演结束，未做任何修改', GREEN)
        return True

    # 3. 安装依赖（uv 优先）
    _out()
    deps_ok = True
    if not no_pip:
        deps_ok = install_requirements()

    _out()
    log('╔══════════════════════════════════════════════╗', GREEN)
    log('║     更新完成！data/ 未被改动                  ║', GREEN)
    log('╚══════════════════════════════════════════════╝', GREEN)
    if not deps_ok:
        log('注意：依赖未安装成功，请安装 uv 或修复 pip 后重启', RED)
    log('提示: 请重启面板进程使新代码生效（NSSM: nssm restart ResticBackup）', YELLOW)
    _out()
    return True


if __name__ == '__main__':
    try:
        sys.exit(0 if main() else 1)
    except KeyboardInterrupt:
        _out()
        log('已取消更新', YELLOW)
        sys.exit(0)
    except Exception as exc:
        log(f'更新失败: {exc}', RED)
        if not _QUIET:
            import traceback
            traceback.print_exc()
        sys.exit(1)
