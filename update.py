#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 服务器增量备份系统 - 一键更新脚本（跨平台 · 纯下载覆盖）。

设计要点：
  - **纯 Python 全标准库**：只用 urllib / zipfile / threading，Windows / macOS / Linux
    都能直接 `python update.py` 运行，不依赖 git。
  - **只走下载覆盖**：拉取 GitHub 最新源码 ZIP 解压后合并覆盖到项目目录。
  - **data/ 绝不覆盖、绝不删除**：`data/` 是本系统的运行期数据（SQLite 元数据、
    DuckDB 日志、restic 仓库、密码文件、会话密钥），整棵目录在覆盖与清理两个环节
    都被强制跳过；即使新版本里带了同名文件也不会写入。
  - **自动删除多余文件**：覆盖只新增/覆盖，随后以新版清单为准，删除「GitHub 上已删除」
    的文件与目录；`data/`、`.git`、虚拟环境、本地启动脚本等在保护名单中，永不删除。
  - **多线程同时测速**：所有镜像并发探测，单镜像 2 秒超时，整体测速 ≤ 2 秒。
  - **固定版本下载**：先取分支最新 commit SHA，再下载不可变的 `<sha>` 归档，
    避免镜像/CDN 缓存导致「更新后反而退回旧版本」。
  - **可预演**：`--dry-run` 只打印将覆盖与将删除的内容，不改动任何文件。

用法:
    python update.py                  # 直接更新（无交互确认）
    python update.py --dry-run        # 只预演，不写盘
    python update.py --branch dev     # 指定分支（默认 main，失败回退 master）
    python update.py --no-pip         # 不执行 pip install
    python update.py --quiet          # 不打印日志（也可设 RB_UPDATE_QUIET=1）

退出码：0 成功 / 1 失败 / 2 参数或环境问题。
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime

# ── 配置 ──────────────────────────────────────────────────────────────
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
GITHUB_REPO = 'kute0213/bhxz-restic-backup'
DEFAULT_BRANCH = 'main'
FALLBACK_BRANCHES = ['main', 'master']
REQUIREMENTS_FILE = os.path.join(PROJECT_ROOT, 'requirements.txt')

USER_AGENT = 'Mozilla/5.0 (compatible; ResticBackup-Updater/1.0)'

PRINT_LOGS = True

# 测速：单镜像探测超时 & 整个测速阶段总预算（秒）
MIRROR_TIMEOUT = 2.0
SPEEDTEST_BUDGET = 2.0
PROBE_BYTES = 128 * 1024
DOWNLOAD_TIMEOUT = 120
ATOM_TIMEOUT = 8

# 新版源码必须包含的标记文件 / 目录，缺失说明压缩包不对，直接放弃该镜像
REQUIRED_MARKERS = ('cli.py', 'requirements.txt', 'app/settings.py')

# 覆盖时整体跳过的根级内容（运行期数据 / 本地配置，绝不覆盖）
EXCLUDE_ROOT = {
    'data', '.uploads',
    '.git', '.gitignore',
    '.venv', 'venv', 'env', 'ENV',
    '.env', '.env.local', '.env.example',
    '.trae', '.vscode', '.idea',
    '__pycache__', '.pytest_cache',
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
# data/ 是本系统的备份与运行数据，一旦误删等于丢失备份仓库与仓库密码。
PROTECTED_PATHS = {
    'data', 'data/config', 'data/db', 'data/logs', 'data/repos',
    'data/passwords', 'data/temp', 'data/exports', 'data/cache',
    '.uploads',
    '.git', '.venv', 'venv', 'env', 'ENV',
    '.env', '.env.local', '.env.example',
    '.trae', '.vscode', '.idea',
    'start.bat', 'start.ps1', 'start.sh',
}
PROTECTED_NAMES = {'__pycache__', '.pytest_cache', '.DS_Store', 'Thumbs.db'}

# ── 镜像源（URL 模板） ────────────────────────────────────────────────
_GH_ARCHIVE = 'https://github.com/{repo}/archive/refs/heads/{branch}.zip'
_GH_CODELOAD = 'https://codeload.github.com/{repo}/zip/refs/heads/{branch}'
_GH_API_COMMIT = 'https://api.github.com/repos/{repo}/commits/{branch}'
_GH_COMMITS_ATOM = 'https://github.com/{repo}/commits/{branch}.atom'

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
]

