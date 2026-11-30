#!/usr/bin/env python3
"""fetch_issues.py —— 从 GitHub 拉取 issue 元数据缓存（精简字段，不含 body）

设计（与 issue_filter.py 配套，见 docs/guide/issue-ingest-pipeline.md）：
  - 只拉元数据（number/title/comments/closed_at/labels/state_reason），**不含 body**——
    body 是最大字段，评估候选时才按需单条取（gh api issues/<n>），拉取本身不占 context
  - 拉取是无状态动作，结果即缓存（JSON），后续 issue_filter.py 做硬过滤
  - 两个源：GitHub 走 `gh api`；GitCode 走 GitCode CLI 的 `api`（`gitcode` 或 `gc`，
    登录态/环境 token 由 CLI 自己解析；未装或未登录时如实报错，不回落到网页）
  - 输出同一份缓存字段，issue_filter.py 不感知来源

用法：
  python3 scripts/fetch_issues.py --repo vllm-project/vllm-ascend --state closed \
    --labels triaged --since 2026-08-27T00:00:00Z --output /tmp/issues.json
  python3 scripts/fetch_issues.py --repo vllm-project/vllm-ascend \
    --issues 2767,3444,8359 --output /tmp/picked.json
  python3 scripts/fetch_issues.py --host gitcode --repo cann/ops-nn --state closed \
    --labels bug-report --output /tmp/ops-nn-issues.json

`--issues` 只取指定编号（迁移外部 skill、回访已知问题这类「人已经挑好」的场景），
与 label / since 池过滤互斥；`--state` 对按编号取没有作用（编号本身决定 open/closed）。
输出与池拉取同一份精简缓存，后续 issue_filter.py 照常过滤。
"""
import argparse
import json
import shutil
import subprocess
from _cli import main_entry


def gh_api(url: str) -> list:
    """gh api --paginate：对返回数组的 API 自动合并所有页为一个大数组"""
    out = subprocess.run(
        ["gh", "api", url, "--paginate"],
        capture_output=True, text=True, check=True,
        encoding="utf-8", errors="replace")
    return json.loads(out.stdout)


