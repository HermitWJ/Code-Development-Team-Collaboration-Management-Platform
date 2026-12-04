# 智能体平台化与 MCP 解耦设计

> 目标：把「智能体」从后端代码里拆出来，变成平台上可配置、可发布、可度量、可移植的独立个体。
> 后端只保留两件事：能力（MCP 工具）与运行基础设施；智能体做什么、用什么工具、跑多快，全部由平台下发的规格（Spec）决定。

---

## 1. 现状：智能体其实是「一条模型凭据 + 一段 prompt」

### 1.1 当前调用链

```mermaid
flowchart LR
    A[评审触发] --> B[resolve_agent]
    B --> C[Agent 表<br/>provider/key/model/prompt]
    C --> D[orchestrator.py]
    D --> E[写死的 SYSTEM_PROMPT]
    D --> F[写死的 TOOL_SPECS]
    F --> G[ToolBox 直接读 git_ops]
    D --> H[写死的步数/超时/预算]
    D --> I[schema.py 固定输出]
    I --> J[AIReviewRun]
```

### 1.2 耦合点清单

| 位置 | 写死的内容 | 后果 |
| --- | --- | --- |
| `apps/ai_review/orchestrator.py` | `SYSTEM_PROMPT` 全文、步数上限、分片策略 | 换一个评审思路要改代码发版 |
| `apps/ai_review/tools.py` | 工具清单 `TOOL_SPECS` 与工具实现 | 智能体无法声明自己能用什么工具 |
| `apps/ai_review/schema.py` | 固定输出契约与归一化规则 | 新场景（PR 说明、发布检查）只能复制一份 |
| `apps/ai_review/quick.py` | 风险词表、取证上限、提示词模板 | 与评审场景强绑定 |
| `apps/agents/models.py` | 只有 provider/key/model/prompt | 平台页只是「密钥配置页」，没有平台化能力 |
| `AIReviewRun` | 只记录一轮评审的 token/耗时 | 无法跨场景统计智能体效果 |

### 1.3 直接表现

- 智能体不能独立存在：离开 `ai_review` 的代码，它什么也不会做。
- 不能量化：只有 `use_count`，没有成功率、耗时、工具调用、人工采纳率、成本。
- 不能平台化：没有版本、没有发布快照、没有工具授权、没有输出契约，换模型/换工具只能改代码。
- 不能接外部智能体平台：没有对外能力协议，外部平台无法调用本系统的需求/仓库/规则能力。

---

## 2. 目标：四层分离

```mermaid
flowchart TB
    subgraph P[配置面 · 智能体平台]
        P1[身份与场景]
        P2[指令 Instructions]
        P3[模型绑定]
        P4[工具授权 Tool Policy]
        P5[输出契约 Contract]
        P6[运行限额 Limits]
        P7[发布版本 Snapshot]
    end
    subgraph C[能力面 · MCP Server]
        C1[tools/list]
        C2[tools/call]
        C3[只读护栏 / 预算 / 审计]
        C4[需求 / 提交 / diff / 读文件 / 搜索 / 规则]
    end
    subgraph R[运行时]
        R1[通用循环<br/>步数 / 超时 / token]
        R2[输出校验]
        R3[内嵌执行 Embedded]
        R4[外部平台执行 Remote]
    end
    subgraph M[度量面]
        M1[调用 invocation]
        M2[工具调用 tool_call]
        M3[人工采纳率]
        M4[成本估算]
    end
    P7 --> R1
    R1 <-->|JSON-RPC| C1
    R1 --> M1
    C2 --> M2
    M1 --> M4
    P7 -.导出 manifest.-> R4
    R4 -.会话令牌.-> C2
```

四条边界：

1. **配置面只存数据**：智能体的指令、工具白名单、限额、契约都以 JSON Spec 保存，发布后不可变。
2. **能力面只认协议**：后端能力通过 MCP（JSON-RPC 2.0）暴露，任何运行时（内嵌或外部平台）都能调用。
3. **运行时无业务知识**：循环、步数、预算、JSON 校验是通用逻辑，不包含「代码评审」四个字。
4. **度量面独立记账**：每次调用一条 invocation，每次工具一次 tool_call，人工处理结果回写采纳率。

---

## 3. 数据模型

