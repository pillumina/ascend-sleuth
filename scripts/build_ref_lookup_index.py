#!/usr/bin/env python3
# build_ref_lookup_index.py —— 生成 references/_lookup-index.yaml（统一查找索引）
#
# 为什么存在：references/ 已经超过修订 2 留的触发线（文件数 >50），而诊断步骤 2 的键触发
# 仍靠「先读前缀映射表猜族文件、再 grep」——每个错误码族、故障模式域、环境变量表都要求
# agent 先知道文件叫什么。本索引把全库压成两半，供 scripts/ref_query.py 确定性读取：
#   ① catalog：全部词条的元数据目录（一行一条，字段固定投影）；
#   ② 6 类精确键索引（key -> list[entry]，一对多）：error_codes / env_vars / commands /
#      fault_patterns / compat。
# 扫描面是动态的：references/*/*.yaml 全目录扫，跳过 `_archive/` 与 `_` 开头的文件/目录；
# 类型清单读 references/_types.yaml，域清单读仓内 domains.yaml——脚本里不写死族名、域清单
# 或目录表，新增类型/族文件/域文件不用改这里。
#
# 规范化规则（写进生成物头注，读侧按同一口径查）：
#   - error_codes：去首尾空白；去 `0x`/`0X` 前缀并转大写；纯十进制数字去前导零（全零留 `0`）；
#     其它码转大写。原始码与规范化查找键同时入库（entry 的 code / lookup）。
#   - commands：折叠空白并转小写；结构化子命令同时收子命令名与「工具头 + 子命令」。
#   - compat：去首尾空白并转小写（component 与 matrix[].version 共用一张表）。
#   - env_vars / fault_patterns：去首尾空白，大小写原样（环境变量与症状模式区分大小写）。
# 容错：单个文件解析失败或必需顶层字段（id/type/title/summary）残缺 → 跳过该文件，stderr
# 打一行告警，结尾输出「跳过 N 个文件」；其余文件照常建索引。全库一个都读不到才算失败。
# 生成物不写日期/时间/机器相关字段，排序确定（catalog 按 id，键按字符串序，桶内按 id/file）。
#
# 用法：
#   python3 scripts/build_ref_lookup_index.py            # 生成 references/_lookup-index.yaml
#   python3 scripts/build_ref_lookup_index.py --check    # 新鲜度校验（CI：reference-validation job）
#   python3 scripts/build_ref_lookup_index.py --root <仓库根>
# --check 整篇逐字节比对（与 build_ref_summary_index.py 一致）；过期返回 1。

import argparse
import re
import sys
from pathlib import Path

import yaml

from _stdio import write_text_lf
from _yaml import load_file
from _cli import main_entry

OUT_NAME = "_lookup-index.yaml"
REQUIRED_TOP = ("id", "type", "title", "summary")
# 不进入 catalog 的顶层字段：sources 与 content 是正文，不进元数据目录。
CATALOG_EXCLUDED = {"sources", "content", "id", "type", "title", "summary",
                    "applies_to", "status", "last_verified", "file"}
ASCII_CMD_RE = re.compile(r"^[A-Za-z0-9_./:=@+-]+$")
# 命令头只认像命令名的 token：拒绝 markdown 反引号、引号、花括号、JSON 键与单独短横线开头。
CMD_HEAD_RE = re.compile(r"^(?:/[A-Za-z0-9_][A-Za-z0-9_./-]*|[A-Za-z0-9_@][A-Za-z0-9_./:=@+-]*)$")


def normalize_error_code(value) -> str:
    """错误码规范化：去空白、去 0x 前缀、去前导零、非数字码转大写。"""
    s = str(value).strip()
    if s.lower().startswith("0x"):
        s = s[2:].upper()
        while len(s) > 1 and s.startswith("0"):
            s = s[1:]
        return s or "0"
    s = s.upper()
    if s.isdigit():
        s = s.lstrip("0") or "0"
    return s


def normalize_command(value) -> str:
    """命令键规范化：折叠空白并转小写（命令名大小写不敏感，便于 agent 按原样查）。"""
    return " ".join(str(value).split()).lower()


def normalize_compat(value) -> str:
    """兼容矩阵键规范化：折叠空白并转小写（组件名与版本号共用）。"""
    return " ".join(str(value).split()).lower()


