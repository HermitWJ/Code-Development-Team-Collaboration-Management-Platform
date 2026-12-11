import re

import bleach
from django.db.models import Count, Q
from rest_framework import serializers

from apps.common.exceptions import ApiError
from apps.common.validators import BRANCH_PATTERN, is_safe_clone_source
from apps.stories.commit_title import STORY_TYPES, STORY_TYPE_VALUES, build_commit_title
from apps.stories.models import (
    BranchCommit,
    Iteration,
    Project,
    Story,
    StoryTransition,
)
from apps.stories.state_machine import available_actions
from apps.teams.models import TeamMember
from apps.teams.serializers import user_brief, validate_repo_url

PRIORITY_VALUES = [value for value, _ in Story.PRIORITY_CHOICES]
STORY_TYPE_LABELS = dict(STORY_TYPES)
STATUS_LABELS = dict(Story.STATUS_CHOICES)
CATEGORY_LABELS = dict(Story.CATEGORY_CHOICES)
CATEGORY_VALUES = [value for value, _ in Story.CATEGORY_CHOICES]
# 迭代进度口径：验收通过与已发布都算「已完成」
DONE_STATUSES = (Story.STATUS_ACCEPTED, Story.STATUS_RELEASED)
DESCRIPTION_FORMATS = ["html", "markdown"]
PROJECT_SLUG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$")

# 富文本白名单：脚本标签、on* 事件属性、javascript: 链接一律由 bleach 剔除
RICH_TAGS = [
    "p", "br", "div", "span", "h1", "h2", "h3", "h4", "strong", "b",
    "em", "i", "u", "s", "strike", "ul", "ol", "li", "blockquote",
    "code", "pre", "hr", "a", "img", "video", "figure", "figcaption",
    "table", "thead", "tbody", "tr", "th", "td",
]
RICH_ATTRIBUTES = {
    "a": ["href", "title", "target", "rel"],
    "img": ["src", "alt", "width", "height"],
    "video": ["src", "controls", "width", "poster"],
    "td": ["colspan", "rowspan"],
    "th": ["colspan", "rowspan"],
}
RICH_PROTOCOLS = ["http", "https", "mailto"]


def sanitize_acceptance(value):
    """验收标准统一成 [{text}]：AI 评审靠它逐条核对，不接受富文本。

    兼容字符串数组与 {text} 对象数组；空白项丢弃，单条截断到 300 字，
    最多 30 条——超过这个量，人也不会真的逐条验收。
    """
    items = []
    for raw in value or []:
        text = raw.get("text") if isinstance(raw, dict) else raw
        text = re.sub(r"<[^>]+>", " ", str(text or ""))
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            items.append({"text": text[:300]})
        if len(items) >= 30:
            break
    return items


def sanitize_rich_text(value):
    """说明栏落库前净化：前端 v-html 展示的永远是这份服务端权威结果。"""
    text = re.sub(
        r"<(script|style|iframe|object)\b[^>]*>.*?</\1\s*>",
        "",
        value or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    return bleach.clean(
        text,
        tags=RICH_TAGS,
        attributes=RICH_ATTRIBUTES,
        protocols=RICH_PROTOCOLS,
        strip=True,
    )


def sanitize_markdown(value):
    """Markdown 说明保留原文：渲染端先转义再解析，服务端不能把它当 HTML 净化。

    bleach 会把 `>`、`<` 等 Markdown 语法符号改写成实体，导致落库后无法还原；
    这里只统一换行并移除控制字符，危险内容由渲染端「先转义、再解析」兜住。
    """
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)


def sanitize_description(value, description_format):
    if description_format == "markdown":
        return sanitize_markdown(value)
    return sanitize_rich_text(value)


def _validate_clone_url(value):
    """clone_url 会直接进 git clone：挡掉 ext:: 与以 `-` 开头的写法。"""
    text = (value or "").strip()
    if text and not is_safe_clone_source(text):
        raise serializers.ValidationError(
            "克隆地址需为 http(s)://、ssh://、git@ 或本机绝对路径"
        )
    return text