```mermaid
erDiagram
    TEAM ||--o{ AGENT : owns
    AGENT ||--o{ AGENT_VERSION : publishes
    AGENT ||--o{ AGENT_INVOCATION : runs
    AGENT_VERSION ||--o{ AGENT_INVOCATION : pins
    AGENT_INVOCATION ||--o{ TOOL_CALL_LOG : records
    CHANGE_SET ||--o{ AGENT_INVOCATION : scopes
    AI_REVIEW_RUN ||--o| AGENT_INVOCATION : links

    AGENT {
        bigint id
        string runtime
        json spec
        bigint active_version_id
    }
    AGENT_VERSION {
        bigint id
        int version
        json spec
        string checksum
    }
    AGENT_INVOCATION {
        bigint id
        string status
        string verdict
        int tokens_total
        int duration_ms
        int tool_calls
    }
    TOOL_CALL_LOG {
        bigint id
        string tool
        bool ok
        bool denied
        int latency_ms
    }
```

### 3.1 Spec 结构（v1）

```json
{
  "schema_version": 1,
  "scene": "code_review",
  "instructions": "角色设定与审查要求（基础硬规则由运行时追加）",
  "model": {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-flash",
    "temperature": 0.2
  },
  "tools": {
    "mode": "auto",
    "allow": ["get_story_context", "get_story_commits", "list_changes", "read_file", "search_code", "get_file_history", "get_team_rules"],
    "max_calls": 8
  },
  "output": {"contract": "review_v1", "strict_json": true},
  "limits": {"max_steps": 12, "timeout_seconds": 600, "token_budget": 60000},
  "guardrails": {
    "read_only": true,
    "deny_paths": [".env", ".git/", "node_modules/", ".venv/", "id_rsa", ".pem", ".key"],
    "require_evidence": true
  },
  "pricing": {"input_per_1k": 0, "output_per_1k": 0}
}
```

- `instructions` 是**完整系统提示词**，由平台页面直接编辑并随版本发布；代码里的基础模板只用于新智能体的初始填充，不再参与运行时拼接。
- 硬规则（只评改动行、行号校验、三态结论）仍由运行时和输出契约强制执行，Prompt 改不掉。
- `tools.allow` 为空表示「场景默认全部只读工具」；`mode=none` 表示不授权任何工具。
- `pricing` 只用于成本估算，不参与判定。

### 3.2 版本与发布

- 版本号由用户指定，格式 `主.次`（如 `1.0`、`1.1`、`2.0`）：大版本用于流程/契约/模型的不兼容变化，小版本用于提示词、工具或限额微调。
- 首次发布默认 `1.0`；再次发布可在大/小版本间切换，也可直接输入更大的版本号（如 `1.0 → 1.5`），但必须大于当前版本。
- 草稿存在 `Agent.spec`，可反复修改、可预览调试；页面用 `has_unpublished_changes` 判断「草稿与当前版本是否不同」，保存后仍可继续发布新版本。
- 发布时把当前草稿归一化后写入 `AgentVersion`，`checksum` 相同且未显式指定新版本时复用，不产生空版本。
- 每次运行把 `agent_version` 钉在 `AIReviewRun` 上，事后可以按版本对比效果。
- 归档不影响历史版本，历史 invocation 永远能追溯到当时的 Spec。

---

## 4. MCP 能力面

### 4.1 协议

HTTP `POST /api/v1/mcp/`，JSON-RPC 2.0，鉴权用会话令牌（`Authorization: Bearer <token>`）。

| 方法 | 作用 |
| --- | --- |
| `initialize` | 返回协议版本、服务名、能力声明 |
| `ping` | 连通性检查 |
| `tools/list` | 返回会话授权范围内的工具定义（JSON Schema） |
| `tools/call` | 执行一个工具，返回文本内容与 `isError` |

示例：

```json
{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}
```

```json
{"jsonrpc":"2.0","id":1,"result":{"tools":[
  {"name":"get_story_context","description":"读取需求单与验收标准",
   "inputSchema":{"type":"object","properties":{}},
   "annotations":{"readOnlyHint":true}}
]}}
```

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call",
 "params":{"name":"read_file","arguments":{"path":"backend/apps/code/models.py","start":1,"end":40}}}
