"""维度矩阵：按五个维度组织结论，并给出每一维的"通过 / 有问题 / 无法判断"。

关键原则：
- 规则全扫覆盖过的维度（安全/可靠性/冗余），**不因为模型只看片段就判 unknown**；
  模型只抽查，规则才是全量依据；
- 只有"缺输入"的维度（需求缺验收标准、契约无变更）才允许 unknown；
- 每个维度带上本维度下的意见、已排除项、待确认项，页面按维度展开。
"""

DIMENSIONS = [
    ("security", "安全"),
    ("reliability", "可靠性"),
    ("contract", "接口契约"),
    ("requirement", "需求符合"),
    ("redundancy", "冗余"),
]

PASS = "pass"
FINDING = "finding"
UNKNOWN = "unknown"


def _dim_of(item, default="reliability"):
    return item.get("dimension") or default


def _collect(issues, dismissed, questions, key):
    items = []
    for issue in issues:
        if _dim_of(issue) != key:
            continue
        items.append(
            {
                "kind": "finding",
                "severity": issue.get("severity", "p2"),
                "title": issue.get("title") or "",
                "file_path": issue.get("file_path") or "",
                "line_no": int(issue.get("line_no") or 0),
                "confidence": issue.get("confidence") or "verified",
            }
        )
    for row in dismissed:
        if _dim_of(row) != key:
            continue
        items.append(
            {
                "kind": "dismissed",
                "title": row.get("question") or "",
                "file_path": row.get("file_path") or "",
                "line_no": int(row.get("line_no") or 0),
                "note": row.get("conclusion") or "",
            }
        )
    for row in questions:
        if _dim_of(row) != key:
            continue
        items.append(
            {
                "kind": "open",
                "title": row.get("question") or "",
                "file_path": row.get("file_path") or "",
                "line_no": int(row.get("line_no") or 0),
                "note": row.get("why_not_ai") or "",
            }
        )
    return items


def build(result, rule_stats=None, contract_stats=None):
    """返回 [{key,label,status,findings,open,dismissed,note,items}]。"""
    issues = result.get("issues") or []
    questions = result.get("open_questions") or []
    dismissed = result.get("dismissed") or []
    coverage = result.get("requirement_coverage") or []
    security = result.get("security_check") or []
    rule_stats = rule_stats or {}
    contract_stats = contract_stats or {}
    rule_files = int(rule_stats.get("files") or 0)
    contract_files = int(contract_stats.get("files") or 0)

    rows = []
    for key, label in DIMENSIONS:
        items = _collect(issues, dismissed, questions, key)
        findings = sum(1 for item in items if item["kind"] == "finding")
        open_count = sum(1 for item in items if item["kind"] == "open")
        dismissed_count = sum(1 for item in items if item["kind"] == "dismissed")
        note = ""

        if key == "requirement":
            if not coverage:
                status = UNKNOWN
                note = "需求单没有验收标准，无法逐条对照"
            elif any(row.get("status") == "violated" for row in coverage):
                status = FINDING
                findings = sum(
                    1 for row in coverage if row.get("status") == "violated"
                )
                note = "有验收标准未满足"
            elif all(row.get("status") == "unknown" for row in coverage):
                status = UNKNOWN
                note = "验收标准缺少可核对的行为描述（如“代码无安全问题”）"
            else:
                status = PASS
                note = "验收标准逐条已满足"
        elif findings:
            status = FINDING
        elif key == "contract":
            status = PASS
            note = (
                f"检查 {contract_files} 个 serializer/urls 文件，无命中"
                if contract_files
                else "本次没有契约相关文件变更"
            )
        elif open_count:
            status = UNKNOWN
            note = f"{open_count} 项待人工确认"
        elif key in ("security", "reliability", "redundancy") and rule_files:
            status = PASS
            note = f"规则全扫 {rule_files} 个文件，无命中"
        else:
            status = UNKNOWN
            note = "本轮没有覆盖到可判断的改动"

        rows.append(
            {
                "key": key,
                "label": label,
                "status": status,
                "findings": findings,
                "open": open_count,
                "dismissed": dismissed_count,
                "note": note,
                "items": items,
            }
        )
        if key == "security":
            row_checks = security
            rows[-1]["checks"] = row_checks
        if key == "requirement":
            rows[-1]["coverage"] = coverage
    return rows