class ProjectSerializer(serializers.ModelSerializer):
    story_count = serializers.SerializerMethodField()
    commit_count = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = [
            "id", "name", "slug", "repo_url", "clone_url", "main_branch",
            "local_repo_path", "webhook_token", "sync_enabled",
            "description", "story_count", "commit_count",
            "created_at", "updated_at",
        ]

    def to_representation(self, instance):
        """敏感字段按角色裁剪：普通成员只看仓库地址，看不到凭据与服务器路径。

        - clone_url 可能内嵌只读 Deploy Key / 访问令牌；
        - local_repo_path 是服务器本地绝对路径；
        - webhook_token 是 webhook 入口的定位凭据。
        三者只有能改项目配置的管理者才需要，读接口一律不下发。
        """
        data = super().to_representation(instance)
        if not self.context.get("can_manage", False):
            for field in ("clone_url", "local_repo_path", "webhook_token"):
                data.pop(field, None)
        return data

    def get_story_count(self, obj):
        return Story.objects.filter(project=obj, is_deleted=False).count()

    def get_commit_count(self, obj):
        return BranchCommit.objects.filter(project=obj).count()


class ProjectCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=64, trim_whitespace=True)
    slug = serializers.CharField(max_length=32, trim_whitespace=True)
    repo_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    clone_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    sync_enabled = serializers.BooleanField(required=False, default=False)
    main_branch = serializers.CharField(max_length=128, default="main")
    local_repo_path = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    description = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )

    def validate_slug(self, value):
        if not PROJECT_SLUG_PATTERN.fullmatch(value):
            raise serializers.ValidationError("项目标识只允许字母、数字、点、下划线与短横线")
        return value

    def validate_repo_url(self, value):
        return validate_repo_url(value)

    def validate_clone_url(self, value):
        return _validate_clone_url(value)

    def validate_main_branch(self, value):
        branch = (value or "main").strip()
        if not BRANCH_PATTERN.fullmatch(branch):
            raise serializers.ValidationError("主分支名包含非法字符")
        return branch


class ProjectUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=64, required=False)
    clone_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    sync_enabled = serializers.BooleanField(required=False)
    repo_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    main_branch = serializers.CharField(
        max_length=128, required=False, allow_blank=True
    )
    local_repo_path = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    description = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )

    def validate_repo_url(self, value):
        return validate_repo_url(value)

    def validate_clone_url(self, value):
        return _validate_clone_url(value)

    def validate_main_branch(self, value):
        branch = (value or "main").strip()
        if not BRANCH_PATTERN.fullmatch(branch):
            raise serializers.ValidationError("主分支名包含非法字符")
        return branch


class BranchCommitSerializer(serializers.ModelSerializer):
    short_sha = serializers.SerializerMethodField()
    parents = serializers.SerializerMethodField()
    project_name = serializers.SerializerMethodField()
    story_no = serializers.SerializerMethodField()

    class Meta:
        model = BranchCommit
        fields = [
            "id", "project", "project_name", "story", "story_no",
            "branch_name", "base_branch", "sha", "short_sha", "title",
            "message", "author", "committed_at", "url",
            "additions", "deletions", "files_changed", "created_at",
            "parents", "fork_point_sha", "source",
        ]

    def get_short_sha(self, obj):
        return obj.sha[:8]

    def get_project_name(self, obj):
        return obj.project.name if obj.project_id else ""

    def get_story_no(self, obj):
        return obj.story.story_no if obj.story_id else ""

    def get_parents(self, obj):
        """父提交列表（merge commit 有两个），前端据此画提交树。"""
        return obj.parent_shas or []


class CommitItemSerializer(serializers.Serializer):
    sha = serializers.CharField(max_length=64)
    title = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    message = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    author = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    committed_at = serializers.DateTimeField(required=False, allow_null=True)
    url = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    additions = serializers.IntegerField(required=False, min_value=0, default=0)
    deletions = serializers.IntegerField(required=False, min_value=0, default=0)
    files_changed = serializers.IntegerField(required=False, min_value=0, default=0)


class CommitImportSerializer(serializers.Serializer):
    project_id = serializers.IntegerField(min_value=1)
    story_id = serializers.IntegerField(
        min_value=1, required=False, allow_null=True
    )
    branch_name = serializers.CharField(max_length=128)
    base_branch = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default=""
    )
    commits = CommitItemSerializer(many=True)

    def validate_branch_name(self, value):
        if not BRANCH_PATTERN.fullmatch(value):
            raise serializers.ValidationError("分支名包含非法字符")
        return value

    def validate_base_branch(self, value):
        if value and not BRANCH_PATTERN.fullmatch(value):
            raise serializers.ValidationError("基线分支名包含非法字符")
        return value


