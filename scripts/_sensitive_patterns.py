#!/usr/bin/env python3
"""脱敏扫描规则库：确定性规则扫客户数据面，只报位置与类别。

什么时候用它：把「已脱敏」从人工声明变成机器可判的门。客户数据面
（``knowledge/``、``postmortems/``、``eval/samples/``）入库前要过一遍扫描；
入口是 ``scripts/sanitize_scan.py``，CI 的 ``sensitive-scan`` job 调它。
这里只放规则与判定：不读命令行、不写文件、不调模型。

红线：**返回值、异常与 repr 都不带命中的原值**——只报类别、文件与行号。
匹配到的原文只在函数内部用来判类别，不出这个模块。改这个库时别把原文塞进
错误信息或调试输出。

规则版本 ``SCAN_RULE_VERSION``：改了规则（增删模式、放宽或收紧豁免）就升版本号。
样本的脱敏记录里存的就是它——记录写「哪一版规则扫的」，规则变了记录才有意义。

五类规则与豁免：

============ ==========================================================
类别         判什么
============ ==========================================================
secret       密钥与令牌形态：AWS ``AKIA…``、``sk-…``、``ghp_…``、
             ``Bearer …``、``-----BEGIN … PRIVATE KEY-----``、
             ``password=`` / ``token=`` 后跟非空值
private_ipv4 私网 IPv4（``10/8``、``172.16/12``、``192.168/16``）；
             豁免回环 ``127/8``、RFC 5737 示例网段与全零、全一
personal_path 个人绝对路径：``/Users/<name>/``、``/home/<name>/``、
             ``C:\\Users\\<name>\\``
internal_domain 非公开内部域名（``.local``、``.internal``、``.intranet``、
             ``.corp``、``.lan`` 等后缀）；豁免公开文档与门户域名
device_id     设备序列号与 MAC 地址
============ ==========================================================
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

SCAN_RULE_VERSION = "sanitize-v1"

CATEGORIES: Tuple[str, ...] = (
    "secret",
    "private_ipv4",
    "personal_path",
    "internal_domain",
    "device_id",
)

# 公开文档与门户域名：不是内部域名，扫到也不报。
# 只收公开的文档站与门户站——任何 ``*.local`` / ``*.internal`` 一类内部后缀
# 都不在这里（收进来等于给内部域名开后门）。
PUBLIC_DOMAINS = frozenset({
    "support.huawei.com",
    "e.huawei.com",
    "download.huawei.com",
    "developer.huawei.com",
    "www.huawei.com",
    "huawei.com",
    "support.huaweicloud.com",
})

# 私网 IPv4 段（要报的）
_PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)

# 豁免段：回环、RFC 5737 文档用网段（示例地址不是客户地址）
_EXEMPT_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
)
_EXEMPT_ADDRESSES = frozenset({"0.0.0.0", "255.255.255.255"})

# ── secret ────────────────────────────────────────────────────────────────
_AKIA_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")
_GHP_RE = re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{12,}={0,2}")
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
# 「键=值」形态：值取非空白片段，长度与字符形态另判（见 _looks_like_value）。
_KV_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|token|api[_-]?key|secret[_-]?key"
    r"|access[_-]?key|auth[_-]?token|credential)\s*[=:]\s*[\"']?([^\s\"']+)"
)

# ── private_ipv4 ──────────────────────────────────────────────────────────
# 前置排除 ``x.``：避免从 ``1.2.3.4.5`` 里截出 ``2.3.4.5``；
# 后置排除紧跟的 ``.`` + 数字（同一理由），但不排除句末的句点。
_IPV4_RE = re.compile(r"(?<![\w.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\w])(?!\.\d)")

# ── personal_path ─────────────────────────────────────────────────────────
_PERSONAL_PATH_RES = (
    re.compile(r"(?<![\w.])/Users/[^/\s\"']{2,}"),
    re.compile(r"(?<![\w.])/home/[^/\s\"']{2,}"),
    re.compile(r"(?i)(?<![\w.])[A-Z]:\\Users\\[^\\\s\"']{2,}"),
)

# ── internal_domain ───────────────────────────────────────────────────────
# 强内部后缀：形状像主机名就报（``.corp``、``.internal`` 这类后缀在正文里
# 基本只可能是内部域名）。
_STRONG_INTERNAL_TLDS = ("corp", "internal", "intranet")
# 弱内部后缀：``.local``、``.lan`` 这类后缀在代码里也常见（``self.local``、
# ``metrics/entry-activity.local/``），要多一条形状条件才报。
_WEAK_INTERNAL_TLDS = ("local", "lan", "private", "localhost")
_INTERNAL_TLDS = _STRONG_INTERNAL_TLDS + _WEAK_INTERNAL_TLDS
_INTERNAL_DOMAIN_RE = re.compile(
    r"(?<![\w.@-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:"
    + "|".join(_INTERNAL_TLDS)
    + r"))(?![\w-])",
    re.IGNORECASE,
)

# ── device_id ─────────────────────────────────────────────────────────────
_MAC_RE = re.compile(r"(?<![\w:-])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![\w:-])")
# 序列号：``SN:`` / ``SN=`` 后跟长串。``SN`` 要求大写——小写的 ``sn = …``
# 多半是代码里的变量名，不是设备序列号。
_SN_RE = re.compile(r"\bSN\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9._-]{7,})")


def _looks_like_value(value: str) -> bool:
    """「键=值」里的值像不像凭据：够长且含 ASCII 字母数字。

    中文词（``token: 类视图`` 这类词表条目）不算凭据。
    """
    if len(value) < 4:
        return False
    return bool(re.search(r"[A-Za-z0-9]", value))


def _is_public_domain(domain: str) -> bool:
    """域名（已转小写）是不是公开文档/门户域名。"""
    if domain in PUBLIC_DOMAINS:
        return True
    return any(domain.endswith("." + known) for known in PUBLIC_DOMAINS)


def _is_private_ipv4(text: str) -> bool:
    """是不是要报的私网 IPv4。豁免段见模块头注。"""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    if str(address) in _EXEMPT_ADDRESSES:
        return False
    if any(address in net for net in _EXEMPT_NETWORKS):
        return False
    return any(address in net for net in _PRIVATE_NETWORKS)


def _secret_hits(line: str) -> List[str]:
    hits = []
    if _AKIA_RE.search(line) or _SK_RE.search(line) or _GHP_RE.search(line):
        hits.append("secret")
    if _BEARER_RE.search(line) or _PRIVATE_KEY_RE.search(line):
        hits.append("secret")
    for match in _KV_RE.finditer(line):
        if _looks_like_value(match.group(1)):
            hits.append("secret")
            break
    return hits


def _internal_domain_hits(line: str) -> List[str]:
    """内部域名命中。

    弱后缀（``.local``、``.lan``）要多一条形状条件才报：首段标签含数字或
    连字符、域名三段以上、或出现在主机位置（URL 里）。``self.local`` 这类
    代码里的属性写法因此不算内部域名。
    """
    hits = []
    for match in _INTERNAL_DOMAIN_RE.finditer(line):
        domain = match.group(1).lower()
        if _is_public_domain(domain):
            continue
        prefix = line[:match.start()]
        if prefix.endswith("/") and not prefix.endswith("//"):
            # 路径写法（``metrics/entry-activity.local/``）：斜杠是路径分隔符，
            # 不是主机位置。URL 里的 ``//`` 放行。
            continue
        labels = domain.split(".")
        if labels[-1] in _WEAK_INTERNAL_TLDS:
            host_position = bool(re.search(r"(?://|//|@)\s*$", prefix))
            distinctive = any(ch.isdigit() or ch == "-" for ch in labels[0])
            if not (host_position or distinctive or len(labels) >= 3):
                continue
        hits.append("internal_domain")
    return hits


def _device_id_hits(line: str) -> List[str]:
    hits = []
    if _MAC_RE.search(line):
        hits.append("device_id")
    for match in _SN_RE.finditer(line):
        value = match.group(1)
        digits = sum(1 for ch in value if ch.isdigit())
        if len(value) >= 10 and digits >= 2:
            hits.append("device_id")
            break
    return hits


def scan_line(line: str) -> List[str]:
    """一行里命中的类别（去重，同一类别一行只报一次）。"""
    categories: List[str] = []
    if _secret_hits(line):
        categories.append("secret")
    if any(_is_private_ipv4(match.group(1)) for match in _IPV4_RE.finditer(line)):
        categories.append("private_ipv4")
    if any(rx.search(line) for rx in _PERSONAL_PATH_RES):
        categories.append("personal_path")
    if _internal_domain_hits(line):
        categories.append("internal_domain")
    if _device_id_hits(line):
        categories.append("device_id")
    return categories


def scan_text(text: str) -> List[Dict[str, object]]:
    """扫一段文本，返回 ``[{"line": 行号, "category": 类别}, …]``。

    行号从 1 起。同一行同一类别只报一条（一条日志里有四个私网地址时，
    输出仍是「类别 文件:行号」一行）。返回值不含命中的原值。
    """
    hits: List[Dict[str, object]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for category in scan_line(line):
            hits.append({"line": number, "category": category})
    return hits


def read_text(path: Path) -> Optional[str]:
    """读文本文件；不是 UTF-8 文本（图片、压缩包）返回 ``None``。

    二进制文件读不出文本，扫不了——这里返回 ``None`` 让调用方跳过，
    不把解码错误抛给调用方（一堆二进制附件不该让整次扫描失败）。
    """
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def scan_file(path) -> List[Dict[str, object]]:
    """扫一个文件，返回同 :func:`scan_text` 的结构（不含文件名）。

    文件读不出或不是 UTF-8 文本时返回空列表。
    """
    text = read_text(Path(path))
    if text is None:
        return []
    return scan_text(text)


def _iter_files(paths: Iterable, glob_patterns: Sequence[str]) -> List[Path]:
    """把路径清单展开成文件清单。

    路径可以是文件（直接收）或目录（按 ``glob_patterns`` 收，目录不存在时跳过）。
    """
    files: List[Path] = []
    for raw in paths or ():
        path = Path(raw)
        if path.is_file():
            files.append(path)
            continue
        if not path.is_dir():
            continue
        found = set()
        for pattern in glob_patterns or ("**/*",):
            for item in path.glob(pattern):
                if item.is_file():
                    found.add(item)
        files.extend(sorted(found))
    return files


def _display_path(path: Path) -> str:
    """输出用的路径：仓库内给相对路径（POSIX 形态），仓库外给原样绝对路径。"""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(path)


def scan_paths(paths, glob_patterns) -> Dict[str, object]:
    """扫一组路径，返回汇总。

    ``paths`` 是文件或目录清单，``glob_patterns`` 是目录下的取文件模式
    （目录给空模式时收目录下全部文件）。返回：

    ``{"rule_version": str, "hits": int, "by_category": {类别: 数},
       "locations": [{"file": str, "line": int, "category": str}]}``

    ``hits`` 是命中位置数（同一文件同一行同一类别算一处）。位置里只有
    文件与行号，没有命中的原值。
    """
    by_category = {category: 0 for category in CATEGORIES}
    locations: List[Dict[str, object]] = []
    for path in _iter_files(paths, glob_patterns):
        for hit in scan_file(path):
            category = str(hit["category"])
            by_category[category] += 1
            locations.append({
                "file": _display_path(path),
                "line": int(hit["line"]),
                "category": category,
            })
    return {
        "rule_version": SCAN_RULE_VERSION,
        "hits": len(locations),
        "by_category": by_category,
        "locations": locations,
    }