def _jsonable(value):
    """把 YAML 解析出的 date/decimal 等值收敛成字符串，保证生成物与 JSON 都可序列化。"""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _command_candidates(raw: str):
    """一条命令字符串派生的精确键：(原始写法, 规范化键)。"""
    s = str(raw).strip()
    if not s:
        return []
    out = [(s, normalize_command(s))]
    parts = s.split()
    if parts:
        out.append((parts[0], normalize_command(parts[0])))
        if len(parts) >= 2 and ASCII_CMD_RE.match(parts[0]) and ASCII_CMD_RE.match(parts[1]):
            two = f"{parts[0]} {parts[1]}"
            out.append((two, normalize_command(two)))
    return out


def _command_heads(raw: str):
    """取命令头（首 token 与首两 token），用于结构化子命令里带命令写法的值。

    只收像命令名的 token（见 CMD_HEAD_RE）：描述性值里常出现 markdown 反引号、引号、
    JSON 键片段，那些不是命令名，硬收会把索引灌成检索噪声。
    """
    s = str(raw).strip()
    if not s:
        return []
    parts = s.split()
    if not parts or not CMD_HEAD_RE.match(parts[0]):
        return []
    out = [(parts[0], normalize_command(parts[0]))]
    if len(parts) >= 2:
        second = parts[1]
        if CMD_HEAD_RE.match(second) or re.match(r"^-[A-Za-z0-9_]", second):
            two = f"{parts[0]} {second}"
            out.append((two, normalize_command(two)))
    return out


def _tool_head(tool_name: str) -> str:
    """tool_name 形如「asys（故障信息收集工具…）」或「py-spy / gdb（…）」：取括号前的工具名。"""
    head = re.split(r"[（(]", str(tool_name), maxsplit=1)[0].strip()
    return head


def _extract_commands(content: dict):
    """从 content 收 command 精确键（原始写法, 键）。"""
    out = []
    command = content.get("command")
    if isinstance(command, str) and command.strip():
        out.extend(_command_candidates(command))
    tool_name = content.get("tool_name")
    head = ""
    if isinstance(tool_name, str) and tool_name.strip():
        raw_tool = tool_name.strip()
        out.append((raw_tool, normalize_command(raw_tool)))
        head = _tool_head(raw_tool)
        if head:
            out.append((head, normalize_command(head)))
            for seg in re.split(r"\s+/\s+", head):
                seg = seg.strip()
                if seg:
                    out.append((seg, normalize_command(seg)))
                    out.extend(_command_heads(seg))
    commands = content.get("commands")
    if isinstance(commands, dict):
        for name, val in commands.items():
            sub = str(name).strip()
            if not sub:
                continue
            out.append((sub, normalize_command(sub)))
            if head:
                combined = f"{head} {sub}"
                out.append((combined, normalize_command(combined)))
            if isinstance(val, str) and val.strip():
                out.extend(_command_heads(val))
    elif isinstance(commands, list):
        for item in commands:
            if isinstance(item, str) and item.strip():
                out.extend(_command_heads(item))
            elif isinstance(item, dict):
                name = _text(item.get("name"))
                cmd = _text(item.get("cmd") or item.get("command"))
                if name:
                    out.append((name, normalize_command(name)))
                    if head:
                        combined = f"{head} {name}"
                        out.append((combined, normalize_command(combined)))
                if cmd:
                    out.extend(_command_heads(cmd))
    return out


def _entry_keys(doc: dict):
    """→ dict(bucket -> list of (key, raw_record_part))，字段以仓内真实 YAML 为准。"""
    content = doc.get("content")
    if not isinstance(content, dict):
        content = {}
    buckets = {"error_codes": [], "env_vars": [], "commands": [],
               "fault_patterns": [], "compat": []}

    errors = content.get("errors")
    if isinstance(errors, list):
        for item in errors:
            if isinstance(item, dict) and item.get("code") is not None:
                raw = _text(item.get("code"))
                if raw:
                    buckets["error_codes"].append(
                        (normalize_error_code(raw), {"code": raw, "lookup": normalize_error_code(raw)}))

    variables = content.get("variables")
    if isinstance(variables, list):
        for item in variables:
            if isinstance(item, dict):
                name = _text(item.get("name"))
                if name:
                    buckets["env_vars"].append((name, {"name": name}))

    # 同一词条对同一命令键命中多个派生写法时只留一条（原始写法取最短、同长按字典序），
    # 避免同一个 id 在一个键下重复出现。
    command_raw = {}
    for raw, key in _extract_commands(content):
        if key:
            command_raw.setdefault(key, set()).add(raw)
    for key in sorted(command_raw):
        raw = min(command_raw[key], key=lambda r: (len(r), r))
        buckets["commands"].append((key, {"command": raw}))

    patterns = content.get("patterns")
    if isinstance(patterns, list):
        for item in patterns:
            if isinstance(item, dict):
                pat = _text(item.get("pattern"))
            elif isinstance(item, str):
                pat = item.strip()
            else:
                pat = ""
            if pat:
                buckets["fault_patterns"].append((pat, {"pattern": pat}))

    component = content.get("component")
    if isinstance(component, str) and component.strip():
        raw = component.strip()
        buckets["compat"].append((normalize_compat(raw), {"component": raw}))
    matrix = content.get("matrix")
    if isinstance(matrix, list):
        for item in matrix:
            if isinstance(item, dict) and item.get("version") is not None:
                raw = _text(item.get("version"))
                if raw:
                    buckets["compat"].append((normalize_compat(raw), {"version": raw}))
    return buckets