class _AssigneeMixin:
    def validate_assignee_id(self, value):
        if value is None:
            return None
        team_id = self.context.get("team_id")
        if not TeamMember.objects.filter(team_id=team_id, user_id=value).exists():
            raise ApiError(400, "INVALID_PARAM", "负责人必须是本团队成员")
        return value


class _TypeMixin:
    def validate_type(self, value):
        if value not in STORY_TYPE_VALUES:
            raise ApiError(400, "INVALID_STORY_TYPE", "不支持的需求类型")
        return value


class _ProjectBranchMixin:
    def validate_project_id(self, value):
        if value is None:
            return None
        team_id = self.context.get("team_id")
        if not Project.objects.filter(id=value, team_id=team_id).exists():
            raise ApiError(400, "INVALID_PARAM", "项目不属于当前团队")
        return value

    def validate_branch_name(self, value):
        branch = (value or "").strip()
        if branch and not BRANCH_PATTERN.fullmatch(branch):
            raise serializers.ValidationError("分支名只允许字母、数字、点、下划线、短横线与斜杠")
        return branch


class _CategoryMixin:
    def validate_category(self, value):
        if value not in CATEGORY_VALUES:
            raise ApiError(400, "INVALID_CATEGORY", "不支持的单据分类")
        return value


class _IterationMixin:
    def validate_iteration_id(self, value):
        if value is None:
            return None
        team_id = self.context.get("team_id")
        if not Iteration.objects.filter(id=value, team_id=team_id).exists():
            raise ApiError(400, "INVALID_PARAM", "迭代不属于当前团队")
        return value


class StoryCreateSerializer(
    _AssigneeMixin,
    _TypeMixin,
    _ProjectBranchMixin,
    _CategoryMixin,
    _IterationMixin,
    serializers.Serializer,
):
    """字段白名单：单号、状态、版本、团队归属一律不接受客户端传入。"""

    type = serializers.CharField(
        max_length=16, required=False, default="feat"
    )
    category = serializers.ChoiceField(
        choices=CATEGORY_VALUES, required=False, default=Story.CATEGORY_STORY
    )
    iteration_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    title = serializers.CharField(max_length=200, trim_whitespace=True)
    description = serializers.CharField(
        required=False, allow_blank=True, default="", trim_whitespace=False
    )
    description_format = serializers.ChoiceField(
        choices=DESCRIPTION_FORMATS, required=False, default="html"
    )
    # 验收标准：[{text}] 或 ["..."]，落库前统一成 [{text}]
    acceptance_criteria = serializers.JSONField(required=False, default=list)
    assignee_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    priority = serializers.ChoiceField(choices=PRIORITY_VALUES, default="medium")
    project_id = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    branch_name = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default=""
    )

    def validate_title(self, value):
        if not value:
            raise serializers.ValidationError("标题不能为空")
        return value

    def validate(self, attrs):
        fmt = attrs.get("description_format") or "html"
        if "description" in attrs:
            attrs["description"] = sanitize_description(attrs["description"], fmt)
        # 缺陷单固定 fix；需求单不传 type 时保持默认 feat。
        # 历史 API 仍允许显式传 fix 建需求单，避免破坏既有调用方。
        if attrs.get("category") == Story.CATEGORY_BUG:
            attrs["type"] = "fix"
        return attrs

    def validate_acceptance_criteria(self, value):
        return sanitize_acceptance(value)


