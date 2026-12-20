# -*- coding: utf-8 -*-
"""
腾讯云 SCF（Serverless 云函数）入口 · 武汉菜篮子全量抓取

为什么要有这个文件：
    发改委接口是裸 IP（58.48.136.167:7600），GitHub Actions 的机器在境外，
    连不上，所以云端只能跑 daily（只抓当天）。SCF 是国内 IP，能跑 full，
    可以把真实 52 周历史补齐。

执行流程：
    1. 从仓库拉最新 data.json 放到 /tmp，作为 full 的基准
       （full_fetch 里的 restore_fgj_items 依赖它，手里没基准会丢历史）
    2. 切到 /tmp 执行 full_fetch（fetch_data.py 用相对路径写 data.json）
    3. 校验产出，不合格就中止，绝不推脏数据
    4. 通过 GitHub Contents API 覆盖提交

环境变量（函数配置 → 环境变量）：
    GH_TOKEN   必填，fine-grained PAT，只需本仓库 Contents: Read and write
    GH_REPO    选填，默认 HUA179/wuhan-cailanzi
    GH_BRANCH  选填，默认 main
"""

import base64
import hashlib
import json
import math
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_DIR = "/tmp/cailanzi"

GH_TOKEN = os.environ.get("GH_TOKEN", "")
GH_REPO = os.environ.get("GH_REPO", "HUA179/wuhan-cailanzi")
GH_BRANCH = os.environ.get("GH_BRANCH", "main")
GH_PATH = "data.json"
API = "https://api.github.com/repos/%s/contents/%s" % (GH_REPO, GH_PATH)

# 产出校验阈值：低于这个条数说明抓取链路出了问题，宁可本次失败也不覆盖线上
MIN_ITEMS = 100
MIN_REAL = 30
MIN_BY_SOURCE = {
    "武汉市发改委": 30,
    "农业农村局·批发": 80,
    "全国参考": 15,
    "新发地·批发": 3,
}
MIN_NYNCJ_NON_BLANK = 50
# 历史丰度下限：52 周里至少 35 周非空才算完整历史（正常为 49~51 周），防止 9 周残缺历史蒙混推送
MIN_DENSE_WEEKS = 35
MIN_FGJ_DENSE_ITEMS = 25

# 本次运行的远端拉取状态（防 use_bundled 旧包与降级继承叠加回滚线上）
_PULL_WAS_REMOTE = False
_REMOTE_MAX_UPDATED = ""
_CST = timezone(timedelta(hours=8))
_NON_RETRYABLE_HTTP = (400, 401, 403, 404, 409, 422)


def _now_cst():
    return datetime.now(_CST).replace(tzinfo=None)


def _max_updated_of(items):
    best = ""
    for it in items or []:
        u = str(it.get("updated") or "")[:10]
        if len(u) == 10 and u > best:
            best = u
    return best


def _gh(url, method="GET", payload=None, retries=3):
    """GitHub API 调用，带指数退避重试。国内访问 GitHub 偶发超时是常态。"""
    last_err = None
    for i in range(retries):
        req = urllib.request.Request(url, method=method)
        req.add_header("Authorization", "Bearer %s" % GH_TOKEN)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "cailanzi-scf")
        if payload is not None:
            req.data = json.dumps(payload).encode("utf-8")
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            # 不可重试状态码（400/401/403/404/409/422）保留原始 HTTPError 直接抛出：
            #   - 401/403：令牌失效/权限不足，重试无意义，必须醒目报错；
            #   - 404：文件不存在，交给调用方；
            #   - 409/422：sha 过期，交给 push_data_json 重取一次再推。
            if e.code in (401, 403):
                print("[gh] [FATAL] GitHub 认证/权限失败 HTTP %s %s（请检查 GH_TOKEN 是否过期或权限不足）"
                      % (e.code, e.reason))
                raise
            if e.code in _NON_RETRYABLE_HTTP:
                raise
            last_err = "HTTP %s %s" % (e.code, e.reason)
            print("[gh] %s，第 %d 次失败" % (last_err, i + 1))
        except Exception as e:
            last_err = "%s: %s" % (type(e).__name__, e)
            print("[gh] %s，第 %d 次失败" % (last_err, i + 1))
        if i < retries - 1:
            time.sleep(3 * (i + 1))
    raise RuntimeError("GitHub API 连续 %d 次失败: %s（%s）" % (retries, url, last_err))


def use_bundled(reason):
    """
    拉不到远端基准时，回退到随代码打包的 data.json。

    为什么要有这层：国内访问 GitHub 偶发超时，如果因为拉基准失败就整次退出，
    发改委那边明明抓到了也白跑。打包里的 data.json 是上一次的完整快照，
    作为 full_fetch 的基准足够，不会丢历史。
    """
    bundled = os.path.join(CODE_DIR, GH_PATH)
    if not os.path.exists(bundled):
        print("[pull] %s，且包内无基准 data.json" % reason)
        return None
    shutil.copyfile(bundled, os.path.join(WORK_DIR, GH_PATH))
    size = os.path.getsize(bundled)
    print("[pull] %s，改用包内基准 data.json（%d 字节）" % (reason, size))
    return None


