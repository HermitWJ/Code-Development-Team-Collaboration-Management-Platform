"""L0 确定性规则全扫：不花 token，覆盖全部变更文件。

为什么要有这层：安全类问题大部分是"模式"而不是"理解"——硬编码密钥、SQL 拼接、
命令执行、裸 except、可变默认参数，用正则/AST 就能覆盖 100% 的改动行，既便宜又稳定，
不需要让模型读一遍全部代码。模型只负责"规则说不清"的部分（需求、接口、业务逻辑、冗余语义）。

输出与模型意见同构（file_path/line_no/severity/title/evidence/suggestion/confidence），
并且只报告落在"本次新增/修改行"上的命中，保持"只评改动"的边界。
"""

import ast
import re

SECRET_ASSIGN = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|access[_-]?key)\b\s*[:=]\s*"
    r"['\"]([A-Za-z0-9_\-]{12,})['\"]"
)
PRIVATE_KEY = re.compile(r"-----BEGIN (RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")
SQL_CONCAT = re.compile(
    r"(?i)(execute|executemany|raw)\s*\(\s*(f['\"]|['\"][^'\"]*['\"]\s*%|"
    r"['\"][^'\"]*['\"]\s*\+|['\"][^'\"]*['\"]\s*\.format)"
)
SHELL_EXEC = re.compile(
    r"(?i)\b(os\.system|os\.popen|subprocess\.(run|call|Popen|check_output))\s*\("
)
EVAL_CALL = re.compile(r"(?i)\b(eval|exec)\s*\(")
BARE_EXCEPT = re.compile(r"^\s*except\s*(Exception)?\s*:\s*$")
MUTABLE_DEFAULT = re.compile(r"def\s+\w+\s*\([^)]*=\s*(\[\]|\{\})\s*[,)]")
SCOPED_QUERY = re.compile(r"\.(objects)\.(get|filter)\(\s*(id|pk)\s*=")
TEAM_FILTER = re.compile(r"team(_id)?\s*=")

SEVERITY_BY_DIM = {
    "security": "p0",
    "reliability": "p1",
    "redundancy": "p2",
}

MAX_PER_RULE = 20


def _added_line_numbers(patch):
    """新增行的新文件行号集合，用于把命中限制在改动行上。"""
    numbers = set()
    new_no = 0
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                new_no = int(match.group(1))
            continue
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            numbers.add(new_no)
            new_no += 1
        elif line.startswith("-"):
            continue
        else:
            new_no += 1
    return numbers


def _added_rows(patch):
    rows = {}
    new_no = 0
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                new_no = int(match.group(1))
            continue
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            rows[new_no] = line[1:]
            new_no += 1
        elif line.startswith("-"):
            continue
        else:
            new_no += 1
    return rows


def _finding(path, line_no, dimension, title, evidence, suggestion,
             confidence="certain"):
    return {
        "file_path": path,
        "line_no": line_no,
        "severity": SEVERITY_BY_DIM.get(dimension, "p2"),
        "title": title,
        "evidence": evidence,
        "suggestion": suggestion,
        "confidence": confidence,
        "violates": "",
        "dimension": dimension,
        "source": "rule",
    }


def _next_lines(rows, line_no, count=2):
    """取命中行后面几行：多行查询常把 team_id 写在下一行。"""
    parts = [rows.get(line_no, "")]
    for offset in range(1, count + 1):
        parts.append(rows.get(line_no + offset, ""))
    return "\n".join(parts)