class StoryUpdateSerializer(
    _AssigneeMixin,
    _TypeMixin,
    _ProjectBranchMixin,
    _CategoryMixin,
    _IterationMixin,
    serializers.Serializer,
):
    version = serializers.IntegerField(min_value=1)
    type = serializers.CharField(max_length=16, required=False)
    category = serializers.ChoiceField(choices=CATEGORY_VALUES, required=False)
    iteration_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    title = serializers.CharField(max_length=200, required=False, trim_whitespace=True)
    description = serializers.CharField(
        required=False, allow_blank=True, trim_whitespace=False
    )
    description_format = serializers.ChoiceField(
        choices=DESCRIPTION_FORMATS, required=False
    )
    acceptance_criteria = serializers.JSONField(required=False)
    assignee_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    priority = serializers.ChoiceField(choices=PRIORITY_VALUES, required=False)
    project_id = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    branch_name = serializers.CharField(
        max_length=128, required=False, allow_blank=True
    )

    def validate(self, attrs):
        current = self.context.get("story")
        current_format = (
            getattr(current, "description_format", "") if current else ""
        )
        fmt = attrs.get("description_format") or current_format or "html"
        # 跨格式单改会留下「HTML 标签当 Markdown」或「Markdown 当 HTML」的脏正文，
        # 要求调用方同时提交转换后的正文，服务端不做隐式转换。
        if (
            "description_format" in attrs
            and current is not None
            and fmt != current_format
            and "description" not in attrs
        ):
            raise ApiError(
                400,
                "DESCRIPTION_REQUIRED",
                "切换说明格式时必须同时提交转换后的正文",
            )
        if "description" in attrs:
            attrs["description"] = sanitize_description(attrs["description"], fmt)
        # 分类一旦切到缺陷，类型必须跟着变成 fix；切回需求时不允许继续带 fix。
        # 只传 category 时也要回看库里的旧 type，否则历史的 fix 会留在需求单上。
        category = attrs.get("category", getattr(current, "category", None))
        current_type = getattr(current, "type", "")
        if category == Story.CATEGORY_BUG:
            attrs["type"] = "fix"
        elif attrs.get("type") == "fix" or (
            "category" in attrs and current_type == "fix"
        ):
            attrs["type"] = "feat"
        return attrs

    def validate_acceptance_criteria(self, value):
        return sanitize_acceptance(value)


class TransitionCreateSerializer(serializers.Serializer):
    action = serializers.CharField(max_length=32)
    version = serializers.IntegerField(min_value=1)
    remark = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )


class StorySerializer(serializers.ModelSerializer):
    commit_title = serializers.SerializerMethodField()
    creator = serializers.SerializerMethodField()
    assignee = serializers.SerializerMethodField()
    available_actions = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    priority_label = serializers.CharField(source="get_priority_display", read_only=True)
    type_label = serializers.SerializerMethodField()
    category_label = serializers.SerializerMethodField()
    iteration = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    class Meta:
        model = Story
        fields = [
            "id",
            "story_no",
            "no_seq",
            "type",
            "type_label",
            "category",
            "category_label",
            "iteration",
            "title",
            "description",
            "description_format",
            "acceptance_criteria",
            "status",
            "status_label",
            "priority",
            "priority_label",
            "project",
            "branch_name",
            "base_branch",
            "creator",
            "assignee",
            "version",
            "commit_title",
            "available_actions",
            "created_at",
            "updated_at",
        ]

    def get_commit_title(self, obj):
        return build_commit_title(obj.type, obj.title, obj.no_seq)

    def get_creator(self, obj):
        return user_brief(obj.creator)

    def get_assignee(self, obj):
        return user_brief(obj.assignee)

    def get_type_label(self, obj):
        return STORY_TYPE_LABELS.get(obj.type, obj.type)

    def get_category_label(self, obj):
        return CATEGORY_LABELS.get(obj.category, obj.category)

    def get_iteration(self, obj):
        if not obj.iteration_id:
            return None
        iteration = obj.iteration
        return {
            "id": iteration.id,
            "name": iteration.name,
            "start_date": iteration.start_date,
            "end_date": iteration.end_date,
            "status": iteration.effective_status,
        }

    def get_project(self, obj):
        if not obj.project_id:
            return None
        return {
            "id": obj.project.id,
            "name": obj.project.name,
            "slug": obj.project.slug,
            "repo_url": obj.project.repo_url,
            "main_branch": obj.project.main_branch,
        }

    def get_available_actions(self, obj):
        role = self.context.get("role")
        user_id = self.context.get("user_id")
        if not role:
            return []
        return available_actions(obj, role, user_id)


class StoryTransitionSerializer(serializers.ModelSerializer):
    operator = serializers.SerializerMethodField()
    from_status_label = serializers.SerializerMethodField()
    to_status_label = serializers.SerializerMethodField()

    class Meta:
        model = StoryTransition
        fields = [
            "id",
            "from_status",
            "from_status_label",
            "to_status",
            "to_status_label",
            "operator",
            "remark",
            "created_at",
        ]

    def get_operator(self, obj):
        return user_brief(obj.operator)

    def get_from_status_label(self, obj):
        return STATUS_LABELS.get(obj.from_status, obj.from_status)

    def get_to_status_label(self, obj):
        return STATUS_LABELS.get(obj.to_status, obj.to_status)


