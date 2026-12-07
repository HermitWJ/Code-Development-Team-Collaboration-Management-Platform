"""通知事件类型。

新增事件时在这里登记中文标签与默认优先级，业务侧只引用常量，不硬编码字符串；
前端展示用标签，不直接暴露事件名。
"""

EVENT_STORY_ASSIGNED = "story_assigned"
EVENT_STORY_STATUS_CHANGED = "story_status_changed"

# 后续阶段接入，先把事件名占住，避免各处临时造字符串
EVENT_COMMENT_MENTION = "comment_mention"
EVENT_COMMENT_REPLY = "comment_reply"
EVENT_CHANGE_SET_ASSIGNED = "change_set_assigned"
EVENT_CHANGE_SET_REVIEWED = "change_set_reviewed"
EVENT_AI_REVIEW_DONE = "ai_review_done"
EVENT_STORY_BLOCKED = "story_blocked"
EVENT_CI_FAILED = "ci_failed"
EVENT_DEPLOY_FAILED = "deploy_failed"

EVENT_LABELS = {
    EVENT_STORY_ASSIGNED: "需求指派",
    EVENT_STORY_STATUS_CHANGED: "状态变更",
    EVENT_COMMENT_MENTION: "被 @ 了",
    EVENT_COMMENT_REPLY: "回复",
    EVENT_CHANGE_SET_ASSIGNED: "待我评审",
    EVENT_CHANGE_SET_REVIEWED: "评审完成",
    EVENT_AI_REVIEW_DONE: "AI 评审完成",
    EVENT_STORY_BLOCKED: "需求被卡住",
    EVENT_CI_FAILED: "CI 失败",
    EVENT_DEPLOY_FAILED: "部署失败",
}

# 只有这些事件值得推到外部通道（钉钉），其余只进站内
HIGH_PRIORITY_EVENTS = {
    EVENT_STORY_ASSIGNED,
    EVENT_COMMENT_MENTION,
    EVENT_CHANGE_SET_ASSIGNED,
    EVENT_CI_FAILED,
    EVENT_DEPLOY_FAILED,
}

EVENT_PRIORITIES = {
    EVENT_STORY_ASSIGNED: "high",
    EVENT_COMMENT_MENTION: "high",
    EVENT_CHANGE_SET_ASSIGNED: "high",
    EVENT_CI_FAILED: "high",
    EVENT_DEPLOY_FAILED: "high",
    EVENT_STORY_STATUS_CHANGED: "normal",
    EVENT_COMMENT_REPLY: "normal",
    EVENT_CHANGE_SET_REVIEWED: "normal",
    EVENT_AI_REVIEW_DONE: "normal",
    EVENT_STORY_BLOCKED: "normal",
}
