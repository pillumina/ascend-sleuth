"""trace 归因到 skill 可变异区的静态映射。

这是“自动选点”的边界：系统从归因组件里选已登记的区，不向用户要区；
没有匹配项就返回空，让 self-evolve 记 insufficient，而不是猜。
"""

from dataclasses import dataclass
from typing import Dict, List

from .targets.base import DEFAULT_TARGET


@dataclass(frozen=True)
class RegionSpec:
    id: str
    skill: str
    components: tuple
    description: str
    target_kind: str = DEFAULT_TARGET
    paths: tuple = ()
    markers: tuple = ()
    test_paths: tuple = ()


REGIONS: Dict[str, RegionSpec] = {
    "diagnose.routing_hints": RegionSpec(
        id="diagnose.routing_hints", skill="diagnose",
        components=("routing", "triage", "routing_miss"),
        description="triage 提示、追问顺序、路由提示；不改 phase/工具/schema",
        markers=("triage", "路由", "追问", "routing"),
    ),
    "diagnose.verification_checklist": RegionSpec(
        id="diagnose.verification_checklist", skill="diagnose",
        components=("quickly_check", "verification", "case_hit", "diagnosis"),
        description="候选验证与证据检查顺序；不改 case 内容与输出 schema",
        markers=("quickly_check", "验证", "候选", "排除"),
    ),
    "diagnose.trace_evidence": RegionSpec(
        id="diagnose.trace_evidence", skill="diagnose",
        components=("skill:diagnose step<trace写作 evidence 落盘>", "trace_evidence"),
        description="trace 写作与 evidence 落盘步骤的说明；不改 trace schema",
        markers=("trace", "evidence", "证据"),
    ),
    "diagnose.source_usage": RegionSpec(
        id="diagnose.source_usage", skill="diagnose",
        components=("source_usage", "source_fetch", "source_query", "source_analysis"),
        description="源码访问策略：缓存优先、固定 ref、限定路径与 grep 范围、失败停止；不改知识内容/schema",
        markers=("源码分析", "src_fetch", "grep 定位", "source_analysis"),
    ),
    "diagnose.knowledge_usage": RegionSpec(
        id="diagnose.knowledge_usage", skill="diagnose",
        components=("knowledge_usage", "case_retrieval", "case_loading", "reference_lookup"),
        description="知识检索顺序、读索引/全文时机、候选数、reference 查询与停止条件；不改 case 内容/schema",
        markers=("知识", "reference", "索引", "全文", "候选数"),
    ),
    "knowledge.case_content": RegionSpec(
        id="knowledge.case_content", skill="knowledge", target_kind="knowledge",
        components=("case_content", "case_miss", "wrong_case"),
        description="单条 case 的内容/判别力；走 rubric 与人工审",
        markers=("症状", "symptoms", "quickly_check", "判别"),
    ),
    "knowledge.reference_content": RegionSpec(
        id="knowledge.reference_content", skill="knowledge", target_kind="knowledge",
        components=("reference_content", "reference_miss"),
        description="reference 词条的事实/范围；走 rubric 与人工审",
        markers=("词条", "适用范围", "来源", "scope"),
    ),
    "harness.scheduler": RegionSpec(
        id="harness.scheduler", skill="harness", target_kind="harness",
        components=("harness_scheduler", "scheduler", "budget", "stop"),
        description="调度、控制流、预算与停止条件；高风险，走 end-to-end 回归",
        paths=("scripts/", "eval/"),
        markers=("scheduler", "调度", "budget", "预算", "stop", "停止"),
    ),
    # tooling 区改的是工具本身，不是使用工具的提示文本。
    "tooling.source_fetch": RegionSpec(
        id="tooling.source_fetch", skill="tooling", target_kind="tooling",
        components=("source_fetch", "source_cache", "source_retry"),
        description="源码获取工具的缓存、重试、ref 解析与失败停止；不改诊断 skill 的指示",
        paths=("scripts/src_fetch.py", "source-catalog.d"),
        test_paths=("tests/test_src_fetch.py", "tests/test_source_catalog.py", "tests/test_src_fetch_scenarios.py"),
        markers=("src_fetch", "cache", "缓存", "retry", "重试", "ref"),
    ),
    "tooling.source_catalog": RegionSpec(
        id="tooling.source_catalog", skill="tooling", target_kind="tooling",
        components=("source_catalog", "source_catalog_miss"),
        description="源码仓与签名候选表（数据，不改解析代码）",
        paths=("source-catalog.d",),
        markers=("catalog", "repo", "仓", "签名", "signature"),
    ),
}


