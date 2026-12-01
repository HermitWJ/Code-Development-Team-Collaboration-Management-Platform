"""输出解析与校验：把模型的自由文本压成可落库、可核对的结构。

三条硬规则都在这里执行，不依赖模型自觉：
1. 严重级别只有 p0/p1/p2，blocker/major/minor/info 一律归一；
2. 意见行号必须落在本次改动的行集合里，越界直接丢弃并计数；
3. 安全六类必须齐全，缺的补 unknown 并写明原因。
"""

import json
import re

SEVERITIES = ("p0", "p1", "p2")
SEVERITY_MAP = {
    "p0": "p0",
    "blocker": "p0",
    "major": "p1",
    "p1": "p1",
    "minor": "p2",
    "p2": "p2",
    "info": "p2",
}

COVERAGE_STATUSES = ("satisfied", "violated", "unknown")
COVERAGE_MAP = {
    "satisfied": "satisfied",
    "met": "satisfied",
    "满足": "satisfied",
    "violated": "violated",
    "missing": "violated",
    "不满足": "violated",
    "unknown": "unknown",
    "无法判断": "unknown",
    "unsure": "unknown",
}

SECURITY_STATUSES = ("pass", "finding", "na", "unknown")

# 六类必查清单：顺序固定，缺项由后处理补齐
SECURITY_CATEGORIES = (
    ("authz", "越权/IDOR"),
    ("xss", "富文本/XSS"),
    ("secret", "密钥/凭据入库"),
    ("sql", "SQL 拼接"),
    ("path", "文件路径穿越"),
    ("exec", "命令执行/反序列化"),
)

ISSUE_CATEGORIES = ("correctness", "security", "redundancy", "requirement")
CATEGORY_MAP = {
    "correctness": "correctness",
    "bug": "correctness",
    "正确性": "correctness",
    "security": "security",
    "安全": "security",
    "redundancy": "redundancy",
    "duplicate": "redundancy",
    "冗余": "redundancy",
    "requirement": "requirement",
    "需求": "requirement",
}

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def added_lines_from_patch(patch):
    """从 unified diff 里取「新代码侧」的改动行号集合。

    只认 '+' 开头的行（排除 '+++' 文件头），空行前缀的上下文行只推进行号。
    """
    lines = set()
    new_no = 0
    for raw in (patch or "").splitlines():
        match = HUNK_RE.match(raw)
        if match:
            new_no = int(match.group(1))
            continue
        if not new_no:
            continue
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            lines.add(new_no)
            new_no += 1
        elif raw.startswith("-"):
            continue
        else:
            new_no += 1
    return lines


def build_allowed_lines(patches):
    """{path: set(改动的行号)}，供行号校验用。"""
    return {
        path: added_lines_from_patch(text)
        for path, text in (patches or {}).items()
    }


def _clamp_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _text(value, limit=200):
    return str(value or "").strip()[:limit]