class IterationSerializer(serializers.ModelSerializer):
    """迭代卡片：列表和看板左侧都直接吃这份聚合结果，前端不再自己算进度。"""

    status = serializers.SerializerMethodField()
    status_label = serializers.SerializerMethodField()
    counts = serializers.SerializerMethodField()
    creator = serializers.SerializerMethodField()

    class Meta:
        model = Iteration
        fields = [
            "id",
            "name",
            "start_date",
            "end_date",
            "status",
            "status_label",
            "goal",
            "counts",
            "creator",
            "created_at",
            "updated_at",
        ]

    def get_status(self, obj):
        return obj.effective_status

    def get_status_label(self, obj):
        return Iteration.STATUS_LABELS.get(obj.effective_status, obj.effective_status)

    def get_creator(self, obj):
        return user_brief(obj.creator)

    def get_counts(self, obj):
        # 列表接口会预取 active_stories，避免每个迭代一次 aggregate（N+1）；
        # 详情接口没有预取时回退到单次聚合。
        prefetched = getattr(obj, "active_stories", None)
        if prefetched is not None:
            total = len(prefetched)
            done = 0
            story_total = story_done = bug_total = bug_done = 0
            for story in prefetched:
                is_done = story.status in DONE_STATUSES
                done += int(is_done)
                if story.category == Story.CATEGORY_BUG:
                    bug_total += 1
                    bug_done += int(is_done)
                else:
                    story_total += 1
                    story_done += int(is_done)
        else:
            agg = Story.objects.filter(iteration=obj, is_deleted=False).aggregate(
                total=Count("id"),
                done=Count("id", filter=Q(status__in=DONE_STATUSES)),
                story_total=Count("id", filter=Q(category=Story.CATEGORY_STORY)),
                story_done=Count(
                    "id",
                    filter=Q(category=Story.CATEGORY_STORY, status__in=DONE_STATUSES),
                ),
                bug_total=Count("id", filter=Q(category=Story.CATEGORY_BUG)),
                bug_done=Count(
                    "id",
                    filter=Q(category=Story.CATEGORY_BUG, status__in=DONE_STATUSES),
                ),
            )
            total = agg["total"] or 0
            done = agg["done"] or 0
            story_total = agg["story_total"] or 0
            story_done = agg["story_done"] or 0
            bug_total = agg["bug_total"] or 0
            bug_done = agg["bug_done"] or 0
        return {
            "total": total,
            "done": done,
            "percent": round(done * 100 / total) if total else 0,
            "story": {
                "total": story_total,
                "done": story_done,
            },
            "bug": {
                "total": bug_total,
                "done": bug_done,
            },
        }


class IterationCreateSerializer(serializers.Serializer):
    # 名称留空时用日期区间生成，保证左侧卡片标题稳定可读
    name = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    goal = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs):
        if attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError("迭代结束日期不能早于开始日期")
        name = (attrs.get("name") or "").strip()
        if not name:
            name = f"{attrs['start_date']:%Y%m%d}-{attrs['end_date']:%Y%m%d}"
        attrs["name"] = name
        return attrs


class IterationUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=64, required=False)
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False)
    status = serializers.ChoiceField(
        choices=[value for value, _ in Iteration.STATUS_CHOICES], required=False
    )
    goal = serializers.CharField(
        max_length=200, required=False, allow_blank=True
    )

    def validate(self, attrs):
        current = self.context.get("iteration")
        start = attrs.get("start_date") or (current.start_date if current else None)
        end = attrs.get("end_date") or (current.end_date if current else None)
        if start and end and end < start:
            raise serializers.ValidationError("迭代结束日期不能早于开始日期")
        # 唯一键在数据库上，但提前校验才能稳定返回 409，而不是 500
        name = attrs.get("name")
        if current is not None and name:
            duplicated = (
                Iteration.objects.filter(team_id=current.team_id, name=name)
                .exclude(id=current.id)
                .exists()
            )
            if duplicated:
                raise ApiError(409, "ITERATION_EXISTS", "同名迭代已存在")
        return attrs