def _catalog_record(doc: dict, rel: str) -> dict:
    """无条件投影公共字段，再按存在与否带上可选顶层字段（无则省略）。"""
    applies_to = doc.get("applies_to")
    if not isinstance(applies_to, dict):
        applies_to = {}
    record = {
        "id": _text(doc.get("id")),
        "type": _text(doc.get("type")),
        "title": _text(doc.get("title")),
        "summary": _text(doc.get("summary")),
        "applies_to": _jsonable(applies_to),
        "status": _jsonable(doc.get("status")),
        "last_verified": _jsonable(doc.get("last_verified")),
        "file": rel,
    }
    # categories 若存在（顶层或 applies_to 里）一并投影到 catalog，读侧不必再下钻。
    categories = doc.get("categories", applies_to.get("categories"))
    if categories is not None:
        record["categories"] = _jsonable(categories)
    if "related_references" in doc:
        record["related_references"] = _jsonable(doc.get("related_references"))
    for key in sorted(doc):
        if key in CATALOG_EXCLUDED or key == "categories" or key == "related_references":
            continue
        if str(key).startswith("_"):
            continue
        record[key] = _jsonable(doc[key])
    return record


def _load_registries(root: Path):
    """类型清单读 references/_types.yaml，域清单读 domains.yaml。

    类型注册表缺失（最小夹具/局部检出）时返回 None：collect 按扫描到的 type 现算，
    不在这里猜一份类型表；文件存在但结构不对仍报错，避免把损坏的注册表当成缺席。
    """
    types_path = root / "references" / "_types.yaml"
    domains_path = root / "domains.yaml"
    types = None
    if types_path.exists():
        types_doc = load_file(types_path)
        if not isinstance(types_doc, dict) or not isinstance(types_doc.get("types"), dict):
            raise ValueError(f"读不到类型注册表：{types_path}")
        types = sorted(str(t) for t in types_doc["types"].keys())
    domains = []
    if domains_path.exists():
        ddoc = load_file(domains_path)
        if isinstance(ddoc, dict) and isinstance(ddoc.get("domains"), list):
            for d in ddoc["domains"]:
                if isinstance(d, dict) and d.get("name"):
                    domains.append(str(d["name"]))
                elif isinstance(d, str) and d.strip():
                    domains.append(d.strip())
    return types, domains