def pull_data_json():
    """拉远端最新 data.json 作为基准，返回文件 sha。"""
    global _PULL_WAS_REMOTE, _REMOTE_MAX_UPDATED
    _PULL_WAS_REMOTE = False
    _REMOTE_MAX_UPDATED = ""
    try:
        info = _gh("%s?ref=%s" % (API, GH_BRANCH))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return use_bundled("远端还没有 data.json")
        return use_bundled("拉取远端失败 HTTP %s" % e.code)
    except Exception as e:
        return use_bundled("拉取远端失败 %s" % type(e).__name__)
    raw = base64.b64decode(info["content"])
    with open(os.path.join(WORK_DIR, GH_PATH), "wb") as f:
        f.write(raw)
    _PULL_WAS_REMOTE = True
    try:
        _REMOTE_MAX_UPDATED = _max_updated_of(json.loads(raw.decode("utf-8")))
    except Exception:
        _REMOTE_MAX_UPDATED = ""
    print("[pull] 已拉取远端 data.json，%d 字节，sha=%s，maxUpdated=%s"
          % (len(raw), info["sha"][:8], _REMOTE_MAX_UPDATED or "-"))
    return info["sha"]


def current_sha():
    """推送前重新取一次远端 sha。走兜底基准时 sha 为空，缺了它会 422。"""
    try:
        return _gh("%s?ref=%s" % (API, GH_BRANCH), retries=2)["sha"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        return None
    except Exception:
        return None


def blob_sha(raw):
    """
    算 Git 的 blob sha：sha1("blob <字节数>\\0" + 内容)。

    这个算法的结果和 Contents API 返回的 "sha" 是同一口径，所以能拿来做
    「内容有没有变」的判据，而且纯本地计算，不额外发请求。
    """
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def push_data_json(sha):
    """
    把本地 data.json 写回仓库，返回是否真的产生了提交。

    为什么要先比 blob sha：
        Contents API 在「内容与远端完全一致」时不会报 422，而是老老实实造一个
        空提交（tree 和父提交一模一样）。发改委一天只发一次价，重复触发或周末
        无数据时就会天天留一条空提交，还连带触发一次 GitHub Pages 重建。
        所以内容没变就直接跳过，不发 PUT。
    """
    with open(os.path.join(WORK_DIR, GH_PATH), "rb") as f:
        raw = f.read()

    local_sha = blob_sha(raw)
    payload = {
        "message": "chore: SCF 全量更新菜价 %s" % _now_cst().strftime("%Y-%m-%d %H:%M"),
        "content": base64.b64encode(raw).decode("ascii"),
        "branch": GH_BRANCH,
    }
    if not sha:
        sha = current_sha()
        if sha:
            print("[push] 补取到远端 sha=%s" % sha[:8])
    if sha == local_sha:
        print("[push] 数据无变化（blob %s，%d 字节），跳过提交"
              % (local_sha[:8], len(raw)))
        return False
    if sha:
        payload["sha"] = sha
    try:
        res = _gh(API, method="PUT", payload=payload, retries=2)
    except urllib.error.HTTPError as e:
        # 409/422 = sha 过期（期间被别的流程改过），重取一次再推
        if e.code not in (409, 422):
            raise
        print("[push] sha 已过期（HTTP %s），重新取一次" % e.code)
        fresh = current_sha()
        if fresh == local_sha:
            print("[push] 远端已经是同一份内容（blob %s），跳过提交" % local_sha[:8])
            return False
        if fresh:
            payload["sha"] = fresh
        res = _gh(API, method="PUT", payload=payload, retries=2)
    print("[push] 已推送 data.json，新 sha=%s" % res["content"]["sha"][:8])
    return True


def verify(local_path):
    """落盘前的内容校验。任何一条不过都直接抛错，不推。"""
    with open(local_path, encoding="utf-8") as f:
        items = json.load(f)

    n = len(items)
    real = sum(1 for i in items if i.get("historyReal"))
    dated = sum(1 for i in items if i.get("historyDates"))
    bad_len = sum(1 for i in items
                  if len(i.get("historyDates") or []) != len(i.get("history") or []))
    by_source = {}
    fgj_dense = 0
    nyncj_dense = 0
    bad_price = []
    for it in items:
        src = it.get("source") or ""
        by_source[src] = by_source.get(src, 0) + 1
        non_null_w = sum(1 for v in (it.get("history") or []) if v is not None)
        if src == "武汉市发改委" and non_null_w >= MIN_DENSE_WEEKS:
            fgj_dense += 1
        if src == "农业农村局·批发" and non_null_w >= MIN_DENSE_WEEKS:
            nyncj_dense += 1
        cp = it.get("currentPrice")
        if not isinstance(cp, (int, float)) or not math.isfinite(cp) or cp <= 0:
            bad_price.append(it.get("name"))

    print("[check] %d 条 | historyReal %d | 有日期轴 %d | 日期与价格不等长 %d | 发改委完整历史 %d | 农业局完整历史 %d"
          % (n, real, dated, bad_len, fgj_dense, nyncj_dense))
    print("[check] 分源条数: %s" % by_source)

    if bad_price:
        raise RuntimeError("存在非法 currentPrice（%s），放弃推送" % "、".join(str(x) for x in bad_price[:5]))
    if n < MIN_ITEMS:
        raise RuntimeError("产出只有 %d 条（阈值 %d），明显异常，放弃推送" % (n, MIN_ITEMS))
    if real < MIN_REAL:
        raise RuntimeError("真实历史仅 %d 条（阈值 %d），发改委大概率没抓到，放弃推送"
                           % (real, MIN_REAL))
    for src, floor in MIN_BY_SOURCE.items():
        got = by_source.get(src, 0)
        if got < floor:
            raise RuntimeError("来源「%s」仅 %d 条（下限 %d），放弃推送" % (src, got, floor))
    if fgj_dense < MIN_FGJ_DENSE_ITEMS:
        raise RuntimeError("发改委完整历史品种（≥%d周）仅 %d 条（下限 %d），疑似周末/节假日采样异常，放弃推送"
                           % (MIN_DENSE_WEEKS, fgj_dense, MIN_FGJ_DENSE_ITEMS))
    if nyncj_dense < MIN_NYNCJ_NON_BLANK:
        raise RuntimeError("农业农村局完整历史（≥%d周）仅 %d 条（下限 %d），疑似降级清空或指数残缺，放弃推送"
                           % (MIN_DENSE_WEEKS, nyncj_dense, MIN_NYNCJ_NON_BLANK))
    if dated < n:
        raise RuntimeError("%d 条缺 historyDates，放弃推送" % (n - dated))
    if bad_len:
        raise RuntimeError("%d 条 historyDates 与 history 长度不一致，放弃推送" % bad_len)
    return n, real


def guard_against_rollback(local_path, fallback_sources):
    """防旧包兜底与降级继承叠加把旧数据回滚上线。"""
    if fallback_sources and not _PULL_WAS_REMOTE:
        raise RuntimeError(
            "未拉取到远端基准（使用了包内旧快照）且本轮触发了降级继承 %s，中止推送以防回滚线上"
            % fallback_sources
        )
    if _REMOTE_MAX_UPDATED:
        with open(local_path, encoding="utf-8") as f:
            items = json.load(f)
        cur_max = _max_updated_of(items)
        if cur_max and cur_max < _REMOTE_MAX_UPDATED:
            raise RuntimeError(
                "产出最新日期 %s 早于远端基准 %s，中止推送以防回滚线上"
                % (cur_max, _REMOTE_MAX_UPDATED)
            )


def main_handler(event, context):
    os.makedirs(WORK_DIR, exist_ok=True)
    os.chdir(WORK_DIR)                 # fetch_data 写相对路径 data.json，落到 /tmp
    if CODE_DIR not in sys.path:
        sys.path.insert(0, CODE_DIR)

    print("=== SCF 全量抓取开始 ===")
    if not GH_TOKEN:
        raise RuntimeError("缺少环境变量 GH_TOKEN，无法回写仓库")

    sha = pull_data_json()

    import fetch_data
    fetch_data.full_fetch()            # 直接调全量，绕开 main() 的 argv 解析

    local = os.path.join(WORK_DIR, GH_PATH)
    if not os.path.exists(local):
        raise RuntimeError("full_fetch 没有产出 data.json，放弃推送")

    n, real = verify(local)
    guard_against_rollback(local, getattr(fetch_data, "LAST_FALLBACK_SOURCES", []))
    pushed = push_data_json(sha)
    print("=== SCF 全量抓取完成 ===")
    return {"ok": True, "items": n, "historyReal": real, "pushed": pushed}


# 本地自测入口：python index.py --dry
# 只跑抓取和校验，不碰 GitHub，方便在本机验证逻辑
if __name__ == "__main__":
    if "--dry" in sys.argv:
        os.makedirs(WORK_DIR, exist_ok=True)
        os.chdir(WORK_DIR)
        if CODE_DIR not in sys.path:
            sys.path.insert(0, CODE_DIR)
        import fetch_data
        fetch_data.full_fetch()
        verify(os.path.join(WORK_DIR, GH_PATH))
        print("[dry] 校验通过，未推送")
    else:
        print("这是 SCF 入口文件，由云函数调用 main_handler；本地测试请加 --dry")