def strip_fence(text):
    """模型常把 JSON 包在 ```json 里，这里剥掉外壳再解析。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return raw.strip()


def parse_payload(content):
    """解析模型输出；允许前后有少量解释文字。"""
    raw = strip_fence(content)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None


def normalize_severity(value):
    return SEVERITY_MAP.get(str(value or "").strip().lower(), "p2")


def normalize_coverage(rows, acceptance_items):
    """需求符合度：以需求单的验收标准为准，模型多出来的条目丢弃。

    返回 (rows, gaps)。没有验收标准时 gaps 会带原因，供 UI 显示"缺什么"。
    """
    by_text = {item["text"]: item for item in acceptance_items}
    result = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        text = _text(row.get("requirement"), 300)
        status = COVERAGE_MAP.get(str(row.get("status") or "").strip().lower())
        if not text or status is None:
            continue
        if by_text and text not in by_text:
            # 允许模型改写措辞：按包含关系回落到最接近的一条
            matched = next(
                (key for key in by_text if key in text or text in key), None
            )
            if matched is None:
                continue
            text = matched
        result.append(
            {
                "requirement": text,
                "status": status,
                "evidence": _text(row.get("evidence"), 200),
                "confidence": _text(row.get("confidence"), 8) or "medium",
                "missing_info": _text(row.get("missing_info"), 200),
            }
        )
    seen = {row["requirement"] for row in result}
    gaps = []
    for item in acceptance_items:
        if item["text"] not in seen:
            result.append(
                {
                    "requirement": item["text"],
                    "status": "unknown",
                    "evidence": "",
                    "confidence": "low",
                    "missing_info": "模型未给出该条的判定",
                }
            )
            gaps.append(item["text"])
    return result, gaps


def normalize_security(rows):
    """安全六类：缺项补 unknown，保持固定顺序，便于"没写"和"没问题"区分。"""
    given = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("category") or "").strip().lower()
        if key not in dict(SECURITY_CATEGORIES):
            continue
        status = str(row.get("status") or "").strip().lower()
        given[key] = {
            "category": key,
            "name": dict(SECURITY_CATEGORIES)[key],
            "status": status if status in SECURITY_STATUSES else "unknown",
            "evidence": _text(row.get("evidence"), 200),
            "note": _text(row.get("note"), 300),
        }
    result = []
    for key, name in SECURITY_CATEGORIES:
        if key in given:
            result.append(given[key])
        else:
            result.append(
                {
                    "category": key,
                    "name": name,
                    "status": "unknown",
                    "evidence": "",
                    "note": "本次未给出该类结论，需人工确认",
                }
            )
    return result


def normalize_issues(rows, allowed_lines, max_issues):
    """行号校验 + 去重 + 上限裁剪；返回 (kept, dropped)。

    丢弃的每一条都记账（进 run.counts.dropped 与 trace），
    因为"编了一个不存在的行号"本身是重要信号。
    """
    kept = []
    dropped = []
    seen = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = _text(row.get("file_path"), 512).lstrip("./")
        line_no = _clamp_int(row.get("line_no"))
        if not path or line_no <= 0:
            dropped.append({"reason": "missing_location", "row": row})
            continue
        valid = allowed_lines.get(path)
        if valid is None or line_no not in valid:
            dropped.append(
                {"reason": "line_out_of_range", "path": path, "line_no": line_no}
            )
            continue
        title = _text(row.get("title"), 200)
        key = (path, line_no, title)
        if key in seen:
            continue
        seen.add(key)
        category = CATEGORY_MAP.get(
            str(row.get("category") or "").strip().lower(), "correctness"
        )
        kept.append(
            {
                "file_path": path,
                "line_no": line_no,
                "severity": normalize_severity(row.get("severity")),
                "category": category,
                "title": title or "未命名问题",
                "evidence": _text(row.get("evidence"), 400),
                "impact": _text(row.get("impact"), 400),
                "suggestion": _text(row.get("suggestion"), 400),
                "violates": _text(row.get("violates"), 200),
                "confidence": _text(row.get("confidence"), 8) or "medium",
                "needs_human": bool(row.get("needs_human")),
                "carried_from": _clamp_int(row.get("carried_from")) or None,
            }
        )
    kept.sort(key=lambda item: SEVERITIES.index(item["severity"]))
    if len(kept) > max_issues:
        dropped.extend(
            {"reason": "over_limit", "row": item} for item in kept[max_issues:]
        )
        kept = kept[:max_issues]
    return kept, dropped


def _reconcile_security_with_issues(security, issues):
    """安全 finding 必须能落到一条具体意见上，否则降级为 unknown。

    这一步防的是"安全表报了问题、问题表却空着"的自相矛盾输出：
    结论只要说到"有问题"，就必须有一行能被点开核对。
    """
    security_issues = [
        item for item in issues if item["category"] == "security"
    ]
    if security_issues:
        return security
    for row in security:
        if row["status"] == "finding":
            row["status"] = "unknown"
            note = row.get("note") or ""
            row["note"] = (
                f"{note}；模型未给出可定位的问题行，需人工确认".strip("；")
            )[:300]
    return security


def compute_verdict(issues, coverage, security):
    """三态结论：发现问题 / 未发现问题 / 无法判断。

    顺序很重要：
    1. 有任何意见（含 P2）就是「发现问题」——"没问题"不能和"有建议"并存；
    2. 验收标准有 violated 也算发现问题；
    3. 一条验收标准都没法判断、六类安全也没一项 pass，就是「无法判断」，
       不能拿 unknown 冒充 clean；
    4. 其余才是 clean —— 没问题就是没问题，不为凑数制造意见。
    """
    if issues:
        return "issues_found"
    if any(row["status"] == "violated" for row in coverage):
        return "issues_found"
    if not coverage:
        return "insufficient_info"
    verified = any(
        row["status"] == "satisfied" for row in coverage
    ) or any(row["status"] == "pass" for row in security)
    if not verified:
        return "insufficient_info"
    return "clean"


def normalize_result(payload, allowed_lines, acceptance_items, max_issues):
    """把模型 payload 压成落库结构，返回 (result, meta)。"""
    coverage, coverage_gaps = normalize_coverage(
        (payload or {}).get("requirement_coverage"), acceptance_items
    )
    issues, dropped = normalize_issues(
        (payload or {}).get("issues"), allowed_lines, max_issues
    )
    security = normalize_security((payload or {}).get("security_check"))
    security = _reconcile_security_with_issues(security, issues)
    verdict = compute_verdict(issues, coverage, security)
    counts = {
        "p0": sum(1 for item in issues if item["severity"] == "p0"),
        "p1": sum(1 for item in issues if item["severity"] == "p1"),
        "p2": sum(1 for item in issues if item["severity"] == "p2"),
        "dropped": len(dropped),
    }
    result = {
        "verdict": verdict,
        "summary": _text((payload or {}).get("summary"), 1000),
        "requirement_coverage": coverage,
        "security_check": security,
        "issues": issues,
        "counts": counts,
        "fixed_previous": [
            _clamp_int(item)
            for item in ((payload or {}).get("fixed_previous") or [])
            if _clamp_int(item)
        ],
        "not_covered": [
            _text(item, 200)
            for item in ((payload or {}).get("not_covered") or [])
            if _text(item, 200)
        ],
    }
    meta = {
        "dropped": dropped,
        "coverage_gaps": coverage_gaps,
    }
    return result, meta