```

### 4.2 工具目录

| 工具 | 作用 | 护栏 |
| --- | --- | --- |
| `get_story_context` | 需求标题、描述、验收标准、状态流转 | 只读 |
| `get_story_commits` | 关联 commit 清单 | 只读 |
| `list_changes` | 本次变更文件与增删行 | 只读 |
| `read_file` | 读 head 版本文件片段 | ≤200 行/次，整轮 ≤6 次，拒绝敏感路径 |
| `search_code` | 按正则搜索 head 代码 | ≤5 次/轮，≤20 条/次 |
| `get_file_history` | 文件最近提交 | 只读 |
| `get_team_rules` | 团队评审规则库 | 只读 |

### 4.3 会话令牌

令牌用 Django `signing` 签名，内容包含：

```json
{
  "sid": "随机会话 id",
  "team_id": 1,
  "agent_id": 3,
  "scene": "code_review",
  "change_set_id": 12,
  "invocation_id": 45,
  "allow": ["read_file", "search_code"],
  "max_calls": 8,
  "iat": 1733300000
}
```

- 默认 15 分钟过期；只授权当前变更集，不能跨团队、跨仓库。
- 工具调用次数在会话内累计，超限直接拒绝并记 `denied=true`。
- 路径黑名单在工具实现里二次校验，令牌被篡改也不能读 `.env`。

---

## 5. 运行时

### 5.1 内嵌运行（默认）

```mermaid
sequenceDiagram
    participant S as ai_review.service
    participant R as agents.runtime
    participant M as MCP ToolSession
    participant P as 模型接口
    S->>S: 创建 AgentInvocation
    S->>R: run(manifest, 上下文包)
    loop 直到收敛或触顶
        R->>P: chat(messages, tools)
        alt 模型要调工具
            P-->>R: tool_calls
            R->>M: call(name, args)
            M->>M: 白名单/预算/路径校验
            M-->>R: 文本结果
            R->>P: 回灌 tool 结果
        else 模型给结论
            P-->>R: JSON
            R->>R: 契约校验/归一化
        end
    end
    R-->>S: payload + trace + tokens + tool_calls
    S->>S: 落库 + 更新 invocation
```

- 循环逻辑在 `apps/agents/runtime.py`，不感知具体场景。
- 工具会话在 `apps/agents/mcp.py`，通过 `ToolSession` 同时服务内嵌与 HTTP 两种入口。
- 评审场景只负责「准备上下文包」与「把结果落成评审意见」。

### 5.2 外部平台运行（Remote）

```mermaid
sequenceDiagram
    participant S as 本系统
    participant E as 外部智能体平台
    participant M as 本系统 MCP
    S->>S: 生成 manifest + MCP 会话令牌
    S->>E: POST 调用（manifest + 输入 + mcp 地址/令牌）
    E->>M: tools/list, tools/call
    M-->>E: 只读上下文
    E->>E: 平台侧循环/编排
    E-->>S: 结构化结果
    S->>S: 契约校验 + 落库 + 度量
```

- 外部平台只需要实现 MCP 客户端与「按契约返回 JSON」，不需要接入本系统代码。
- 未配置 `platform_endpoint` 时明确报错，不静默退回，避免「以为走了平台其实走了内嵌」。

### 5.3 限额与失败语义

| 限额 | 默认 | 触顶行为 |
| --- | --- | --- |
| 步数 | 12 | 最后一步强制收口，只要结论 |
| 单轮 token | 60000 | 中止并保留已完成分片 |
| wall-clock | 600s | 中止，run 标记失败 |
| 工具调用 | 8/轮 | 返回错误文本给模型，不再执行 |

输出契约校验失败：纠正一次，仍失败整轮作废，不落半份意见。

---

## 6. 度量：能回答哪些问题

### 6.1 口径

| 指标 | 定义 | 数据来源 |
| --- | --- | --- |
| 调用次数 | 时间窗内 invocation 数 | `AgentInvocation` |
| 成功率 | done / 总调用 | `status` |
| 平均/P95 耗时 | invocation 完成耗时 | `duration_ms` |
| Token | 输入/输出/合计 | provider usage |
| 工具调用 | 次数、失败率、平均耗时、Top 工具 | `ToolCallLog` |
| 结论分布 | 发现问题 / 无问题 / 无法判断 | `verdict` |
| 人工采纳率 | AI 意见被标记已解决 / AI 意见总数 | `ReviewComment` |
| 预估成本 | token × 单价 | `spec.pricing` |

### 6.2 页面

- 智能体详情：调用数、成功率、平均耗时、Token、成本、人工采纳率、每日趋势、工具 Top N、最近调用。
- 评审页仍保留单轮详情，但归属改为 `agent + version`，可对比版本效果。

### 6.3 为什么不是「只配一个 API Key」

| 能力 | 旧 | 新 |
| --- | --- | --- |
| 指令 | 一段 prompt 拼进写死模板 | Spec 字段，可版本化、可回滚 |
| 工具 | 代码写死 | 平台勾选授权，MCP 发现 |
| 模型 | provider/key/model | 模型绑定进入 Spec，可导出 |
| 限额 | 环境变量 | 每个智能体独立配置 |
| 发布 | 一个状态位 | 不可变版本 + checksum |
| 度量 | use_count | 调用/成功/耗时/token/工具/采纳率/成本 |
| 外部平台 | 不支持 | manifest + MCP 端点 + 会话令牌 |

---

## 7. 接口设计

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/teams/{t}/agents/` | 列表 + 工具目录 + 运行时/契约元数据 |
| POST | `/api/v1/teams/{t}/agents/` | 新建（可带 spec） |
| GET/PATCH | `/api/v1/teams/{t}/agents/{id}/` | 详情/更新草稿 |
| POST | `/api/v1/teams/{t}/agents/{id}/publish/publish/` | 发布快照 |
| GET | `/api/v1/teams/{t}/agents/{id}/versions/` | 版本列表 |
| GET | `/api/v1/teams/{t}/agents/{id}/manifest/` | 导出可移植 manifest |
| GET | `/api/v1/teams/{t}/agents/{id}/metrics/?days=30` | 效果度量 |
| GET | `/api/v1/teams/{t}/agents/{id}/invocations/` | 最近调用 |
| POST | `/api/v1/mcp/` | MCP JSON-RPC（会话令牌鉴权） |