_HOST_MIRRORS = [
    'https://kkgithub.com/',
    'https://hub.nuaa.cf/',
]


def build_mirrors():
    """构造镜像列表 [(显示名, URL 模板)]，模板统一用 {repo} / {branch} 占位。"""
    mirrors = [('GitHub 官方', _GH_ARCHIVE), ('GitHub codeload', _GH_CODELOAD)]
    for prefix in _PREFIX_PROXIES:
        mirrors.append((prefix.rstrip('/').replace('https://', ''), prefix + _GH_ARCHIVE))
    for host in _HOST_MIRRORS:
        mirrors.append((host.rstrip('/').replace('https://', ''), host + '{repo}/archive/refs/heads/{branch}.zip'))
    return mirrors


def build_url(template, branch):
    return template.format(repo=GITHUB_REPO, branch=urllib.parse.quote(branch, safe=''))


def fetch_latest_commit(branch):
    """查询分支最新 commit SHA（失败返回 None）。"""
    quoted = urllib.parse.quote(branch, safe='')
    atom_url = _GH_COMMITS_ATOM.format(repo=GITHUB_REPO, branch=quoted)
    try:
        req = urllib.request.Request(atom_url, headers={'User-Agent': USER_AGENT})
        with urllib.request.urlopen(req, timeout=ATOM_TIMEOUT) as resp:
            text = resp.read(65536).decode('utf-8', 'ignore')
        match = re.search(r'Grit::Commit/([0-9a-f]{40})', text)
        if match:
            return match.group(1)
    except Exception:
        pass

    api_url = _GH_API_COMMIT.format(repo=GITHUB_REPO, branch=quoted)
    try:
        req = urllib.request.Request(
            api_url,
            headers={'User-Agent': USER_AGENT, 'Accept': 'application/vnd.github+json'},
        )
        with urllib.request.urlopen(req, timeout=ATOM_TIMEOUT) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        sha = str((data or {}).get('sha') or '')
        return sha if len(sha) == 40 and all(c in '0123456789abcdef' for c in sha) else None
    except Exception:
        return None


def sha_url_template(template, sha):
    """把分支模板换成固定 commit 模板；镜像不支持时返回 None。"""
    if 'archive/refs/heads/{branch}.zip' in template:
        return template.replace('archive/refs/heads/{branch}.zip', 'archive/' + sha + '.zip')
    if 'zip/refs/heads/{branch}' in template:
        return template.replace('zip/refs/heads/{branch}', 'zip/' + sha)
    return None


# ── 终端输出（编码安全 + 静默开关） ────────────────────────────────────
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

_QUIET = False


def _configure_output():
    global _QUIET
    env = os.environ.get('RB_UPDATE_QUIET', '').strip().lower()
    _QUIET = (not PRINT_LOGS) or env in ('1', 'true', 'yes', 'on') or '--quiet' in sys.argv or '-q' in sys.argv
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except Exception:
            pass


def _encodable(text):
    try:
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        text.encode(encoding)
        return True
    except Exception:
        return False


def _out(text='', end='\n'):
    if _QUIET:
        return
    try:
        sys.stdout.write(text + end)
        sys.stdout.flush()
    except Exception:
        pass


_configure_output()
BAR_FILLED = '█' if _encodable('█') else '#'
BAR_EMPTY = '░' if _encodable('░') else '-'