def gh_api_one(url: str) -> dict:
    """gh api 取单条 issue：失败时给出编号级提示，不静默退回空结果。"""
    proc = subprocess.run(
        ["gh", "api", url], capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise SystemExit(
            f"gh api 取 {url} 失败（exit {proc.returncode}）：{tail[-1] if tail else '无输出'}；"
            "核对编号是否正确、仓库是否可访问，不要据此认定「没有 issue」")
    try:
        return json.loads(proc.stdout)
    except Exception:
        raise SystemExit(f"gh api 返回的不是 JSON：{url}")


def _gitcode_bin() -> str:
    for name in ("gitcode", "gc"):
        if shutil.which(name):
            return name
    raise SystemExit(
        "GitCode 通道未就绪：没找到 gitcode / gc CLI。先装并登录——"
        "npx -y atomgit-cli@latest install，然后 gitcode auth login --web；"
        "已配 GITCODE_TOKEN 但没装 CLI 时，本脚本仍需要 CLI 作为 API 入口。")


def gitcode_api(path: str) -> list:
    """GitCode CLI 的 `api` 子命令：一次取一页，按 per_page 循环合并。

    GitCode 的字段与 GitHub 不同（number 是字符串、labels 是对象数组、没有
    state_reason、关闭时间在 finished_at），归一在 slim_gitcode() 里做。
    """
    bin_name = _gitcode_bin()
    items = []
    page = 1
    while True:
        sep = "&" if "?" in path else "?"
        paged = f"{path}{sep}page={page}" if "per_page=" in path else f"{path}{sep}per_page=100&page={page}"
        proc = subprocess.run([bin_name, "api", paged], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail = msg[-1] if msg else "无输出"
            code = proc.returncode
            if code == 3:
                hint = "仓库或条目不存在——核对 --repo 与编号，不是登录问题"
            elif code == 4:
                hint = ("未登录或 token 无效——跑 gitcode auth login --web，或更新 "
                        "GC_TOKEN / GITCODE_TOKEN；看 doctor 的 gitcode 项")
            elif code == 2:
                hint = "命令用法错误——核对 --repo / --labels / --since 的取值"
            else:
                hint = "API 或网络错误——看 stderr；不要据此认定「没有 issue」"
            raise SystemExit(f"GitCode CLI 调用失败（exit {code}）：{tail}；{hint}")
        try:
            page_items = json.loads(proc.stdout)
        except Exception:
            raise SystemExit("GitCode CLI 返回的不是 JSON——先跑 gitcode auth status 确认登录")
        if not isinstance(page_items, list):
            raise SystemExit(f"GitCode API 返回的不是数组：{str(page_items)[:120]}")
        items.extend(page_items)
        if len(page_items) < 100:
            break
        page += 1
    return items


def gitcode_one(path: str) -> dict:
    """GitCode CLI 取单条 issue（返回对象，不是数组）。错误提示与 gitcode_api 同一套。"""
    bin_name = _gitcode_bin()
    proc = subprocess.run([bin_name, "api", path], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        code = proc.returncode
        if code == 3:
            hint = "编号或仓库不存在（GitCode 的合并请求走 issues 端点会 404）——核对编号"
        elif code == 4:
            hint = "未登录或 token 无效——跑 gitcode auth login --web，或更新 GC_TOKEN / GITCODE_TOKEN"
        elif code == 2:
            hint = "命令用法错误——核对 --repo 与编号"
        else:
            hint = "API 或网络错误——看 stderr；不要据此认定「没有 issue」"
        raise SystemExit(
            f"GitCode CLI 取 {path} 失败（exit {code}）：{tail[-1] if tail else '无输出'}；{hint}")
    try:
        doc = json.loads(proc.stdout)
    except Exception:
        raise SystemExit("GitCode CLI 返回的不是 JSON——先跑 gitcode auth status 确认登录")
    if not isinstance(doc, dict):
        raise SystemExit(f"GitCode API 单条返回的不是对象：{str(doc)[:120]}")
    return doc


def slim_gitcode(item: dict) -> dict:
    """GitCode issue → 与 GitHub 同一份缓存字段（filter 不感知来源）。"""
    labels = [l.get("name") if isinstance(l, dict) else l
              for l in (item.get("labels") or [])]
    number = item.get("number")
    try:
        number = int(number)
    except (TypeError, ValueError):
        pass
    return {
        "number": number,
        "title": item.get("title"),
        "comments": item.get("comments"),
        # GitCode 没有 state_reason；不硬造「completed」，filter 会按未解析处理
        "closed_at": item.get("closed_at") or item.get("finished_at"),
        "state_reason": item.get("state_reason"),
        "labels": [x for x in labels if x],
    }


def slim(item: dict) -> dict:
    """只保留评估所需的元数据字段（不含 body——body 按需单条取）"""
    return {
        "number": item.get("number"),
        "title": item.get("title"),
        "comments": item.get("comments"),
        "closed_at": item.get("closed_at"),
        "state_reason": item.get("state_reason"),
        "labels": [l.get("name") for l in (item.get("labels") or [])],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default="vllm-project/vllm-ascend")
    ap.add_argument("--host", choices=["github", "gitcode"], default="github",
                    help="issue 所在平台；gitcode 走 gitcode/gc CLI 的 api 子命令")
    ap.add_argument("--state", default="closed", choices=["open", "closed", "all"])
    ap.add_argument("--labels", help="逗号分隔，匹配含任一 label 的 issue（如 bug,triaged）")
    ap.add_argument("--since", help="ISO 时间，只拉该时间后更新的 issue（增量游标）")
    ap.add_argument("--issues",
                    help="逗号分隔的 issue 编号：只取这些（与 --labels / --since 互斥；--state 不起作用）")
    ap.add_argument("--output", required=True, help="缓存 JSON 输出路径")
    args = ap.parse_args()

    # 用 is not None 判「给了这个参数」：--issues "" 要报错，不能静默退回池拉取
    if args.issues is not None:
        for flag, value in (("--labels", args.labels), ("--since", args.since)):
            if value:
                ap.error(f"--issues 只按编号取，不能与 {flag} 同用")
        numbers: list[int] = []
        for raw in args.issues.split(","):
            token = raw.strip()
            if not token:
                continue
            try:
                number = int(token)
            except ValueError:
                ap.error(f"--issues 里有非数字编号：{token!r}")
            if number not in numbers:
                numbers.append(number)
        if not numbers:
            ap.error("--issues 为空")
        picked, skipped = [], []
        for number in numbers:
            path = f"repos/{args.repo}/issues/{number}"
            if args.host == "gitcode":
                item = gitcode_one(path)
                if "pull_request" in item:
                    skipped.append(number)
                    continue
                picked.append(slim_gitcode(item))
            else:
                item = gh_api_one(path)
                if "pull_request" in item:
                    skipped.append(number)
                    continue
                picked.append(slim(item))
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(picked, f, ensure_ascii=False, indent=2)
        note = f"；跳过 PR 编号 {skipped}" if skipped else ""
        print(f"按编号拉取 {len(picked)} 条 issue（不含 PR）→ {args.output}{note}")
        return 0

    url = f"repos/{args.repo}/issues?state={args.state}&per_page=100"
    if args.labels:
        url += f"&labels={args.labels}"
    if args.since:
        url += f"&since={args.since}"

    if args.host == "gitcode":
        items = gitcode_api(url)
        issues = [slim_gitcode(it) for it in items if "pull_request" not in it]
    else:
        items = gh_api(url)
        issues = [slim(it) for it in items if "pull_request" not in it]

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(issues, f, ensure_ascii=False, indent=2)
    print(f"拉取 {len(issues)} 条 issue（不含 PR）→ {args.output}")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
