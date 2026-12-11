// 页面级新手引导：每一步用 CSS 选择器定位要解释的元素。
// target 找不到会自动跳过；配置按路由 name 组织，便于新增页面时只补一组步骤。

const TOURS = {
  dashboard: [
    {
      title: '先认识工作看板',
      body: '这里汇总当前项目下团队和「我」的工作情况。顶部切换团队与项目，下面看指标与明细。',
      placement: 'center',
    },
    {
      target: '[data-tour="team-switcher"]',
      title: '第一步：选团队',
      body: '所有数据按团队隔离。先在这里确认当前团队，团队设置和成员都在这里管理。',
    },
    {
      target: '[data-tour="project-switcher"]',
      title: '第二步：选项目',
      body: '项目对应一个代码仓库和一条 main 基线。需求、分支、流水线都按当前项目隔离。',
    },
    {
      target: '[data-tour="dashboard-kpis"]',
      title: '团队关键指标',
      body: '需求总数、进行中、待验收、已发布和完成率。先看这里判断当前迭代的压力。',
    },
    {
      target: '[data-tour="dashboard-detail"]',
      title: '详细图表可以收起',
      body: '状态分布、趋势、成员负载、优先级与「我的指标」都放在抽拉面板里，点标题展开，避免一屏塞满。',
    },
    {
      target: '[data-tour="nav-iteration"]',
      title: '左侧是完整工作流',
      body: '从上到下依次是：迭代 → 需求 → 缺陷 → 代码工程 → 代码评审 → 交付部署。按这个顺序使用即可。',
      placement: 'right',
    },
  ],

  stories: [
    {
      title: '需求单页怎么用',
      body: '一张需求单从规划到发布只在这里流转；代码提交与评审都挂在需求单下面。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '先看当前范围',
      body: '右上角显示当前项目、需求总数和最近更新时间，避免在错误项目里建单。',
    },
    {
      target: '[data-tour="story-filter-toggle"]',
      title: '筛选默认收起',
      body: '状态、类型、负责人、优先级和关键字都收在「筛选」里，只有需要时再展开，列表更清爽。',
    },
    {
      target: '[data-tour="story-create"]',
      title: '新建需求单',
      body: '填写标题、类型（需求默认 feat）、项目、迭代、负责人和验收标准。验收标准是 AI 评审逐条核对的依据。',
    },
    {
      target: '[data-tour="story-table"]',
      title: '列表与详情',
      body: '点任意一行打开右侧抽屉：基本信息、验收标准、状态进展、代码评审、分支提交和流转记录都在里面。',
    },
    {
      target: '[data-tour="nav-bug"]',
      title: '缺陷与迭代在旁边',
      body: '缺陷单在「缺陷」页，按迭代查看进度在「迭代」页；三个入口共同组成项目管理闭环。',
      placement: 'right',
    },
  ],

  bugs: [
    {
      title: '缺陷页怎么用',
      body: '缺陷和需求共用同一套状态机、评审与验收链路，区别是类型固定为 fix。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '先确认项目',
      body: '缺陷按当前项目隔离；右上角可以看到当前项目的缺陷总数。',
    },
    {
      target: '[data-tour="story-create"]',
      title: '新建缺陷单',
      body: '不需要再选 feat/fix，系统直接使用 fix 前缀；填写标题、项目、迭代与负责人即可。',
    },
    {
      target: '[data-tour="story-table"]',
      title: '缺陷详情',
      body: '点开抽屉后可以补充验收标准、推进状态、创建变更集并发起评审。',
    },
  ],

  iterations: [
    {
      title: '迭代看板怎么用',
      body: '左边是时间盒，右边按负责人展开需求与缺陷；一张卡片对应一个开发任务。',
      placement: 'center',
    },
    {
      target: '[data-tour="iteration-rail"]',
      title: '左侧迭代卡片',
      body: '每张卡片显示日期区间、开启中/已结束、完成百分比和完成/总数；点一下切换当前迭代。',
      placement: 'right',
    },
    {
      target: '[data-tour="iteration-create"]',
      title: '新建迭代',
      body: '管理员按周或按双周建一个时间盒，名称自动取日期区间，再把需求与缺陷归入迭代。',
    },
    {
      target: '[data-tour="iteration-main"]',
      title: '迭代概览',
      body: '这里显示迭代目标、日期区间、总体进度以及需求/缺陷数量。',
    },
    {
      target: '[data-tour="iteration-groups"]',
      title: '按负责人分组',
      body: '每一组都可以折叠。组内先列需求（story），再列缺陷（bug），标题前的圆角标签就是分类。',
    },
    {
      target: '[data-tour="ticket-acceptance"]',
      title: '验收标准放在卡片底部',
      body: '黑色/白色高对比文本显示验收标准，展开卡片就能逐条核对；没有填写时会明确提示。',
    },
  ],

  projects: [
    {
      title: '项目管理',
      body: '一个项目 = 一个仓库 + 一条 main 基线。需求、分支、评审和流水线都按项目隔离。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '顶部范围',
      body: '先确认团队，再在这里创建或切换项目。',
    },
    {
      target: '[data-tour="project-cards"]',
      title: '项目卡片',
      body: '卡片显示仓库地址、需求数与提交数；点开可维护仓库、克隆地址和 main 分支。',
    },
    {
      target: '[data-tour="project-create"]',
      title: '新建项目',
      body: '管理员填写名称、标识、仓库地址和 main 分支即可。标识会出现在分支与流水线里。',
    },
  ],

  'code-branches': [
    {
      title: '需求单分支',
      body: '这里把需求单和开发分支绑定起来，并画出分支相对 main 的提交树。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '先选项目',
      body: '分支按项目仓库读取，当前项目不对会看不到目标分支。',
    },
    {
      target: '[data-tour="branch-card"]',
      title: '分支与提交',
      body: '每张卡片是一条需求分支：迁出点、提交、作者与变更量都来自真实仓库或同步记录。',
    },
  ],

  'code-commits': [
    {
      title: '代码提交',
      body: '查看 main..分支之间的新增 commit，也可以从本地仓库同步或批量导入。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '范围与导入',
      body: '右上角先确认项目与分支范围；管理员可以导入 commit 记录。',
    },
    {
      target: '[data-tour="commit-table"]',
      title: '提交列表',
      body: '点任意提交查看 diff、关联需求单和仓库链接；提交标题里的 --story= 序号会和需求单对应。',
    },
  ],

  'code-reviews': [
    {
      title: '代码评审工作台',
      body: '这里分为「待我评审」和「待我处理」；一个变更集从创建到合并都在这条链路里。',
      placement: 'center',
    },
    {
      target: '[data-tour="review-inbox"]',
      title: '双待办',
      body: '先看待我评审和待我处理的数量，再进入对应变更集，避免漏掉别人的评审请求。',
    },
    {
      target: '[data-tour="review-list"]',
      title: '变更集列表',
      body: '每个变更集对应一条需求分支；点进去可以看行级 diff、提意见、回复和确认解决。',
    },
    {
      target: '[data-tour="nav-review"]',
      title: '评审门禁',
      body: '评审通过是需求「验收通过」和「发布」的前置条件，门禁状态会显示在需求详情里。',
      placement: 'right',
    },
  ],

  pipelines: [
    {
      title: '流水线',
      body: '把拉代码、装依赖、构建、迁移、健康检查串成阶段，按分支白名单执行。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '先选项目',
      body: '流水线按项目隔离，右侧显示当前项目与刷新入口。',
    },
    {
      target: '[data-tour="pipeline-list"]',
      title: '流水线卡片',
      body: '卡片上能看到环境、默认分支、阶段数和最近一次运行；点「运行」选择分支并实时看日志。',
    },
  ],

  deployments: [
    {
      title: '部署记录',
      body: '每次发布都会留下一条记录：阶段时间线、增量日志、结果和回退入口。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '筛选与汇总',
      body: '按项目、环境和状态筛选，顶部汇总成功/失败与耗时。',
    },
    {
      target: '[data-tour="deploy-table"]',
      title: '记录详情',
      body: '点开一条记录可以看阶段进度、实时日志，失败后可以一键回退到上一个生产提交。',
    },
  ],

  environments: [
    {
      title: '服务器配置',
      body: '接入自己的云服务器，平台通过 SSH 执行部署脚本；凭据只进不出。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '环境说明',
      body: '生产、预发、测试三类环境在这里维护，连接失败会明确标记离线原因。',
    },
    {
      target: '[data-tour="server-list"]',
      title: '服务器卡片',
      body: '每张卡片显示地址、系统、连接状态和占用流水线；可以测试连接、生成初始化脚本。',
    },
  ],

  'platform-assistant': [
    {
      title: '平台助手',
      body: '用自然语言让助手读取需求、汇总分支、发起评审或查询部署状态。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '助手入口',
      body: '这里配置模型、查看可用能力；敏感信息由平台托管，不直接暴露给页面。',
    },
    {
      target: '[data-tour="assistant-panel"]',
      title: '对话与工具',
      body: '助手会按需调用需求、评审、部署等 MCP 工具，并在回复里保留可追溯的调用记录。',
    },
  ],

  'mcp-access': [
    {
      title: '能力外接（MCP）',
      body: '把平台的读取与写入能力开放给外部智能体或脚本，令牌按团队签发。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '令牌与权限',
      body: '先确认团队，再签发带 scopes 的个人令牌；令牌只显示一次，过期或泄露可立即吊销。',
    },
    {
      target: '[data-tour="mcp-catalog"]',
      title: '能力目录',
      body: '这里列出可调用的工具（读需求、建分支、创建变更集等）和调用审计。',
    },
  ],

  'team-settings': [
    {
      title: '团队设置',
      body: '管理团队成员、角色和团队前缀；管理员唯一，验收负责人和成员按需分配。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '团队信息',
      body: '团队名称和单号前缀在创建时确定，前缀会出现在所有需求单号里。',
    },
    {
      target: '[data-tour="member-table"]',
      title: '成员与角色',
      body: '管理员可添加/移除成员、调整角色；需求单的负责人只能从团队成员里选择。',
    },
  ],

  'platform-teams': [
    {
      title: '平台管理',
      body: '平台超管在这里查看所有团队、转让管理员、发放管理员密钥。',
      placement: 'center',
    },
    {
      target: '[data-tour="page-head"]',
      title: '平台范围',
      body: '这里的数据不按团队隔离，操作前确认目标团队。',
    },
    {
      target: '[data-tour="platform-team-list"]',
      title: '团队列表',
      body: '每行显示团队、管理员和成员数；可以转让管理员或生成新的管理员密钥。',
    },
  ],
}

const GENERIC_TOUR = [
  {
    title: '先看页面范围',
    body: '顶部显示当前团队、项目与页面标题；所有操作都只影响当前范围。',
    placement: 'center',
  },
  {
    target: '.page__head',
    title: '页面头部',
    body: '这里是页面标题、说明和主要操作入口。',
  },
  {
    target: '.card, .data-table, .state-block',
    title: '主要内容区',
    body: '核心数据与操作都在这个区域；找不到入口时，可以查看技术文档。',
  },
  {
    target: '[data-tour="side-nav"]',
    title: '左侧导航',
    body: '按 迭代 → 需求 → 缺陷 → 代码工程 → 评审 → 交付 的顺序使用。',
    placement: 'right',
  },
]

export function getTourSteps(routeName) {
  return TOURS[routeName] || GENERIC_TOUR
}

export function hasTour(routeName) {
  return Boolean(TOURS[routeName])
}
