# -*- coding: utf-8 -*-
"""
重打 SCF 部署包：wuhan-cailanzi/scf_dist/cailanzi-scf.zip

为什么需要它（踩过的坑）：
    SCF 的 Python 3.9 运行在 CentOS 7 上，ssl 模块编译自 OpenSSL 1.0.2k。
    urllib3 2.x 硬性要求 OpenSSL 1.1.1+，一旦装进去，函数一 import requests 就炸：
        ImportError: urllib3 v2 only supports OpenSSL 1.1.1+
    所以这里把 urllib3 钉在 1.26.x（纯 Python，无 OpenSSL 版本要求）。

用法：
    python build_scf_zip.py          # 重装依赖并打包
    python build_scf_zip.py --fast   # 跳过 pip，只用现有 scf_build 目录重打 zip

打完 deploy_scf.py 会自动用它（路径固定）。
"""

import os
import shutil
import subprocess
import sys
import zipfile

# 脚本放在项目根目录：SRC 就是根目录；REPO 只是放依赖和产物的 staging 目录。
# 历史坑：早期脚本在 scf_pack/ 里并从 staging 复制源码，改了根目录代码却打进旧副本，
# 云端一直跑旧版。现在从 SRC 取源码，scf_pack/ 也不再被 git 忽略本脚本。
SRC = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(SRC, "scf_pack", "03-部署脚本", "wuhan-cailanzi")
BUILD = os.path.join(REPO, "scf_build")
DIST = os.path.join(REPO, "scf_dist")
ZIP = os.path.join(DIST, "cailanzi-scf.zip")
ROOT_FILES = ["index.py", "fetch_data.py", "requirements.txt", "data.json"]
# 城市配置与抓取模块是包，必须整个目录带进去（fetch_data 靠 import 它们）
ROOT_DIRS = ["cities", "sources"]

# 版本全部钉死：requests 2.32 允许 urllib3<3，pip 默认会挑 2.x（就是它把函数搞挂的）
DEPS = [
    "requests==2.32.5",
    "urllib3==1.26.20",
    "beautifulsoup4==4.13.5",
    "soupsieve==2.6",
    "pypinyin==0.55.0",
]


def log(m):
    print("[build] %s" % m, flush=True)


def install_deps():
    # 必须显式走 pypi.org：国内镜像的多平台 binary 索引不全，
    # 传了 --platform 却查不到 charset_normalizer，直接报 "from versions: none"
    cmd = [sys.executable, "-m", "pip", "install",
           "--index-url", "https://pypi.org/simple",
           "--target", BUILD,
           "--platform", "manylinux2014_x86_64",
           "--python-version", "39",
           "--implementation", "cp",
           "--abi", "cp39",
           "--only-binary=:all:",
           "--upgrade", "--no-cache-dir", "--quiet"]
    cmd += DEPS
    log("下载 Linux/Py3.9 轮子：%s" % ", ".join(DEPS))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-2000:])
        print(r.stderr[-3000:])
        raise SystemExit("pip 安装失败")


def verify():
    """三条硬检查：urllib3 版本、有没有 cp39 的 .so、有没有混进 Windows 二进制"""
    vf = os.path.join(BUILD, "urllib3", "_version.py")
    if not os.path.exists(vf):
        raise SystemExit("包里没有 urllib3")
    ver = ""
    for line in open(vf, encoding="utf-8"):
        if line.startswith("__version__"):
            # 1.26.x 写成 __version__ = "1.26.20"（双引号），别用 split 引号硬切
            import re as _re
            m = _re.search(r"""['"]([^'"]+)['"]""", line)
            if m:
                ver = m.group(1)
            break
    if not ver.startswith("1.26"):
        raise SystemExit("urllib3 版本是 %s，必须是 1.26.x —— 否则 SCF 里 import 直接炸" % ver)

    so, win, bad = [], [], []
    for root, dirs, files in os.walk(BUILD):
        # pip --target 在 Windows 上会生成 bin/*.exe 启动器，SCF 里用不到，直接忽略
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "bin")]
        for f in files:
            p = os.path.join(root, f)
            if f.endswith(".so"):
                so.append(f)
                if "cpython-39" not in f:
                    bad.append(f)
            elif f.endswith((".pyd", ".exe", ".dll")):
                win.append(f)
    if win:
        raise SystemExit("混进了 Windows 二进制：%s" % win[:3])
    if bad:
        raise SystemExit("有非 cp39 的 .so：%s" % bad[:3])
    log("依赖校验通过：urllib3 %s，cp39 的 .so %d 个，无 Windows 二进制" % (ver, len(so)))


def pack():
    missing = [f for f in ROOT_FILES if not os.path.exists(os.path.join(SRC, f))]
    if missing:
        raise SystemExit("仓库里缺文件：%s" % missing)
    for f in ROOT_FILES:
        shutil.copy2(os.path.join(SRC, f), os.path.join(BUILD, f))

    for d in ROOT_DIRS:
        src = os.path.join(SRC, d)
        if not os.path.isdir(src):
            raise SystemExit("仓库里缺目录：%s/" % d)
        dst = os.path.join(BUILD, d)
        if os.path.exists(dst):
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        log("打入模块目录 %s/（%d 个 .py）"
            % (d, len([x for x in os.listdir(dst) if x.endswith(".py")])))

    os.makedirs(DIST, exist_ok=True)
    if os.path.exists(ZIP):
        os.remove(ZIP)

    n, skipped = 0, 0
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(BUILD):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "bin")]
            for f in files:
                if f.endswith((".pyc", ".pyo")) or f.startswith("."):
                    skipped += 1
                    continue
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, BUILD).replace("\\", "/"))
                n += 1
    size = os.path.getsize(ZIP)
    log("打包完成：%.2f MB / %d 文件（跳过 %d 个缓存）" % (size / 1048576, n, skipped))
    log("路径：%s" % ZIP)

    import hashlib
    log("核心源码 MD5 摘要：")
    check_files = list(ROOT_FILES)
    for d in ROOT_DIRS:
        dd = os.path.join(SRC, d)
        for fn in sorted(os.listdir(dd)):
            if fn.endswith(".py"):
                check_files.append(d + "/" + fn)
    with zipfile.ZipFile(ZIP, "r") as z:
        for rel in check_files:
            with open(os.path.join(SRC, rel), "rb") as f:
                src_md5 = hashlib.md5(f.read()).hexdigest()
            zip_md5 = hashlib.md5(z.read(rel)).hexdigest()
            mark = "OK" if src_md5 == zip_md5 else "MISMATCH"
            log("  [%s] %-28s %s" % (mark, rel, zip_md5[:12]))
            if mark != "OK":
                raise SystemExit("zip 内 %s 与根目录不一致！" % rel)


def main():
    fast = "--fast" in sys.argv
    if not fast:
        if os.path.exists(BUILD):
            log("清空旧构建目录 %s" % BUILD)
            shutil.rmtree(BUILD)
        os.makedirs(BUILD, exist_ok=True)
        install_deps()
    else:
        log("--fast：跳过 pip，直接用现有 scf_build")
    verify()
    pack()


if __name__ == "__main__":
    main()