def log(msg, color=NC):
    if _QUIET:
        return
    line = f'[{datetime.now().strftime("%H:%M:%S")}] {msg}'
    if color and sys.stdout.isatty():
        line = f'{color}{line}{NC}'
    try:
        print(line)
        sys.stdout.flush()
    except Exception:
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
    try:
        barrier.wait(timeout=SPEEDTEST_BUDGET)
    except Exception:
        return

    name, template = mirror
    url = build_url(template, branch)
    try:
        started = time.monotonic()
        req = urllib.request.Request(
            url, headers={'User-Agent': USER_AGENT, 'Range': f'bytes=0-{PROBE_BYTES - 1}'}
        )
        resp = urllib.request.urlopen(req, timeout=MIRROR_TIMEOUT)
        try:
            data = resp.read(PROBE_BYTES)
        finally:
            resp.close()
        elapsed = max(time.monotonic() - started, 1e-6)
        if not data:
            results[index] = None
            return
        results[index] = {
            'name': name,
            'template': template,
            'url': url,
            'bytes': len(data),
            'elapsed': elapsed,
            'speed': len(data) / elapsed,
            'is_zip': data[:2] == b'PK',
        }
    except Exception:
        results[index] = None


def speedtest(branch):
    mirrors = build_mirrors()
    log(f'正在同时测速 {len(mirrors)} 个镜像源（整体超时 {SPEEDTEST_BUDGET:.0f} 秒）...', CYAN)
    barrier = threading.Barrier(len(mirrors))
    results = [None] * len(mirrors)
    threads = []
    started = time.monotonic()

    for index, mirror in enumerate(mirrors):
        thread = threading.Thread(
            target=_probe, args=(index, mirror, barrier, results, branch), daemon=True
        )
        thread.start()
        threads.append(thread)

    deadline = started + SPEEDTEST_BUDGET
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        thread.join(remaining)

    used = time.monotonic() - started
    available = [item for item in results if item]
    available.sort(key=lambda item: (item['is_zip'], item['speed']), reverse=True)
    log(f'测速完成，用时 {used:.2f} 秒，可用镜像 {len(available)} 个', GREEN if available else RED)
    return available


# ── 下载与解压 ────────────────────────────────────────────────────────
def _print_progress(got, total, speed):
    if _QUIET:
        return
    done = int(got * 20 / total) if total > 0 else 0
    bar = BAR_FILLED * done + BAR_EMPTY * (20 - done)
    if total > 0:
        text = f'  {bar} {got * 100 // total:3d}%  {got // 1024}KB/{total // 1024}KB  {speed / 1024:.0f}KB/s'
    else:
        text = f'  {bar}  {got // 1024}KB  {speed / 1024:.0f}KB/s'
    try:
        sys.stdout.write('\r' + text)
        sys.stdout.flush()
    except Exception:
        pass


