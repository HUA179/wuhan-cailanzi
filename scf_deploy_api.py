#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
腾讯云 SCF 一键部署/巡检（不依赖 SDK，纯 TC3-HMAC-SHA256 直连 API）

做四件事：
  1. 自动找到菜篮子那个云函数（跨地域 ListFunctions 扫描）
  2. 上传新代码包（UpdateFunctionCode，内联 base64，保留环境变量 GH_TOKEN）
  3. 把定时触发器修正为 `0 5 10 * * * *`（7 段 Cron；触发器不能改，只能删了重建）
  4. 立刻触发一次，回读尾部日志验证是否真的在跑

凭据来源（按优先级）：
  环境变量 TENCENTCLOUD_SECRET_ID / TENCENTCLOUD_SECRET_KEY
  文件 scf_deploy.env（脚本同目录 / 当前目录 / 用户主目录），内容形如：
      TENCENTCLOUD_SECRET_ID=AKIDxxxxxxxx
      TENCENTCLOUD_SECRET_KEY=xxxxxxxx
  都没有则在终端里交互输入（本机运行，密钥不会离开这台机器）

用法：
  python scf_deploy_api.py                 # 只巡检：列出函数、触发器、Cron 是否正确
  python scf_deploy_api.py --apply         # 上传代码 + 修定时器
  python scf_deploy_api.py --apply --invoke # 上面两步 + 立刻跑一次并回读日志
  python scf_deploy_api.py --region ap-shanghai --function cailanzi   # 手动指定
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

HOST = "scf.tencentcloudapi.com"
ENDPOINT = f"https://{HOST}"
SERVICE = "scf"
VERSION = "2018-04-16"
TARGET_CRON = "0 5 10 * * * *"          # 秒 分 时 日 月 星期 年 -> 每天 10:05:00
REGION_CANDIDATES = [
    "ap-guangzhou", "ap-shanghai", "ap-beijing", "ap-chengdu",
    "ap-chongqing", "ap-nanjing", "ap-hongkong", "ap-shenzhen",
]
NAME_HINTS = ("cailanzi", "菜篮子", "cailan", "wuhan")