def resolve_region(identifier: str):
    """Combine registered scopes of one target without granting new paths."""
    if identifier in REGIONS:
        return REGIONS[identifier]
    names = []
    for name in str(identifier).split("+"):
        names.extend([key for key, member in REGIONS.items() if member.skill == name]
                     if name in ("diagnose", "tooling") else [name])
    names = list(dict.fromkeys(names))
    if len(names) < 2 or len(set(names)) != len(names):
        return None
    members = [REGIONS.get(name) for name in names]
    if any(member is None for member in members):
        return None
    if len({(member.target_kind, member.skill) for member in members}) != 1:
        return None
    def union(field):
        return tuple(dict.fromkeys(value for member in members for value in getattr(member, field)))
    return RegionSpec(identifier, members[0].skill, union("components"),
                      "；".join(member.description for member in members),
                      members[0].target_kind, union("paths"), union("markers"), union("test_paths"))


def resolve_scope(identifier) -> List[RegionSpec]:
    """解析多范围标识；支持 Region id、diagnose/tooling 分组和资产类别名。"""
    tokens = identifier if isinstance(identifier, (list, tuple)) else str(identifier or "").split("+")
    members: List[RegionSpec] = []
    for raw in tokens:
        token = str(raw or "").strip()
        if not token:
            continue
        if token in REGIONS:
            members.append(REGIONS[token])
        elif token in ("diagnose", "tooling"):
            members.extend(item for item in REGIONS.values() if item.skill == token)
        elif token == "skills":
            members.extend(item for item in REGIONS.values() if item.target_kind == "skill")
        elif token == "knowledge":
            members.extend(item for item in REGIONS.values() if item.target_kind == "knowledge")
        elif token == "analyzers":
            # 旧类别只匹配明确登记的分析器，不能扩大到整个 Tooling。
            if "tooling.analyzers" in REGIONS:
                members.append(REGIONS["tooling.analyzers"])
        else:
            return []
    unique = {}
    for member in members:
        unique[member.id] = member
    return list(unique.values())


def recommend(components: Dict[str, Dict[str, int]]) -> List[Dict[str, object]]:
    """按硬归因数排序，返回可自动实验的区；没有就空。"""
    scored = []
    for region in REGIONS.values():
        hard = sum(
            int((components.get(component) or {}).get("hard", 0))
            for component in region.components
        )
        events = sum(
            int((components.get(component) or {}).get("events", 0))
            for component in region.components
        )
        if hard or events:
            scored.append({
                "region": region.id, "skill": region.skill,
                "target_kind": region.target_kind,
                "hard": hard, "events": events,
                "description": region.description,
            })
    return sorted(scored, key=lambda item: (-item["hard"], -item["events"], item["region"]))


def region_files(spec: RegionSpec) -> List[str]:
    """区域落到哪些文件或目录；只做静态映射，不读文件系统。"""
    if spec.paths:
        return list(spec.paths)
    if spec.target_kind == "knowledge":
        return ["references/" if "reference" in spec.id else "knowledge/"]
    return [f"skills/{spec.skill}/SKILL.md"]


def region_detail(spec: RegionSpec) -> Dict[str, object]:
    """给界面与实验配置用的区域说明：改哪里、边界是什么、靠哪些标记定位。"""
    return {"description": spec.description, "files": region_files(spec),
            "markers": list(spec.markers), "components": list(spec.components)}