def download_zip(url, dest):
    """下载 ZIP 并做魔数 / CRC 校验，返回 (ok, error)。"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
        resp = urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT)
    except Exception as exc:
        return False, f'连接失败: {exc}'

    try:
        code = resp.getcode()
        if code != 200:
            return False, f'HTTP {code}'
        total = int(resp.headers.get('Content-Length') or 0)
        got = 0
        started = time.monotonic()
        with open(dest, 'wb') as handle:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                handle.write(chunk)
                got += len(chunk)
                _print_progress(got, total, got / max(time.monotonic() - started, 1e-6))
        _out()
    except Exception as exc:
        _out()
        return False, f'下载中断: {exc}'
    finally:
        resp.close()

    if got == 0:
        return False, '下载内容为空'

    with open(dest, 'rb') as handle:
        if handle.read(2) != b'PK':
            return False, '返回内容非 ZIP（镜像可能返回错误页）'

    try:
        with zipfile.ZipFile(dest, 'r') as zf:
            bad = zf.testzip()
        if bad is not None:
            return False, f'压缩包损坏: {bad}'
    except zipfile.BadZipFile as exc:
        return False, f'压缩包无法解析: {exc}'

    return True, ''


def _find_source_dir(extract_dir):
    """定位解压后的项目根目录（兼容外层 `repo-<sha>/` 结构）。"""
    for entry in os.listdir(extract_dir):
        full = os.path.join(extract_dir, entry)
        if os.path.isdir(full) and _looks_like_project(full):
            return full
    if _looks_like_project(extract_dir):
        return extract_dir
    return None


def _looks_like_project(path):
    return all(os.path.exists(os.path.join(path, marker)) for marker in REQUIRED_MARKERS)


# ── 覆盖与清理 ────────────────────────────────────────────────────────
def _skip(name):
    if name in SKIP_NAMES:
        return True
    return name.lower().endswith(SKIP_SUFFIX)


def _protected(rel):
    """相对路径（posix 风格）是否受保护，绝不参与覆盖与清理。"""
    if rel in PROTECTED_PATHS:
        return True
    parts = rel.split('/')
    if parts[0] in PROTECTED_PATHS:
        return True
    return parts[-1] in PROTECTED_NAMES


def _has_protected_child(rel):
    prefix = rel + '/'
    return any(item.startswith(prefix) for item in PROTECTED_PATHS)


def _merge_copy(src, dst, rel='', dry_run=False, stats=None):
    """合并覆盖：同名覆盖，目标多余文件先保留（由 _prune_tree 统一清理）。"""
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
        source = os.path.join(src, entry)
        target = os.path.join(dst, entry)
        if os.path.isdir(source):
            _merge_copy(source, target, child_rel, dry_run, stats)
        else:
            if not dry_run:
                if os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=True)
                shutil.copy2(source, target)
            stats['copied'] += 1
    return stats


def _rm_path(path):
    try:
        if os.path.isdir(path):
            count = sum(len(files) for _, _, files in os.walk(path))
            shutil.rmtree(path, ignore_errors=True)
            return count
        os.remove(path)
        return 1
    except OSError:
        return 0


def _prune_tree(src_dir, dst_dir, rel='', dry_run=False, removed=None):
    """删除新版中已不存在的文件/目录；data/ 等保护路径绝不触碰。"""
    removed = removed if removed is not None else []
    try:
        names = os.listdir(dst_dir)
    except OSError:
        return removed

    for name in names:
        child_rel = f'{rel}/{name}' if rel else name
        if _skip(name) or _protected(child_rel):
            continue
        target = os.path.join(dst_dir, name)
        source = os.path.join(src_dir, name)
        if os.path.isdir(target):
            if os.path.isdir(source) or _has_protected_child(child_rel):
                _prune_tree(source, target, child_rel, dry_run, removed)
            else:
                removed.append(child_rel)
                if not dry_run:
                    _rm_path(target)
        elif not os.path.exists(source):
            removed.append(child_rel)
            if not dry_run:
                _rm_path(target)
    return removed


def apply_update(src_dir, dry_run=False):
    """合并覆盖新代码，再清理 GitHub 上已删除的文件；返回 (覆盖数, 删除列表)。"""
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


# ── 依赖安装 ──────────────────────────────────────────────────────────
def install_requirements():
    if not os.path.isfile(REQUIREMENTS_FILE):
        return
    log('正在检查 Python 依赖...', CYAN)
    devnull = subprocess.DEVNULL if _QUIET else None
    try:
        code = subprocess.call(
            [sys.executable, '-m', 'pip', 'install', '-r', REQUIREMENTS_FILE, '--quiet'],
            cwd=PROJECT_ROOT,
            stdout=devnull,
            stderr=devnull,
        )
    except Exception:
        code = -1
    if code == 0:
        log('依赖检查完成', GREEN)
    else:
        log('依赖安装存在警告（通常不影响运行）', YELLOW)


# ── 主流程 ────────────────────────────────────────────────────────────
def parse_args(argv):
    branch = DEFAULT_BRANCH
    dry_run = False
    no_pip = False
    for index, arg in enumerate(argv):
        if arg in ('--branch', '-b') and index + 1 < len(argv):
            branch = argv[index + 1]
        elif arg.startswith('--branch='):
            branch = arg.split('=', 1)[1]
        elif arg == '--dry-run':
            dry_run = True
        elif arg == '--no-pip':
            no_pip = True
    branches = [branch]
    for item in FALLBACK_BRANCHES:
        if item not in branches:
            branches.append(item)
    return branches, dry_run, no_pip


def update_via_download(ranked, branches, dry_run):
    if not ranked:
        log('无可用镜像源，更新终止', RED)
        return False

    log(f'首选镜像: {ranked[0]["name"]}（{ranked[0]["speed"] / 1024:.0f}KB/s）', GREEN)
    if len(ranked) > 1:
        log('备用镜像: ' + ', '.join(item['name'] for item in ranked[1:4]), YELLOW)

    tmp_dir = tempfile.mkdtemp(prefix='rb_update_')
    zip_path = os.path.join(tmp_dir, 'update.zip')
    try:
        sha = fetch_latest_commit(branches[0])
        if sha:
            log(f'锁定最新提交: {sha[:8]}（固定版本，避免镜像缓存旧代码）', GREEN)
        else:
            log('未能获取最新提交，改用分支归档（可能受镜像缓存影响）', YELLOW)

        for index, item in enumerate(ranked):
            targets = []
            if sha:
                template = sha_url_template(item['template'], sha)
                if template:
                    targets.append((build_url(template, branches[0]), f'{item["name"]}（固定版本）'))
            for branch in branches:
                targets.append((build_url(item['template'], branch), f'{item["name"]}（分支 {branch}）'))

            for url, label in targets:
                log(f'尝试下载 [{index + 1}/{len(ranked)}] {label}', CYAN)
                ok, err = download_zip(url, zip_path)
                if not ok:
                    log(f'  失败: {err}', YELLOW)
                    continue

                extract_dir = os.path.join(tmp_dir, 'extracted')
                if os.path.isdir(extract_dir):
                    shutil.rmtree(extract_dir, ignore_errors=True)
                os.makedirs(extract_dir, exist_ok=True)
                with zipfile.ZipFile(zip_path, 'r') as zf:
                    zf.extractall(extract_dir)

                src_dir = _find_source_dir(extract_dir)
                if not src_dir:
                    log('  解压后未找到有效项目目录（缺 cli.py / app/settings.py），换下一个源', YELLOW)
                    continue

                copied, removed = apply_update(src_dir, dry_run=dry_run)
                if not dry_run:
                    append_update_log(
                        f'updated repo={GITHUB_REPO} sha={sha or "branch"} copied={copied} removed={len(removed)}'
                    )
                return True

        log('所有镜像与分支均下载失败，请检查网络后重试', RED)
        return False
    except Exception as exc:
        log(f'更新失败: {exc}', RED)
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    _out()
    log('╔══════════════════════════════════════════════════╗', CYAN)
    log('║   备份系统 - 一键更新（data/ 永不覆盖）           ║', CYAN)
    log('╚══════════════════════════════════════════════════╝', CYAN)
    log(f'项目目录: {PROJECT_ROOT}')
    log(f'仓库: {GITHUB_REPO}')
    _out()

    branches, dry_run, no_pip = parse_args(sys.argv[1:])
    if dry_run:
        log('当前为预演模式：只显示将覆盖与将删除的内容，不修改任何文件', YELLOW)

    ranked = speedtest(branches[0])
    if not ranked:
        log('无法连接到任何镜像源，请检查网络后重试', RED)
        return False

    if not update_via_download(ranked, branches, dry_run):
        return False

    if dry_run:
        log('预演结束，未做任何修改', GREEN)
        return True

    _out()
    if not no_pip:
        install_requirements()

    _out()
    log('╔══════════════════════════════════════════════════╗', GREEN)
    log('║   更新完成！data/ 未被改动                        ║', GREEN)
    log('╚══════════════════════════════════════════════════╝', GREEN)
    log('提示：请重启面板进程使新代码生效（NSSM: nssm restart ResticBackup）', YELLOW)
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