# ---------------------------------------------------------------- 凭据
def _load_env_file(path: str) -> dict:
    out = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def find_zip(here: str) -> str | None:
    """按优先级找部署包：根目录 scf_dist → scf_pack 老路径 → 任意浅层同名文件。"""
    cands = [
        os.path.join(here, "scf_dist", "cailanzi-scf.zip"),
        os.path.join(here, "scf_pack", "03-部署脚本", "wuhan-cailanzi", "scf_dist",
                     "cailanzi-scf.zip"),
        os.path.join(here, "scf_pack", "wuhan-cailanzi", "scf_dist", "cailanzi-scf.zip"),
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    for root, dirs, files in os.walk(here):
        dirs[:] = [d for d in dirs if d not in (".git", ".venv", "__pycache__", "node_modules")]
        if root.count(os.sep) - here.count(os.sep) > 4:
            dirs[:] = []
            continue
        if "cailanzi-scf.zip" in files:
            return os.path.join(root, "cailanzi-scf.zip")
    return None


def load_credentials() -> tuple[str, str, str]:
    sid = os.environ.get("TENCENTCLOUD_SECRET_ID", "").strip()
    skey = os.environ.get("TENCENTCLOUD_SECRET_KEY", "").strip()

    if not (sid and skey):
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (
            os.path.join(here, "scf_deploy.env"),
            os.path.join(os.getcwd(), "scf_deploy.env"),
            os.path.expanduser("~/scf_deploy.env"),
            os.path.expanduser("~/.workbuddy/scf_deploy.env"),
        ):
            if os.path.isfile(cand):
                env = _load_env_file(cand)
                sid = sid or env.get("TENCENTCLOUD_SECRET_ID", "")
                skey = skey or env.get("TENCENTCLOUD_SECRET_KEY", "")
                if sid and skey:
                    print(f"[凭据] 已从 {cand} 读取（内容不打印）")
                    return sid, skey, cand

    if not (sid and skey):
        import getpass
        print("[凭据] 未找到环境变量或 scf_deploy.env，请在此终端输入（输入内容不回显、不上传）")
        sid = input("  SecretId : ").strip()
        skey = getpass.getpass("  SecretKey: ").strip()
        if not (sid and skey):
            sys.exit("没有凭据，无法继续。")

    return sid, skey, "<环境变量/交互输入>"


# ---------------------------------------------------------------- TC3 签名
def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def call(action: str, params: dict, sid: str, skey: str, region: str) -> dict:
    payload = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
    ts = int(time.time())
    date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    ct = "application/json; charset=utf-8"

    canonical_headers = f"content-type:{ct}\nhost:{HOST}\nx-tc-action:{action.lower()}\n"
    signed_headers = "content-type;host;x-tc-action"
    hashed_payload = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    canonical_request = "\n".join(
        ["POST", "/", "", canonical_headers, signed_headers, hashed_payload]
    )

    scope = f"{date}/{SERVICE}/tc3_request"
    string_to_sign = "\n".join([
        "TC3-HMAC-SHA256",
        str(ts),
        scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])
    k = _hmac(("TC3" + skey).encode("utf-8"), date)
    k = _hmac(k, SERVICE)
    k = _hmac(k, "tc3_request")
    signature = hmac.new(k, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers = {
        "Authorization": (
            f"TC3-HMAC-SHA256 Credential={sid}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
        "Content-Type": ct,
        "Host": HOST,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(ts),
        "X-TC-Version": VERSION,
        "X-TC-Region": region,
    }

    r = requests.post(ENDPOINT, headers=headers, data=payload.encode("utf-8"), timeout=60)
    try:
        body = r.json()
    except ValueError:
        raise RuntimeError(f"{action} 返回非 JSON（HTTP {r.status_code}）：{r.text[:300]}")

    resp = body.get("Response", {})
    if "Error" in resp:
        err = resp["Error"]
        raise RuntimeError(f"{action} 失败：{err.get('Code')} · {err.get('Message')}")
    return resp


# ---------------------------------------------------------------- 发现函数
def find_function(sid: str, skey: str, want_region: str | None, want_name: str | None):
    regions = [want_region] if want_region else REGION_CANDIDATES
    found = []
    for region in regions:
        try:
            resp = call("ListFunctions", {"Limit": 100}, sid, skey, region)
        except RuntimeError as e:
            msg = str(e)
            if "AuthFailure" in msg or "Unauthorized" in msg:
                raise
            print(f"[扫描] {region}: {msg.split('：', 1)[-1][:80]}")
            continue
        for fn in resp.get("Functions", []) or []:
            name = fn.get("FunctionName", "")
            found.append({
                "region": region,
                "name": name,
                "namespace": fn.get("Namespace", "default"),
                "runtime": fn.get("Runtime", ""),
                "handler": fn.get("Handler", ""),
                "mod": fn.get("ModTime", ""),
                "size": fn.get("CodeSize", 0),
            })
        if want_name:
            for f in found:
                if f["name"] == want_name:
                    return f, found
        else:
            hits = [f for f in found if any(h in f["name"].lower() for h in NAME_HINTS)]
            if hits:
                hits.sort(key=lambda x: (len(x["name"]), x["name"]))
                return hits[0], found
    if want_name:
        raise RuntimeError(f"没找到名为 {want_name} 的函数")
    if found:
        listing = "\n".join(f"  - {f['region']}/{f['name']} ({f['runtime']})" for f in found)
        raise RuntimeError(f"无法自动判断哪个是菜篮子函数，请用 --function 指定。候选：\n{listing}")
    raise RuntimeError("所有候选地域都没列出函数，请确认凭据权限或地域")


# ---------------------------------------------------------------- 触发器
def list_triggers(fn: dict, sid: str, skey: str) -> list[dict]:
    resp = call("ListTriggers", {
        "FunctionName": fn["name"],
        "Namespace": fn["namespace"],
    }, sid, skey, fn["region"])
    return resp.get("Triggers", []) or []


def fix_triggers(fn: dict, sid: str, skey: str) -> None:
    triggers = list_triggers(fn, sid, skey)
    if not triggers:
        print("[触发器] 一个都没有 —— 正在新建定时触发器")
        _create_trigger(fn, sid, skey, "cailanzi-daily-1005")
        return

    for t in triggers:
        cron = (t.get("TriggerDesc") or "").strip()
        legacy = 5 if len(cron.split()) == 5 else 7
        print(f"[触发器] {t.get('TriggerName')}  Type={t.get('Type')}  Cron=`{cron}` "
              f"({legacy} 段)  Enable={t.get('Enable')}")

    need = [t for t in triggers
            if t.get("Type") == "timer" and (t.get("TriggerDesc") or "").strip() != TARGET_CRON]
    if not need:
        print(f"[触发器] 已是 {TARGET_CRON}，无需改动")
        return

    for t in need:
        old = (t.get("TriggerDesc") or "").strip()
        print(f"[触发器] 删除旧定时器 {t.get('TriggerName')}（原 Cron `{old}`）")
        call("DeleteTrigger", {
            "FunctionName": fn["name"],
            "Namespace": fn["namespace"],
            "TriggerName": t.get("TriggerName"),
            "Type": "timer",
        }, sid, skey, fn["region"])
        _create_trigger(fn, sid, skey, t.get("TriggerName") or "cailanzi-daily-1005")

    for t in list_triggers(fn, sid, skey):
        print(f"[触发器] 现在：{t.get('TriggerName')} `{t.get('TriggerDesc')}` "
              f"Enable={t.get('Enable')}")


def _create_trigger(fn: dict, sid: str, skey: str, name: str) -> None:
    call("CreateTrigger", {
        "FunctionName": fn["name"],
        "Namespace": fn["namespace"],
        "TriggerName": name,
        "Type": "timer",
        "TriggerDesc": TARGET_CRON,
        "Enable": "OPEN",
    }, sid, skey, fn["region"])
    print(f"[触发器] 已创建 {name} -> `{TARGET_CRON}`（每天 10:05:00）")


# ---------------------------------------------------------------- 上传代码
def update_code(fn: dict, zip_path: str, sid: str, skey: str) -> None:
    size = os.path.getsize(zip_path)
    with open(zip_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    print(f"[代码] 上传 {os.path.basename(zip_path)}（{size/1024/1024:.2f} MB / base64 "
          f"{len(b64)/1024/1024:.2f} MB）…  环境变量保持不变")
    resp = call("UpdateFunctionCode", {
        "FunctionName": fn["name"],
        "Namespace": fn["namespace"],
        "Code": {"ZipFile": b64},
        "Publish": False,
    }, sid, skey, fn["region"])
    print(f"[代码] 完成，ModTime={resp.get('ModTime', '?')}")


# ---------------------------------------------------------------- 触发验证
def invoke(fn: dict, sid: str, skey: str) -> None:
    print("[验证] 立刻同步触发一次（最长等 5 分钟）…")
    resp = call("InvokeFunction", {
        "FunctionName": fn["name"],
        "Namespace": fn["namespace"],
        "InvocationType": "RequestResponse",
        "LogType": "Tail",
    }, sid, skey, fn["region"])

    result = resp.get("Result", {}) or {}
    if result.get("ErrMsg"):
        print(f"[验证] 函数报错：{result.get('ErrMsg')}")

    log = result.get("Log", "") or ""
    if log:
        try:
            log = base64.b64decode(log).decode("utf-8", "replace")
        except Exception:
            pass
        print("[验证] 尾部日志 ————")
        for line in log.rstrip().splitlines()[-40:]:
            print("   " + line)
        print("[验证] ———— 日志结束")
    else:
        print("[验证] 没有返回日志（可能日志投递延迟），去控制台看最近一次调用")

    ret = result.get("RetMsg", "")
    if ret:
        print(f"[验证] 返回值：{ret[:500]}")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="上传代码 + 修定时器")
    ap.add_argument("--invoke", action="store_true", help="再触发一次做验证")
    ap.add_argument("--region")
    ap.add_argument("--function")
    ap.add_argument("--zip")
    ap.add_argument("--skip-trigger", action="store_true", help="只传代码，不动触发器")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    zip_path = args.zip or find_zip(here)
    if zip_path is None:
        print("[代码] 没找到 cailanzi-scf.zip，先跑 build_scf_zip.py --fast")
        return 2

    sid, skey, src = load_credentials()
    print(f"[凭据] SecretId={sid[:6]}…{sid[-4:]}  来源={src}")

    fn, all_fns = find_function(sid, skey, args.region, args.function)
    print(f"[函数] 命中 {fn['region']} / {fn['namespace']} / {fn['name']}  "
          f"Runtime={fn['runtime']}  Handler={fn['handler']}  上次改动={fn['mod']}  "
          f"包大小={fn['size']}")
    if len(all_fns) > 1:
        print("[函数] 该账号下还有：" + "、".join(
            f"{f['region']}/{f['name']}" for f in all_fns if f is not fn))

    triggers = list_triggers(fn, sid, skey)
    if not triggers:
        print("[触发器] 当前没有任何触发器 —— 每天 10:05 不会有人跑！")
    for t in triggers:
        cron = (t.get("TriggerDesc") or "").strip()
        flag = "OK" if cron == TARGET_CRON else "需修正"
        print(f"[触发器] {t.get('TriggerName')}  `{cron}`  {len(cron.split())} 段  "
              f"Enable={t.get('Enable')}  -> {flag}")

    if not args.apply:
        print("\n巡检完毕。要真正动手加 --apply（传代码）+ 可选 --invoke（跑一次验证）。")
        return 0

    if not os.path.isfile(zip_path):
        print(f"[代码] 找不到 {zip_path}，先跑 build_scf_zip.py --fast")
        return 2

    update_code(fn, zip_path, sid, skey)
    if not args.skip_trigger:
        fix_triggers(fn, sid, skey)
    if args.invoke:
        time.sleep(5)
        invoke(fn, sid, skey)

    print("\n全部完成。日常自检：每天 10:06 看仓库是否多一条 `chore: SCF 全量更新菜价`。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as e:
        print(f"\n[失败] {e}")
        sys.exit(1)
    except requests.RequestException as e:
        print(f"\n[失败] 网络异常：{e}")
        sys.exit(1)
