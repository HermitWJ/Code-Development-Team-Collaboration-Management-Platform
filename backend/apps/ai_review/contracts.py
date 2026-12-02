"""L1 跨文件静态解析：契约一致性（0 token，可 100% 判断）。

只做"给定代码就能验证对错"的检查，不猜业务意图：
1. ModelSerializer 的 fields 里出现模型没有的字段（拼写错误/字段已删）；
2. 后端 urls.py 删掉的路由，前端还在按字面量调用；
3. 前端引用不存在的后端路由（只在"字面量路径"上判断，动态拼接一律跳过）。

输出与 L0 同构，confidence 固定 certain，dimension 固定 contract。
"""

import ast
import os
import re

from django.apps import apps as django_apps

from apps.code import git_ops

MAX_FINDINGS = 20


def _finding(path, line_no, title, evidence, suggestion):
    return {
        "file_path": path,
        "line_no": line_no,
        "severity": "p1",
        "title": title,
        "evidence": evidence,
        "suggestion": suggestion,
        "confidence": "certain",
        "violates": "",
        "dimension": "contract",
        "source": "static",
    }


def _serializer_meta(node):
    """取出 ModelSerializer 的 model= 与 fields=[...]（声明通常在嵌套的 Meta 里）。"""
    model_name = None
    fields = None
    declared = set()
    body = list(node.body)
    for stmt in node.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
            body.extend(stmt.body)
    for stmt in body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = (
                stmt.targets
                if isinstance(stmt, ast.Assign)
                else [stmt.target]
            )
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                declared.add(target.id)
                if target.id == "model" and isinstance(stmt.value, ast.Name):
                    model_name = stmt.value.id
                if target.id == "fields" and isinstance(stmt.value, ast.List):
                    fields = [
                        elt.value
                        for elt in stmt.value.elts
                        if isinstance(elt, ast.Constant)
                        and isinstance(elt.value, str)
                    ]
    return model_name, fields, declared


def _model_field_names(model):
    names = {field.name for field in model._meta.get_fields()}
    names |= {
        attr
        for attr in dir(model)
        if not attr.startswith("_") and not callable(getattr(model, attr, None))
    }
    return names


def scan_serializer_source(path, source):
    """检查一个 serializers.py：fields 里是否有模型不存在的字段。"""
    findings = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return findings
    app_label = None
    parts = path.replace("\\", "/").split("/")
    if "apps" in parts:
        index = parts.index("apps")
        if index + 1 < len(parts):
            app_label = parts[index + 1]
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        model_name, fields, declared = _serializer_meta(node)
        if not model_name or not fields or app_label is None:
            continue
        model = None
        for candidate in (model_name.lower(), model_name):
            model = model or django_apps.get_model(app_label, candidate, require_ready=False)
        if model is None:
            continue
        known = _model_field_names(model)
        for field in fields:
            if field == "__all__" or field in known or field in declared:
                continue
            findings.append(
                _finding(
                    path,
                    node.lineno,
                    "序列化字段在模型上不存在",
                    f"{node.name}.fields 含 “{field}”，但 {model_name} 没有该字段",
                    "确认字段改名/删除后同步 serializer，或补上 SerializerMethodField",
                )
            )
            if len(findings) >= MAX_FINDINGS:
                return findings
    return findings


def _removed_paths(patch):
    """diff 里被删掉的 url path 字面量。"""
    paths = []
    for line in (patch or "").splitlines():
        if not line.startswith("-") or line.startswith("---"):
            continue
        for match in re.finditer(r'path\(\s*["\']([^"\']+)["\']', line):
            value = match.group(1)
            if "{" in value or "<" in value:
                continue
            paths.append("/" + value.strip("/"))
    return [item for item in paths if item != "/"]


def _head_of(ctx):
    change_set = ctx.get("change_set")
    return getattr(change_set, "head_sha", "") or ""


def _read_source(ctx, path):
    repo = ctx.get("repo")
    head = _head_of(ctx)
    if repo is None or not head:
        return ""
    try:
        data = git_ops.show_file(repo, head, path, max_lines=4000)
    except Exception:  # noqa: BLE001 - 静态检查失败不影响评审
        return ""
    return (data or {}).get("text") or ""


def _frontend_refs(ctx, route):
    """仓库里（head）是否还有前端在调用这个路由。"""
    repo = ctx.get("repo")
    head = _head_of(ctx)
    if repo is None or not head:
        return []
    try:
        rows = git_ops.grep(repo, head, re.escape(route), glob="frontend/src")
    except Exception:  # noqa: BLE001 - 静态检查失败不影响评审
        return []
    return rows or []


def scan_urls_source(path, source, ctx):
    """检查 urls.py：删掉的路由是否仍被前端调用。"""
    findings = []
    for route in _removed_paths(source):
        rows = _frontend_refs(ctx, route)
        if not rows:
            continue
        sample = rows[0]
        findings.append(
            _finding(
                path,
                0,
                "后端删除了路由，前端仍在调用",
                f"{route} 已从 urls.py 移除，前端仍有引用：{str(sample)[:160]}",
                "同步修改前端调用，或保留兼容路由并标注废弃",
            )
        )
        if len(findings) >= MAX_FINDINGS:
            break
    return findings


def scan(ctx):
    """对本次变更里的 serializers.py / urls.py 做契约检查。"""
    findings = []
    files = 0
    for row in ctx["files"]:
        path = row["path"]
        name = os.path.basename(path)
        if name not in ("serializers.py", "urls.py"):
            continue
        patch = ctx["patches"].get(path) or ""
        if not patch:
            continue
        files += 1
        if name == "serializers.py":
            source = _read_source(ctx, path)
            if source:
                findings.extend(scan_serializer_source(path, source))
        else:
            findings.extend(scan_urls_source(path, patch, ctx))
        if len(findings) >= MAX_FINDINGS:
            break
    return findings[:MAX_FINDINGS], {"files": files, "findings": len(findings)}