def _scan_lines(path, rows, findings):
    hits = 0
    for line_no, text in sorted(rows.items()):
        stripped = text.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if SECRET_ASSIGN.search(text) or PRIVATE_KEY.search(text):
            if "example" not in text.lower() and "xxx" not in text.lower():
                findings.append(
                    _finding(
                        path, line_no, "security", "硬编码密钥/口令",
                        stripped[:160], "改从环境变量或配置中心读取，密钥不落代码",
                    )
                )
                hits += 1
        if SQL_CONCAT.search(text):
            findings.append(
                _finding(
                    path, line_no, "security", "SQL 拼接（注入风险）",
                    stripped[:160], "改用参数化查询（占位符 + params）",
                )
            )
            hits += 1
        if SHELL_EXEC.search(text) or EVAL_CALL.search(text):
            findings.append(
                _finding(
                    path, line_no, "security", "命令执行/动态求值",
                    stripped[:160], "确认输入来源可信；shell 用列表参数、禁用 eval",
                )
            )
            hits += 1
        if BARE_EXCEPT.match(text):
            findings.append(
                _finding(
                    path, line_no, "reliability", "裸 except 吞掉异常",
                    stripped[:160], "捕获具体异常类型并记录日志/给出可读错误",
                )
            )
            hits += 1
        if MUTABLE_DEFAULT.search(text):
            findings.append(
                _finding(
                    path, line_no, "reliability", "可变默认参数",
                    stripped[:160], "默认值用 None，函数内再初始化",
                )
            )
            hits += 1
        looks_like_write = ".update(" in text or ".delete(" in text
        id_from_object = re.search(r"\bid=\w+\.(id|pk)\b", text)
        if (
            SCOPED_QUERY.search(text)
            and not looks_like_write
            and not id_from_object
            and not str(path).endswith(("smoke_test.py", "tests.py"))
            and "/tests/" not in str(path)
            and "/test/" not in str(path)
            and not TEAM_FILTER.search(_next_lines(rows, line_no))
        ):
            findings.append(
                _finding(
                    path, line_no, "security", "主键查询未见归属校验",
                    stripped[:160],
                    "确认调用方已按 team 过滤，或查询时显式带上 team_id",
                    confidence="suspected",
                )
            )
            hits += 1
        if hits >= MAX_PER_RULE:
            break
    return hits


def _scan_unused_imports(path, source, findings):
    """用 AST 找"导入了但没用到"的名字——删掉即减少维护成本。"""
    if not path.endswith(".py"):
        return 0
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = (alias.asname or alias.name).split(".")[0]
                imported[name] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    continue
                imported[alias.asname or alias.name] = node.lineno
    if not imported:
        return 0
    used = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
    } | {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
    }
    hits = 0
    for name, line_no in imported.items():
        if name in used or name == "annotations":
            continue
        findings.append(
            _finding(
                path, line_no, "redundancy", "导入了但未使用",
                f"import {name}", "删除未使用的导入",
            )
        )
        hits += 1
    return hits


def _scan_duplicate_blocks(path, rows, findings, min_lines=12):
    """同一文件内完全一致的连续 12 行才算重复。

    曾经按 8 行窗口 + 去空行后比较，导致相邻窗口互相"重复"，
    一条新文件能刷出十几条误报，因此收紧到：整块逐行完全一致、
    非空行足够多、两处间隔不小于块长、每个文件最多 2 条。
    """
    numbers = sorted(rows)
    seen = {}
    hits = 0
    window = min_lines
    for start in range(0, max(0, len(numbers) - window + 1)):
        chunk = numbers[start:start + window]
        if chunk[-1] - chunk[0] != window - 1:
            continue
        body = [rows[no].rstrip() for no in chunk]
        meaningful = [line for line in body if line.strip()]
        if len(meaningful) < window * 2 // 3:
            continue
        if len({line.strip() for line in meaningful}) < window // 3:
            continue
        if sum(len(line) for line in meaningful) < 300:
            continue
        key = "\n".join(body)
        first = seen.get(key)
        if first is not None and chunk[0] - first >= window:
            findings.append(
                _finding(
                    path, chunk[0], "redundancy", "重复代码块",
                    f"与第 {first} 行起的 {window} 行完全一致",
                    "抽成函数/常量复用，避免两处逻辑漂移",
                    confidence="suspected",
                )
            )
            hits += 1
            if hits >= 2:
                break
        else:
            seen.setdefault(key, chunk[0])
    return hits


SKIP_SUFFIXES = (".md", ".json", ".svg", ".png", ".jpg", ".map", ".lock")
SKIP_PARTS = ("/migrations/", "/dist/", "/build/", "/static/", "package-lock")


def _skip_file(path, is_low_value):
    text = str(path or "").lower()
    if text.endswith(SKIP_SUFFIXES):
        return True
    if any(part in text for part in SKIP_PARTS):
        return True
    return bool(is_low_value and is_low_value(path))


def scan(ctx, is_low_value):
    """全量规则扫描：返回 (findings, stats)。"""
    findings = []
    files = 0
    for row in ctx["files"]:
        path = row["path"]
        if _skip_file(path, is_low_value):
            continue
        patch = ctx["patches"].get(path) or ""
        rows = _added_rows(patch)
        if not rows:
            continue
        files += 1
        _scan_lines(path, rows, findings)
        _scan_unused_imports(path, patch, findings)
        _scan_duplicate_blocks(path, rows, findings)
    return findings, {"files": files, "findings": len(findings)}