---

## 8. 兼容与迁移

1. 新增字段全部有默认值，旧 Agent 不需要数据迁移。
2. 没有 `spec` 的旧智能体按 `provider/model/prompt` 实时派生 Spec，行为与现在一致。
3. 发布时把派生结果固化成 v1，之后以版本为准。
4. 旧环境变量 `AI_API_KEY` 仍作为 Key 兜底；`AI_REVIEW_*` 作为没有 Spec 时的默认限额。
5. 旧接口字段保留：`prompt` 仍是「补充指令」，`provider/model` 仍是凭据绑定，前端无需一次性改完。

---

## 9. 风险与取舍

| 风险 | 处理 |
| --- | --- |
| 平台配置错误导致评审跑飞 | 发布前校验 Spec；预览调试真实调用一次；运行时限兜底 |
| Prompt 绕过硬规则 | 行号校验、三态结论、输出契约在运行时强制执行 |
| MCP 令牌泄露 | 短 TTL、绑定团队/变更集、只读工具、路径黑名单 |
| 外部平台不可用 | 默认内嵌；Remote 失败明确报错，不静默降级 |
| 度量写库影响评审 | 工具调用先在内存聚合，结束后批量落库 |
| SQLite 并发写 | invocation 只在开始/结束各写一次，工具日志批量插入 |

---

## 10. 落地位置

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 规格 | `backend/apps/agents/spec.py` | 默认模板、归一化、版本选择、工具授权 |
| 目录 | `backend/apps/agents/catalog.py` | MCP 工具元数据（唯一来源） |
| 能力 | `backend/apps/agents/mcp.py` | ToolSession、会话令牌、JSON-RPC、路径护栏 |
| 运行时 | `backend/apps/agents/runtime.py` | 通用循环、外部平台适配、MCP 地址 |
| 版本/账本 | `backend/apps/agents/models.py` | AgentVersion / AgentInvocation / ToolCallLog |
| 度量 | `backend/apps/agents/metrics.py` | 成功率、P95、工具 TopN、人工采纳率 |
| 接口 | `backend/apps/agents/views.py` | 版本、manifest、度量、MCP 入口 |
| 评审接入 | `backend/apps/ai_review/orchestrator.py` | 只保留上下文组装与结果落库，循环/工具/限额外置 |
| 前端 | `frontend/src/views/AgentEdit.vue` | 角色与模型 / 工具与运行 / 效果度量三页签 |

### 10.1 运行一次评审的时序

```mermaid
sequenceDiagram
    participant U as 评审人
    participant S as ai_review.service
    participant A as agents.service
    participant O as orchestrator
    participant R as agents.runtime
    participant M as MCP ToolSession
    participant DB as 账本
    U->>S: 触发评审
    S->>S: 校验阶段与 head
    S->>A: 解析智能体与发布版本
    S->>DB: 建 AIReviewRun + AgentInvocation
    S->>O: review(spec, invocation_id)
    O->>O: 拉上下文/diff/规则
    O->>R: run_loop(manifest, 消息)
    loop 未收敛
        R->>M: tools/call
        M-->>R: 只读结果
    end
    R-->>O: 结构化结论
    O-->>S: 结论 + tokens + 工具流水
    S->>DB: 落评审意见 + 更新 invocation + 工具日志
    S-->>U: 进度与结论
```