def collect(root: Path):
    """扫描 references/*/*.yaml，返回 (doc, skipped, warnings)。"""
    refs = root / "references"
    types, domains = _load_registries(root)
    known_types = set(types) if types is not None else None
    catalog = []
    buckets = {"error_codes": {}, "env_vars": {}, "commands": {},
               "fault_patterns": {}, "compat": {}}
    seen = {name: {} for name in buckets}
    skipped = 0
    warnings = []

    if refs.is_dir():
        paths = []
        for sub in sorted(p for p in refs.iterdir() if p.is_dir()):
            if sub.name.startswith("_") or sub.name == "_archive":
                continue
            for path in sorted(sub.glob("*.yaml")):
                if path.name.startswith("_") or "_archive" in path.parts:
                    continue
                paths.append(path)
    else:
        paths = []

    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            doc = load_file(path)
            if not isinstance(doc, dict):
                raise ValueError("顶层不是映射")
            missing = [k for k in REQUIRED_TOP
                       if not _text(doc.get(k))]
            if missing:
                raise ValueError("缺必需字段：" + "/".join(missing))
            typ = _text(doc.get("type"))
            if known_types is not None and typ not in known_types:
                raise ValueError(f"type 未在 references/_types.yaml 登记：{typ}")
            if "id" in doc and not isinstance(doc.get("id"), str):
                # YAML 会把纯数字 id 解析成 int；仍按字符串入库，但保留原值。
                doc = dict(doc)
                doc["id"] = _text(doc["id"])
            catalog.append(_catalog_record(doc, rel))
            entry_id = _text(doc.get("id"))
            for bucket, items in _entry_keys(doc).items():
                dedup = seen[bucket]
                for key, part in items:
                    marker = (entry_id, rel, tuple(sorted(part.items())))
                    if marker in dedup.setdefault(key, set()):
                        continue
                    dedup[key].add(marker)
                    record = {"id": entry_id, "file": rel, **part}
                    buckets[bucket].setdefault(key, []).append(record)
        except Exception as exc:
            skipped += 1
            reason = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            line = f"告警：跳过 {rel}（{reason}）"
            warnings.append(line)
            print(line, file=sys.stderr)

    catalog.sort(key=lambda r: (r.get("id", ""), r.get("file", "")))
    if types is None:
        types = sorted({str(r.get("type") or "") for r in catalog if r.get("type")})
    ordered_buckets = {}
    for bucket, data in buckets.items():
        ordered_buckets[bucket] = {
            key: sorted(data[key], key=lambda r: (r.get("id", ""), r.get("file", ""),
                                                  str(r.get("code") or r.get("name") or
                                                      r.get("command") or r.get("pattern") or
                                                      r.get("component") or r.get("version") or "")))
            for key in sorted(data)
        }
    doc = {
        "types": types,
        "domains": domains,
        "catalog": catalog,
        **ordered_buckets,
    }
    return doc, skipped, warnings


HEADER = """# GENERATED FILE —— references 统一查找索引（catalog + 6 类精确键），不要手改。
# 由 scripts/build_ref_lookup_index.py 生成；--check 校验新鲜度（CI：reference-validation job）。
# 读侧：scripts/ref_query.py（lookup/show/list）。扫描面是 references/*/*.yaml 动态发现，
# 跳过 `_archive/` 与 `_` 开头的文件/目录；类型清单来自 references/_types.yaml，域清单来自 domains.yaml。
# 规范化规则：
#   error_codes：去空白；去 0x/0X 前缀并转大写；纯十进制去前导零（全零留 0）；其它码转大写。
#   env_vars / fault_patterns：去首尾空白，大小写原样。
#   commands：折叠空白并转小写；结构化子命令同时收子命令名与「工具头 + 子命令」。
#   compat：content.component 与 content.matrix[].version，折叠空白并转小写。
# 排序确定：catalog 按 id，键按字符串序，桶内按 id/file。不写生成日期。
"""


def render(doc: dict) -> str:
    body = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False,
                          default_flow_style=False, width=10 ** 9)
    return HEADER + body


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 references/_lookup-index.yaml（统一查找索引）")
    ap.add_argument("--check", action="store_true", help="逐字节比较生成物是否新鲜")
    ap.add_argument("--root", default=None, help="仓库根（默认脚本上两级）")
    args = ap.parse_args()
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    refs = root / "references"
    out = refs / OUT_NAME
    try:
        doc, skipped, _warnings = collect(root)
    except Exception as exc:
        print(f"生成失败：{exc}", file=sys.stderr)
        return 1
    if not doc["catalog"]:
        print(f"生成失败：全库没有可读词条（一个文件都没读进来，跳过 {skipped} 个文件）",
              file=sys.stderr)
        return 1
    text = render(doc)
    if args.check:
        if not out.exists():
            print(f"{OUT_NAME} 不存在 —— 先运行 scripts/build_ref_lookup_index.py 生成"
                  f"（跳过 {skipped} 个文件）")
            return 1
        if out.read_text(encoding="utf-8") != text:
            print(f"{OUT_NAME} 过期（references 变更后需重新生成，跳过 {skipped} 个文件）")
            return 1
        print(f"lookup 索引新鲜（{len(doc['catalog'])} 个词条，跳过 {skipped} 个文件）。")
        return 0
    write_text_lf(out, text)
    print(f"已生成 {out}（{len(doc['catalog'])} 个词条，跳过 {skipped} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
