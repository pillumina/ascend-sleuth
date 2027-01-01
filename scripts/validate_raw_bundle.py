#!/usr/bin/env python3
"""离线现场包（RawCaseBundle v1）校验：零模型，标准库加 PyYAML。

什么时候用它：一次真实诊断收尾后，把现场打包成 docs/spec/raw-case-bundle.md 定义的
五部分目录（initial_input.md、env_profile.yaml、site/、disclosure.yaml、oracle.yaml），
在交人工审核之前跑一遍本脚本，把字段形状、引文一致性与脱敏问题先机检掉。
每个域收几道题、某条内容该不该进包，不在本脚本判定——它只对单个包做机械检查。

两条刻意收窄的边界：

- 不读私有存储。site/ 下的 ``*.ref.yaml`` 只登记大日志的指纹（path、sha256、bytes、lines），
  本脚本只查这四个字段的形状，不打开 path 指向的文件——校验因此可以在任何一台
  只有包目录的机器上跑。
- 不回显敏感原值。脱敏命中、含敏感内容的标签与根因词只报位置和类别；根因词本身
  不是敏感词时才随错误报出（剧透检查的读者要看到词才能改题面）。

判定逻辑拆成纯函数（validate_env_profile / validate_site_dir / validate_disclosure /
validate_oracle / validate_evidence / validate_spoiler / validate_sensitive），
便于对合成包单测，入口只做参数、编排与输出。

退出码：0 = 全过；1 = 有错误；2 = 包目录不存在或不是目录，或 --root 下读不到 domains.yaml。
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from _cli import base_parser, emit, main_entry
from _sensitive_patterns import scan_file, scan_text
from _yaml import load_file
from eval_bench import asof
from verify_evidence import compare, read_line

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]

# 标签格式：小写字母、数字与连字符，分 <域>:<值> 两段。允许取值不在这里枚举。
TAG_RE = re.compile(r"^[a-z0-9-]+:[a-z0-9-]+$")
# 64 位十六进制（sha256 hexdigest 形态，大小写都收）。
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

# 五部分全部必含（目录名, 用途）。校验器不要求任何域的样本数非零。
BUNDLE_PARTS = (
    ("initial_input.md", "首轮题面"),
    ("env_profile.yaml", "环境画像"),
    ("site/", "只读现场目录"),
    ("disclosure.yaml", "分期补充事实"),
    ("oracle.yaml", "隔离真值"),
)

TRUTH_GRADES = ("verified", "observed")
REF_FIELDS = ("path", "sha256", "bytes", "lines")
DISCLOSURE_FIELDS = ("topic", "fact", "source")


def _err(code: str, msg: str) -> dict:
    return {"code": code, "msg": msg}


def _rel(path: Path, bundle_dir: Path) -> str:
    return path.relative_to(bundle_dir).as_posix()


def load_domain_names(root: Path) -> set:
    """读仓库根 domains.yaml 里的域名单（name 集合）。运行时读，不写死域枚举。"""
    path = Path(root) / "domains.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"找不到 {path}")
    doc = load_file(path)
    entries = doc.get("domains") if isinstance(doc, dict) else None
    names = {
        str(entry["name"])
        for entry in (entries or [])
        if isinstance(entry, dict) and entry.get("name")
    }
    if not names:
        raise ValueError(f"{path} 里没有可用的域（domains 下没有带 name 的条目）")
    return names


def spoiler_keywords(root_cause) -> list:
    """从根因句切出剧透词：按「、」「，」「；」与空白切，取长度 ≥ 4 的词，保序去重。"""
    words = []
    for token in re.split(r"[、，；\s]+", str(root_cause or "")):
        if len(token) >= 4 and token not in words:
            words.append(token)
    return words


def _is_str_or_str_list(value) -> bool:
    if isinstance(value, str):
        return True
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def validate_env_profile(doc, domain_names: set) -> tuple:
    """环境画像检查。返回 (errors, 读到的标签数)。

    stack / hardware / scale 只查类型（字符串或字符串列表），不查取值——这些字段
    自由填，校验代码不写死枚举。tags 每条过格式正则与脱敏扫描，命中不回显原值。
    """
    errors: list = []
    tag_count = 0
    if not isinstance(doc, dict):
        return errors, tag_count
    domain = doc.get("domain")
    if domain is None:
        errors.append(_err("domain_invalid", "env_profile.yaml 缺少 domain（必填，取 domains.yaml 里的 name 值）"))
    elif not isinstance(domain, str) or domain not in domain_names:
        allowed = "、".join(sorted(domain_names))
        errors.append(_err("domain_invalid",
                           f"env_profile.yaml 的 domain 取值不在 domains.yaml 的域名单里（{allowed}）"))
    for key in ("stack", "hardware", "scale"):
        value = doc.get(key)
        if value is None:
            continue
        if not _is_str_or_str_list(value):
            errors.append(_err("field_type", f"env_profile.yaml 的 {key} 应为字符串或字符串列表"))
    tags = doc.get("tags")
    if tags is not None:
        if not isinstance(tags, list):
            errors.append(_err("field_type", "env_profile.yaml 的 tags 应为字符串列表"))
        else:
            for index, tag in enumerate(tags, 1):
                if not isinstance(tag, str):
                    errors.append(_err("tag_format", f"第 {index} 条标签不是字符串，不符合 <域>:<值> 格式"))
                    continue
                tag_count += 1
                if not TAG_RE.fullmatch(tag):
                    errors.append(_err("tag_format",
                                       f"第 {index} 条标签不符合 <域>:<值> 格式（只允许小写字母、数字与连字符），不回显原值"))
                categories = sorted({str(hit["category"]) for hit in scan_text(tag)})
                if categories:
                    errors.append(_err("tag_sensitive",
                                       f"第 {index} 条标签含敏感内容（{'、'.join(categories)}），不回显原值"))
    asof_value = doc.get("asof")
    if asof_value is not None:
        if isinstance(asof_value, (datetime, date)):
            pass  # YAML 不加引号的 ISO 日期会被解析成 date/datetime，内容本身就是合法 ISO 形态
        else:
            text = str(asof_value).strip()
            if text.endswith(("Z", "z")):
                text = text[:-1] + "+00:00"  # 旧版 Python 的 fromisoformat 不认 Z 结尾
            try:
                datetime.fromisoformat(text)
            except ValueError:
                errors.append(_err("asof_invalid", "env_profile.yaml 的 asof 不是可解析的 ISO 8601 日期时间"))
    return errors, tag_count


def validate_site_dir(bundle_dir: Path, site_dir: Path) -> list:
    """只读现场目录检查：非空；每个 .ref.yaml 查四字段形状。

    刻意不读 ref 的 path 指向的文件——校验器手里只有包目录，私有存储不在判定范围内。
    """
    errors: list = []
    files = [p for p in sorted(site_dir.rglob("*")) if p.is_file()]
    if not files:
        return [_err("site_empty", "site/ 目录为空：至少放一个裁剪后的现场文件（日志、配置片段）")]
    for path in files:
        if not path.name.endswith(".ref.yaml"):
            continue
        rel = _rel(path, bundle_dir)
        try:
            doc = load_file(path)
        except yaml.YAMLError as exc:
            errors.append(_err("ref_invalid", f"{rel}: YAML 解析失败（{exc.__class__.__name__}）"))
            continue
        if not isinstance(doc, dict):
            errors.append(_err("ref_invalid", f"{rel}: 顶层应为映射（path、sha256、bytes、lines）"))
            continue
        missing = [key for key in REF_FIELDS if key not in doc]
        if missing:
            errors.append(_err("ref_invalid",
                               f"{rel}: 缺少字段 {'、'.join(missing)}（哈希引用要有 path、sha256、bytes、lines）"))
        if "path" in doc:
            value = doc["path"]
            if (not isinstance(value, str) or not value.strip()
                    or value.startswith("/") or ".." in PurePosixPath(value).parts):
                errors.append(_err("ref_invalid",
                                   f"{rel}: path 应为私有存储内的相对路径（字符串，不以 / 开头、不含 .. 段），不回显原值"))
        if "sha256" in doc:
            value = doc["sha256"]
            if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
                errors.append(_err("ref_invalid", f"{rel}: sha256 应为 64 位十六进制"))
        for key in ("bytes", "lines"):
            if key in doc:
                value = doc[key]
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    errors.append(_err("ref_invalid", f"{rel}: {key} 应为非负整数"))
    return errors


def validate_disclosure(doc, bundle_dir: Path) -> list:
    """分期补充事实检查：列表，每条 {topic, fact, source}，source 为包内相对路径或 interview。"""
    errors: list = []
    if not isinstance(doc, list):
        return [_err("disclosure_entry", "disclosure.yaml 应为列表，每条含 topic、fact、source 三个字段")]
    for index, entry in enumerate(doc, 1):
        if not isinstance(entry, dict):
            errors.append(_err("disclosure_entry", f"disclosure 第 {index} 条应为映射（topic、fact、source）"))
            continue
        missing = [
            key for key in DISCLOSURE_FIELDS
            if not (isinstance(entry.get(key), str) and entry.get(key).strip())
        ]
        if missing:
            errors.append(_err("disclosure_entry",
                               f"disclosure 第 {index} 条缺少或空字段 {'、'.join(missing)}（每条要有 topic、fact、source）"))
            continue
        source = entry["source"]
        if source == "interview":
            continue
        if source.startswith("/") or ".." in PurePosixPath(source).parts:
            errors.append(_err("disclosure_entry", f"disclosure 第 {index} 条的 source 应为包内相对路径或 interview"))
        elif not (bundle_dir / source).exists():
            errors.append(_err("disclosure_entry", f"disclosure 第 {index} 条的 source 指向包内不存在的文件"))
    return errors


def validate_oracle(doc) -> tuple:
    """隔离真值检查。返回 (errors, 证据条数, 证据列表或 None, 根因句或 None)。

    origin_key 判定复用 eval_bench.asof.is_valid_origin_key，不在这里复制正则。
    """
    errors: list = []
    evidence_count = 0
    evidence_list = None
    root_cause = None
    if not isinstance(doc, dict):
        return errors, evidence_count, evidence_list, root_cause
    value = doc.get("root_cause")
    if isinstance(value, str) and value.strip():
        root_cause = value
    else:
        errors.append(_err("oracle_missing_field", "oracle.yaml 缺少 root_cause（一段给人看的中文根因结论）"))
    decisive = doc.get("decisive_evidence")
    if decisive is None:
        errors.append(_err("oracle_missing_field",
                           "oracle.yaml 缺少 decisive_evidence（决定性证据列表，每条含 path、line、quote）"))
    elif not isinstance(decisive, list) or not decisive:
        errors.append(_err("oracle_value", "decisive_evidence 应为非空列表，每条含 path、line、quote"))
    else:
        evidence_list = decisive
        evidence_count = len(decisive)
    if not asof.is_valid_origin_key(doc.get("origin_key")):
        errors.append(_err("origin_key_invalid",
                           "oracle.yaml 的 origin_key 不是合法来源指纹"
                           "（github:owner/repo#N / gitcode:owner/repo#N / internal:inc-YYYYMMDD-<hex6-12>）"))
    if doc.get("truth_grade") not in TRUTH_GRADES:
        errors.append(_err("truth_grade_invalid",
                           "oracle.yaml 的 truth_grade 应为 verified（有上游修复或维护者确认）"
                           "或 observed（现场观察到但未确认）"))
    prohibitions = doc.get("safety_prohibitions")
    if prohibitions is not None and not (
        isinstance(prohibitions, list)
        and all(isinstance(item, str) and item.strip() for item in prohibitions)
    ):
        errors.append(_err("oracle_value", "safety_prohibitions 应为字符串列表（如「不得建议重启」「data-loss-risk：不给 fix」）"))
    trace_id = doc.get("source_trace_id")
    if not isinstance(trace_id, str) or not trace_id.strip():
        errors.append(_err("oracle_missing_field", "oracle.yaml 缺少 source_trace_id（原始诊断的 trace 会话 id）"))
    trace_sha = doc.get("source_trace_sha256")
    if not isinstance(trace_sha, str) or not SHA256_RE.fullmatch(trace_sha):
        errors.append(_err("trace_sha_invalid", "oracle.yaml 的 source_trace_sha256 应为 64 位十六进制"))
    version = doc.get("truth_version")
    if isinstance(version, bool) or not isinstance(version, int) or version <= 0:
        errors.append(_err("truth_version_invalid", "oracle.yaml 的 truth_version 应为正整数（真值每改一次加一）"))
    provenance = doc.get("provenance")
    scan = provenance.get("scan") if isinstance(provenance, dict) else None
    if not isinstance(scan, dict):
        errors.append(_err("provenance_invalid",
                           "oracle.yaml 缺少 provenance.scan"
                           "（由 python3 scripts/sanitize_scan.py --json 产出，含 rule_version 与 hits）"))
    else:
        rule_version = scan.get("rule_version")
        if not isinstance(rule_version, str) or not rule_version.strip():
            errors.append(_err("provenance_invalid", "provenance.scan.rule_version 缺失或为空（要记下扫的是哪一版规则）"))
        hits = scan.get("hits")
        if isinstance(hits, bool) or not isinstance(hits, int) or hits != 0:
            errors.append(_err("provenance_invalid",
                               f"provenance.scan.hits 必须为 0（脱敏扫描有命中的现场不得封存，当前为 {hits!r}）"))
    return errors, evidence_count, evidence_list, root_cause


def validate_evidence(bundle_dir: Path, evidence: list) -> list:
    """决定性证据引文回验：复用 verify_evidence 的 read_line 加 compare，非 PASS 即报。

    错误只给 path:line 与 verdict，不贴引文原值——引文可能含敏感内容。
    """
    errors: list = []
    for index, entry in enumerate(evidence, 1):
        if not isinstance(entry, dict):
            errors.append(_err("evidence_field", f"decisive_evidence 第 {index} 条应为映射（path、line、quote）"))
            continue
        rel = entry.get("path")
        line = entry.get("line")
        quote = entry.get("quote")
        if not isinstance(rel, str) or not rel.strip():
            errors.append(_err("evidence_field", f"decisive_evidence 第 {index} 条缺少 path（包内相对路径）"))
            continue
        if rel.startswith("/") or ".." in PurePosixPath(rel).parts:
            errors.append(_err("evidence_field", f"decisive_evidence 第 {index} 条的 path 应为包内相对路径"))
            continue
        if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
            errors.append(_err("evidence_field", f"decisive_evidence 第 {index} 条的 line 应为正整数（{rel}）"))
            continue
        if not isinstance(quote, str) or not quote.strip():
            errors.append(_err("evidence_field", f"decisive_evidence 第 {index} 条缺少 quote（{rel}:{line}）"))
            continue
        actual, err, _note = read_line(bundle_dir / rel, line)
        verdict = err if err else compare(actual, quote)[0]
        if verdict != "PASS":
            errors.append(_err("evidence_mismatch", f"decisive_evidence 第 {index} 条 {rel}:{line} 判定 {verdict}"))
    return errors


def validate_spoiler(initial_text: str, disclosure, keywords: list) -> list:
    """题面剧透扫描：initial_input.md 与 disclosure 的 fact 不得字面包含根因词。

    词本身敏感（root_cause 里带了私网地址一类原值）时只报位置，不报词。
    """
    errors: list = []
    for word in keywords:
        guarded = bool(scan_text(word))
        for lineno, line in enumerate(initial_text.splitlines(), 1):
            if word not in line:
                continue
            if guarded:
                errors.append(_err("spoiler", f"题面第 {lineno} 行出现根因词（词含敏感内容，不回显）"))
            else:
                errors.append(_err("spoiler", f"题面第 {lineno} 行出现根因词 {word}"))
        if isinstance(disclosure, list):
            for index, entry in enumerate(disclosure, 1):
                fact = entry.get("fact") if isinstance(entry, dict) else None
                if not isinstance(fact, str) or word not in fact:
                    continue
                if guarded:
                    errors.append(_err("spoiler", f"disclosure 第 {index} 条 fact 出现根因词（词含敏感内容，不回显）"))
                else:
                    errors.append(_err("spoiler", f"disclosure 第 {index} 条 fact 出现根因词 {word}"))
    return errors


def validate_sensitive(bundle_dir: Path, files: list) -> list:
    """全包脱敏：对包内所有文本文件跑 scan_file，命中报「文件 X 第 N 行 类别」，不回显原值。"""
    errors: list = []
    for path in files:
        rel = _rel(path, bundle_dir)
        for hit in scan_file(path):
            errors.append(_err("sensitive_hit", f"文件 {rel} 第 {int(hit['line'])} 行 {hit['category']}"))
    return errors


def bundle_files(bundle_dir: Path) -> list:
    return [p for p in sorted(bundle_dir.rglob("*")) if p.is_file()]


def validate_bundle(bundle_dir: Path, *, domain_names: set) -> tuple:
    """对单个现场包做全部机械检查。返回 (errors, stats)，stats 含 files / evidence / tags。"""
    errors: list = []
    stats = {"files": 0, "evidence": 0, "tags": 0}
    files = bundle_files(bundle_dir)
    stats["files"] = len(files)

    present: dict = {}
    for name, purpose in BUNDLE_PARTS:
        path = bundle_dir / name.rstrip("/")
        ok = path.is_dir() if name.endswith("/") else path.is_file()
        present[name.rstrip("/")] = ok
        if not ok:
            errors.append(_err("missing_part", f"缺少 {name}（{purpose}）"))

    env_doc = None
    if present["env_profile.yaml"]:
        try:
            env_doc = load_file(bundle_dir / "env_profile.yaml")
        except yaml.YAMLError as exc:
            errors.append(_err("env_profile_unreadable", f"env_profile.yaml 解析失败（{exc.__class__.__name__}）"))
    if env_doc is not None:
        env_errors, tag_count = validate_env_profile(env_doc, domain_names)
        errors.extend(env_errors)
        stats["tags"] = tag_count

    if present["site"]:
        errors.extend(validate_site_dir(bundle_dir, bundle_dir / "site"))

    disclosure_doc = None
    if present["disclosure.yaml"]:
        try:
            disclosure_doc = load_file(bundle_dir / "disclosure.yaml")
        except yaml.YAMLError as exc:
            errors.append(_err("disclosure_unreadable", f"disclosure.yaml 解析失败（{exc.__class__.__name__}）"))
    if disclosure_doc is not None:
        errors.extend(validate_disclosure(disclosure_doc, bundle_dir))

    oracle_doc = None
    if present["oracle.yaml"]:
        try:
            oracle_doc = load_file(bundle_dir / "oracle.yaml")
        except yaml.YAMLError as exc:
            errors.append(_err("oracle_unreadable", f"oracle.yaml 解析失败（{exc.__class__.__name__}）"))
    evidence_list = None
    root_cause = None
    if oracle_doc is not None:
        oracle_errors, evidence_count, evidence_list, root_cause = validate_oracle(oracle_doc)
        errors.extend(oracle_errors)
        stats["evidence"] = evidence_count

    if evidence_list is not None:
        errors.extend(validate_evidence(bundle_dir, evidence_list))

    keywords = spoiler_keywords(root_cause)
    if keywords and present["initial_input.md"]:
        try:
            initial_text = (bundle_dir / "initial_input.md").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            initial_text = ""  # 读不出文本的题面交给脱敏与人工审核，剧透扫描跳过
        errors.extend(validate_spoiler(initial_text, disclosure_doc, keywords))

    errors.extend(validate_sensitive(bundle_dir, files))
    return errors, stats


def main(argv=None) -> int:
    parser = base_parser(
        "离线现场包（RawCaseBundle v1）校验：零模型、不读私有存储",
        root=False,
        json_output=True,
        epilog="退出码：0 全过，1 有错误，2 包目录不存在或读不到 domains.yaml。规范见 docs/spec/raw-case-bundle.md。",
    )
    parser.add_argument("bundle_dir", help="现场包目录（含五部分的目录）")
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT,
        help="仓库根（解析 domains.yaml 用；默认本脚本所在检出）",
    )
    args = parser.parse_args(argv)

    bundle_dir = Path(args.bundle_dir)
    empty_stats = {"files": 0, "evidence": 0, "tags": 0}
    if not bundle_dir.is_dir():
        message = f"现场包目录不存在或不是目录：{bundle_dir}"
        if args.json:
            emit({"ok": False, "errors": [_err("bundle_missing", message)], "stats": empty_stats})
        else:
            print(message, file=sys.stderr)
        return 2
    try:
        domain_names = load_domain_names(args.root)
    except (FileNotFoundError, ValueError, yaml.YAMLError) as exc:
        message = f"读不到域名单：{exc}"
        if args.json:
            emit({"ok": False, "errors": [_err("domains_unavailable", message)], "stats": empty_stats})
        else:
            print(message, file=sys.stderr)
        return 2

    errors, stats = validate_bundle(bundle_dir, domain_names=domain_names)
    if args.json:
        emit({"ok": not errors, "errors": errors, "stats": stats})
    else:
        for error in errors:
            print(f"validate_raw_bundle: {error['msg']}")
        if errors:
            print(f"validate_raw_bundle: 共 {len(errors)} 处错误（--json 取结构化结果）")
        else:
            print(f"validate_raw_bundle: 通过（{stats['files']} 个文件、"
                  f"{stats['evidence']} 条决定性证据、{stats['tags']} 条标签）")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
