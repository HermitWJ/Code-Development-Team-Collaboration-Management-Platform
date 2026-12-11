<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { getToken } from '../api/http'
import CollapsePanel from '../components/CollapsePanel.vue'
import { useTourStore } from '../stores/tour'

const router = useRouter()
const tour = useTourStore()

const sections = [
  { id: 'overview', label: '平台概览' },
  { id: 'flow', label: '标准开发流程' },
  { id: 'roles', label: '状态与角色' },
  { id: 'iteration', label: '迭代' },
  { id: 'story', label: '需求单' },
  { id: 'bug', label: '缺陷' },
  { id: 'code', label: '代码工程' },
  { id: 'review', label: '代码评审' },
  { id: 'release', label: '验收与发布' },
  { id: 'delivery', label: '交付部署' },
  { id: 'assistant', label: '通知与智能能力' },
  { id: 'faq', label: '常见问题' },
]

const flowSteps = [
  {
    title: '建团队与项目',
    page: '团队设置 / 项目管理',
    body: '创建团队并确定单号前缀；为团队建立项目，绑定代码仓库和 main 基线。所有后续数据按团队和项目隔离。',
  },
  {
    title: '建迭代',
    page: '迭代',
    body: '按一周或双周建一个时间盒，确定起止日期和迭代目标。迭代是团队的工作容器，不强制绑定项目。',
  },
  {
    title: '建需求单',
    page: '需求单',
    body: '写清标题、类型（默认 feat）、优先级、负责人、说明和验收标准；选择所属项目与迭代。验收标准要能逐条核对。',
  },
  {
    title: '绑定分支并提交代码',
    page: '需求单详情 / 代码提交',
    body: '在需求单里绑定开发分支，按平台生成的 commit 标题提交代码：feat: 标题 --story=序号。平台可同步或导入 commit。',
  },
  {
    title: '创建变更集',
    page: '代码评审',
    body: '以「分支相对 main 的净差异」为评审对象创建变更集。变更集自动关联需求单，并计算文件、行数与提交列表。',
  },
  {
    title: '代码评审',
    page: '代码评审',
    body: '评审方逐行看 diff、提 P0-P2 意见；被评审方回复并标记解决。评审通过且没有未解决意见后，门禁才算通过。',
  },
  {
    title: '验收与发布',
    page: '需求单详情',
    body: '状态推进到待验收后，验收人对照验收标准逐条确认；验收通过后发布，平台会同步分支并刷新部署预检。',
  },
  {
    title: '部署与留痕',
    page: '流水线 / 部署记录',
    body: '按流水线阶段执行发布，实时看日志；失败可回退。每次运行都会留下分支、提交、操作人与阶段结果。',
  },
]

const capabilityDomains = [
  {
    title: '项目管理',
    desc: '项目管理、迭代、需求单、缺陷单',
    detail: '决定「要做什么」：按项目和迭代组织工作，需求与缺陷共用状态机。',
  },
  {
    title: '代码工程',
    desc: '需求单分支、代码提交',
    detail: '决定「代码在哪」：需求绑定分支，提交与分支树从仓库同步。',
  },
  {
    title: '协作与评审',
    desc: '变更集、评审轮次、行级意见',
    detail: '决定「代码是否可合」：行级评论、P0-P2、评审门禁。',
  },
  {
    title: '交付部署',
    desc: '服务器、流水线、部署记录',
    detail: '决定「怎么上线」：阶段化发布、串行锁、增量日志、回退。',
  },
  {
    title: '智能能力',
    desc: '平台助手、能力外接（MCP）',
    detail: '决定「怎么提效」：只读问答与外部智能体接入。',
  },
]

const statePath = [
  ['planning', '规划中'],
  ['developing', '开发中'],
  ['pending_test', '待测试'],
  ['pending_accept', '待验收'],
  ['accepted', '验收通过'],
  ['released', '已发布'],
]

const roles = [
  {
    role: '管理员（owner）',
    who: '团队唯一',
    can: '团队与成员、项目与仓库、服务器与流水线、需求与缺陷的全部操作，验收与发布兜底',
  },
  {
    role: '验收负责人（acceptor）',
    who: '可多人',
    can: '读全部内容；下评审结论；通过或打回验收；发布',
  },
  {
    role: '成员（member）',
    who: '可多人',
    can: '建单、编辑自己创建或负责的单、推进自己负责的单；提交代码与参与评审讨论',
  },
]

const createFields = [
  ['类型', 'feat / docs / refactor / perf / test / chore', '需求单不再提供 fix；缺陷单固定 fix'],
  ['标题', '一句话说清要做什么', '会进入 commit 标题模板'],
  ['说明', '富文本或 Markdown', '支持图片、视频与链接'],
  ['验收标准', '逐条可核对', 'AI 评审按条判断 satisfied / violated / unknown'],
  ['所属项目', '绑定仓库与 main 基线', '决定分支与部署范围'],
  ['迭代', '归入时间盒', '决定是否出现在迭代看板'],
  ['负责人', '必须是团队成员', '负责人可以推进自己负责的单'],
  ['优先级', '低 / 中 / 高 / 紧急', '用于看板排序与负载判断'],
]

const detailSections = [
  ['基本信息', '类型、优先级、负责人、创建人、项目、迭代、验收标准、说明'],
  ['状态进展', '六段横向流程图、流转操作、门禁提示'],
  ['代码评审', '评审门禁汇总、变更集列表、进入评审'],
  ['分支与提交', '开发分支、基线、新增提交、增删行、仓库链接'],
  ['流转记录', '每次状态变更的操作人、时间与备注'],
]

const transitionRows = [
  ['规划中 → 开发中', '开始开发', '管理员 / 负责人'],
  ['开发中 → 待测试', '提交测试', '管理员 / 负责人'],
  ['待测试 → 开发中', '测试打回', '管理员 / 负责人'],
  ['待测试 → 待验收', '测试通过·提交验收', '管理员 / 负责人'],
  ['待验收 → 验收通过', '验收通过', '管理员 / 验收负责人'],
  ['待验收 → 开发中', '验收不通过·打回开发', '管理员 / 验收负责人'],
  ['验收通过 → 已发布', '发布', '管理员 / 验收负责人'],
  ['规划中 / 开发中 → 已挂起', '暂缓', '管理员 / 负责人'],
  ['已挂起 → 规划中 / 开发中', '恢复', '管理员 / 负责人'],
]

const gateItems = [
  ['评审角色已通过', '当前 head 必须有评审角色的通过结论；「要求修改」会阻塞'],
  ['没有未解决意见', '行级意见全部标记已解决才放行'],
  ['已关联需求单', '软提示，未关联时验收无法对照需求'],
  ['AI 评审已执行', '软提示，建议先跑一次当前 head 的 AI 评审'],
  ['CI 状态为绿', '本期未接入，标记为跳过'],
]

const faqs = [
  {
    q: '为什么我新建需求单时看不到 fix 类型？',
    a: '需求单默认使用 feat 等需求类型，fix 已经收敛到「缺陷」模块。需要记录缺陷时，直接到左侧「缺陷」页新建，系统会自动使用 fix 前缀。',
  },
  {
    q: '为什么我看不到某个需求单或项目？',
    a: '全站按当前团队与当前项目隔离。先检查顶部团队和项目下拉是否选对；没有选择项目时，需求页会显示空状态。',
  },
  {
    q: '验收通过按钮为什么不可点？',
    a: '验收前必须满足评审门禁：当前 head 有通过结论，并且没有未解决的评审意见。需求详情里的「代码评审」区块会列出缺哪一项。',
  },
  {
    q: '提交代码后平台会自动出现提交记录吗？',
    a: '需要满足其一：项目配置了本地仓库并可读取；配置了 webhook；或在「代码提交」里手动同步 / 导入。平台不会主动读取远端仓库。',
  },
  {
    q: '流水线失败后怎么回退？',
    a: '打开「部署记录」，找到失败记录，使用回退入口回到上一个生产提交；回退本身也会生成一条新的部署记录。',
  },
  {
    q: '新手引导关掉了还能再打开吗？',
    a: '可以。左侧栏底部有「新手引导」，点击后按当前页面重新播放蒙版引导；也可以直接打开「技术文档」查看完整说明。',
  },
]

const activeSection = ref('overview')
let observer = null

function scrollTo(id) {
  const el = document.getElementById(id)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function goWorkspace() {
  if (!getToken()) {
    router.push({ name: 'login' })
    return
  }
  const teamId = localStorage.getItem('collab_team_id')
  router.push(teamId ? `/teams/${teamId}/dashboard` : '/')
}

function startTour() {
  if (!getToken()) {
    router.push({ name: 'login', query: { next: '/guide' } })
    return
  }
  const teamId = localStorage.getItem('collab_team_id')
  router.push(teamId ? `/teams/${teamId}/dashboard` : '/')
  window.setTimeout(() => tour.start('dashboard'), 900)
}

onMounted(() => {
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) activeSection.value = entry.target.id
      }
    },
    { rootMargin: '-18% 0px -68% 0px', threshold: 0 }
  )
  sections.forEach((item) => {
    const el = document.getElementById(item.id)
    if (el) observer.observe(el)
  })
})

onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div class="guide">
    <header class="guide__top">
      <div class="guide__brand">
        <span class="guide__brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none">
            <path
              d="M12 1.6c.5 3.4 1.9 5.9 4.4 7.6 1.7 1.2 3.6 1.9 5.6 2.3-3.4.5-5.9 1.9-7.6 4.4-1.2 1.7-1.9 3.6-2.3 5.6-.5-3.4-1.9-5.9-4.4-7.6-1.7-1.2-3.6-1.9-5.6-2.3 3.4-.5 5.9-1.9 7.6-4.4C10.9 5.5 11.6 3.6 12 1.6Z"
            />
          </svg>
        </span>
        <span>协作平台 · 技术文档</span>
      </div>
      <div class="guide__top-actions">
        <button class="btn btn--quiet btn--sm" type="button" @click="startTour">
          开始页面引导
        </button>
        <button class="btn btn--primary btn--sm" type="button" @click="goWorkspace">
          进入工作台 →
        </button>
      </div>
    </header>

    <section class="guide__hero">
      <div class="guide__hero-copy">
        <div class="guide__eyebrow u-label">ONBOARDING / 从入门到上线</div>
        <h1 class="guide__title">从一条需求，到一次发布</h1>
        <p class="guide__lead">
          这个平台把「迭代 → 需求/缺陷 → 分支与提交 → 代码评审 → 验收 → 部署」串在同一条链路上。
          下面先讲整体流程，再逐步说明每个页面、每个按钮和每个字段该怎么用。
        </p>
        <div class="guide__hero-actions">
          <button class="btn btn--primary" type="button" @click="scrollTo('flow')">
            先看完整流程
          </button>
          <button class="btn" type="button" @click="scrollTo('story')">
            直接看需求单说明
          </button>
        </div>
        <div class="guide__hero-stats">
          <div><span class="u-label">能力域</span><strong>5</strong></div>
          <div><span class="u-label">主线状态</span><strong>6</strong></div>
          <div><span class="u-label">标准步骤</span><strong>8</strong></div>
        </div>
      </div>

      <div class="guide__hero-card" aria-label="流程示意">
        <div class="hero-flow">
          <div v-for="(step, index) in flowSteps" :key="step.title" class="hero-flow__row">
            <span class="hero-flow__num u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="hero-flow__title">{{ step.title }}</span>
            <span class="hero-flow__page u-label">{{ step.page }}</span>
          </div>
        </div>
        <div class="hero-flow__foot">
          <span class="hero-flow__dot"></span>
          每一步都有对应的页面与状态，不跳步也能走通。
        </div>
      </div>
    </section>

    <div class="guide__layout">
      <aside class="guide__toc">
        <div class="guide__toc-title u-label">目录</div>
        <button
          v-for="item in sections"
          :key="item.id"
          class="guide__toc-link"
          :class="{ 'is-active': activeSection === item.id }"
          type="button"
          @click="scrollTo(item.id)"
        >
          {{ item.label }}
        </button>
        <div class="guide__toc-help">
          <div class="u-label">看不懂？</div>
          <p>回到工作台后，点左侧栏「新手引导」，当前页面会出现蒙版和箭头提示。</p>
        </div>
      </aside>

      <main class="guide__content">
        <!-- 01 概览 -->
        <section id="overview" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">01</span>
            <div>
              <h2>平台概览：它到底解决什么问题</h2>
              <p class="chapter__lead">
                多人协作里最常见的三个断点是：需求散在聊天里、代码和需求对不上、验收靠口头。
                平台把这三件事放进同一个数据模型：需求单是主线，分支与提交是证据，评审与验收是关卡。
              </p>
            </div>
          </div>

          <div class="domain-grid">
            <article v-for="item in capabilityDomains" :key="item.title" class="domain-card">
              <div class="domain-card__title">{{ item.title }}</div>
              <div class="domain-card__desc">{{ item.desc }}</div>
              <p>{{ item.detail }}</p>
            </article>
          </div>

          <div class="callout">
            <div class="callout__title">一句话理解数据关系</div>
            <p>
              一个团队下有多个项目；项目绑定仓库与 main 基线；迭代是时间盒；
              需求单/缺陷单挂在团队下，可选挂项目与迭代；需求单绑定开发分支；分支产生提交；提交组成变更集；变更集通过评审后，需求单才能验收与发布。
            </p>
          </div>

          <h3 class="sub-title">页面地图</h3>
          <div class="page-map">
            <div class="page-map__group">
              <div class="u-label">项目管理</div>
              <span>项目管理</span><span>迭代</span><span>需求单</span><span>缺陷</span>
            </div>
            <div class="page-map__group">
              <div class="u-label">代码工程</div>
              <span>需求单分支</span><span>代码提交</span><span>代码评审</span>
            </div>
            <div class="page-map__group">
              <div class="u-label">交付部署</div>
              <span>流水线</span><span>部署记录</span><span>服务器配置</span>
            </div>
            <div class="page-map__group">
              <div class="u-label">智能能力</div>
              <span>平台助手</span><span>能力外接</span>
            </div>
          </div>
        </section>

        <!-- 02 流程 -->
        <section id="flow" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">02</span>
            <div>
              <h2>一次规范的开发，按这 8 步走</h2>
              <p class="chapter__lead">
                这是平台推荐的最小闭环。单人小团队可以合并步骤，但不要跳过「验收标准」和「评审门禁」。
              </p>
            </div>
          </div>

          <div class="flow-list">
            <article v-for="(step, index) in flowSteps" :key="step.title" class="flow-item">
              <div class="flow-item__rail">
                <span class="flow-item__num u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
                <span v-if="index < flowSteps.length - 1" class="flow-item__line"></span>
              </div>
              <div class="flow-item__body">
                <div class="flow-item__title">{{ step.title }}</div>
                <div class="flow-item__page u-label">{{ step.page }}</div>
                <p>{{ step.body }}</p>
              </div>
            </article>
          </div>

          <div class="callout callout--accent">
            <div class="callout__title">推荐的使用顺序</div>
            <p>
              左侧导航已经按这个顺序排列：<strong>迭代 → 需求 → 缺陷 → 需求单分支 → 代码提交 → 代码评审 → 流水线 → 部署记录 → 服务器配置</strong>。
              新同学从「迭代」点进去，先看当前迭代要做什么，再进入需求单处理自己的任务。
            </p>
          </div>
        </section>

        <!-- 03 状态与角色 -->
        <section id="roles" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">03</span>
            <div>
              <h2>状态机与角色：谁能做什么</h2>
              <p class="chapter__lead">
                状态不是装饰，它决定了下一步能点哪个按钮。状态流转由服务端状态机控制，前端只显示当前可执行的动作。
              </p>
            </div>
          </div>

          <div class="state-path">
            <template v-for="(item, index) in statePath" :key="item[0]">
              <span class="state-chip" :data-state="item[0]">{{ item[1] }}</span>
              <span v-if="index < statePath.length - 1" class="state-arrow">→</span>
            </template>
          </div>
          <div class="state-side">
            <span>旁路：已挂起 ∥</span>
            <span>已取消 ×</span>
            <span class="u-muted">旁路不进入主线进度，但会保留在流转记录里。</span>
          </div>

          <h3 class="sub-title">角色与权限</h3>
          <div class="table-wrap">
            <table class="doc-table">
              <thead>
                <tr><th>角色</th><th>人数</th><th>能做什么</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in roles" :key="row.role">
                  <td><strong>{{ row.role }}</strong></td>
                  <td class="u-mono">{{ row.who }}</td>
                  <td>{{ row.can }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <h3 class="sub-title">状态流转速查</h3>
          <div class="table-wrap">
            <table class="doc-table">
              <thead>
                <tr><th>流转</th><th>动作</th><th>可执行角色</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in transitionRows" :key="row[0]">
                  <td class="u-mono">{{ row[0] }}</td>
                  <td>{{ row[1] }}</td>
                  <td>{{ row[2] }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- 04 迭代 -->
        <section id="iteration" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">04</span>
            <div>
              <h2>迭代：把工作装进时间盒</h2>
              <p class="chapter__lead">
                迭代页回答两个问题：这个周期要做什么、每个人手上有什么。左侧是迭代列表，右侧按负责人分组。
              </p>
            </div>
          </div>

          <div class="feature-grid">
            <article class="feature-card">
              <div class="feature-card__title">左侧迭代卡片</div>
              <p>每张卡片显示日期区间、开启中/已结束、完成百分比和「完成/总数」；点击切换当前迭代。</p>
              <div class="mock-iter">
                <div class="mock-iter__top"><span class="u-mono">20261207-20261211</span><span>开启中</span></div>
                <div class="mock-iter__bar"><span></span></div>
                <div class="mock-iter__meta"><strong>21%</strong><span class="u-mono">7/34</span></div>
              </div>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">中间负责人分组</div>
              <p>组头显示「用户名（显示名）」、需求/缺陷完成数与完成率；点击组头折叠或展开。</p>
              <div class="mock-group">
                <div class="mock-group__head"><span class="mock-avatar">何</span><span>hermit（何同学）</span><span class="u-mono">3/7 · 43%</span></div>
                <div class="mock-group__row"><span class="kind-box" data-kind="story">story</span><span>支持导出月报</span></div>
                <div class="mock-group__row"><span class="kind-box" data-kind="bug">bug</span><span>导出时区偏移八小时</span></div>
              </div>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">进度怎么算</div>
              <p>完成口径是「验收通过 + 已发布」。百分比 = 完成数 ÷ 迭代内全部需求与缺陷数，四舍五入到整数。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">怎么把单据放进来</div>
              <p>新建需求/缺陷时选择迭代；也可以在需求详情里编辑迭代。只有归入迭代的单据才会出现在看板里。</p>
            </article>
          </div>
        </section>

        <!-- 05 需求单 -->
        <section id="story" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">05</span>
            <div>
              <h2>需求单：整条链路的主线</h2>
              <p class="chapter__lead">
                需求单不是一张表单，它是「要做什么」的权威记录。分支、提交、评审、验收、发布都围绕它发生。
              </p>
            </div>
          </div>

          <h3 class="sub-title">列表与筛选</h3>
          <p class="chapter__text">
            页面默认只显示当前项目的单据。筛选条件收在「筛选」按钮里：状态、类型、负责人、优先级、关键字。
            列表每行显示序号、单号、标题、类型、状态与负责人；点任意一行打开右侧详情抽屉。
          </p>

          <h3 class="sub-title">新建时要填什么</h3>
          <div class="table-wrap">
            <table class="doc-table">
              <thead>
                <tr><th>字段</th><th>取值 / 说明</th><th>注意</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in createFields" :key="row[0]">
                  <td><strong>{{ row[0] }}</strong></td>
                  <td>{{ row[1] }}</td>
                  <td>{{ row[2] }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <h3 class="sub-title">commit 标题模板</h3>
          <div class="code-block">
            <code>{type}: {title} --story={no_seq}</code>
            <span>示例：feat: 支持导出月报 --story=1024</span>
          </div>
          <p class="chapter__text">
            标题由服务端统一生成，前端只提供复制按钮。提交时把这一整行作为 commit message 的第一行，
            平台之后才能通过 <code>--story=</code> 把提交关联回需求单。
          </p>

          <h3 class="sub-title">详情抽屉里有什么</h3>
          <div class="detail-list">
            <div v-for="row in detailSections" :key="row[0]" class="detail-list__row">
              <span class="detail-list__key">{{ row[0] }}</span>
              <span class="detail-list__val">{{ row[1] }}</span>
            </div>
          </div>

          <div class="callout">
            <div class="callout__title">验收标准是 AI 评审的判据</div>
            <p>
              验收标准会被拆成条目，AI 评审逐条给出 satisfied / violated / unknown。没填验收标准时，
              AI 不会猜，需求符合度会明确标记「无法判断」。所以建单时至少写 1-3 条可核对的短句。
            </p>
          </div>
        </section>

        <!-- 06 缺陷 -->
        <section id="bug" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">06</span>
            <div>
              <h2>缺陷：和需求同构，但固定 fix</h2>
              <p class="chapter__lead">
                缺陷单复用需求单的列表、详情、状态机与评审链路，唯一区别是分类为 bug、类型固定为 fix。
              </p>
            </div>
          </div>
          <div class="compare-grid">
            <div class="compare-card">
              <div class="compare-card__title">什么时候建需求</div>
              <ul>
                <li>新增功能、重构、文档、性能、测试、杂务</li>
                <li>类型从 feat / docs / refactor / perf / test / chore 中选择</li>
                <li>提交前缀使用所选类型</li>
              </ul>
            </div>
            <div class="compare-card compare-card--bug">
              <div class="compare-card__title">什么时候建缺陷</div>
              <ul>
                <li>已有功能出错、行为不符合预期</li>
                <li>类型固定 fix，不需要再选</li>
                <li>提交前缀固定 fix</li>
              </ul>
            </div>
          </div>
          <p class="chapter__text">
            两个页面都按当前项目隔离；缺陷页没有类型筛选，因为只有 fix。其余操作与需求单完全一致。
          </p>
        </section>

        <!-- 07 代码工程 -->
        <section id="code" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">07</span>
            <div>
              <h2>代码工程：把提交和需求对上</h2>
              <p class="chapter__lead">
                平台不托管代码，只读接入仓库。核心是三件事：项目绑定仓库、需求绑定分支、提交能被同步或导入。
              </p>
            </div>
          </div>

          <div class="feature-grid">
            <article class="feature-card">
              <div class="feature-card__title">项目管理</div>
              <p>一个项目对应一个仓库和一条 main 基线。维护仓库地址、克隆地址、本地仓库路径、webhook 与同步开关。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">需求单分支</div>
              <p>在需求详情里填写开发分支，绑定后自动快照项目 main 作为基线；分支页按需求单展示相对基线的提交树。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">代码提交</div>
              <p>支持从本地仓库同步、webhook 推送或手动导入。列表显示提交树与明细表，可按分支、关键字筛选。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">同步失败怎么办</div>
              <p>先确认项目配置的本地仓库路径可读、远端分支存在；同步只读，不会修改仓库。</p>
            </article>
          </div>
        </section>

        <!-- 08 评审 -->
        <section id="review" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">08</span>
            <div>
              <h2>代码评审：评审对象是变更集</h2>
              <p class="chapter__lead">
                评审单位不是单个 commit，而是「分支相对 main 的净差异」。这样中间态的半成品不会被逐条挑错。
              </p>
            </div>
          </div>

          <div class="flow-inline">
            <span>创建变更集</span><span>→</span><span>行级评审</span><span>→</span><span>回复并解决</span><span>→</span><span>评审通过</span><span>→</span><span>门禁放行</span>
          </div>

          <h3 class="sub-title">评审工作台</h3>
          <p class="chapter__text">
            顶部是双待办：「待我评审」是别人等你下结论，「待我处理」是你需要回复或修改。下面是评审队列，
            可按状态、关键字筛选，点进去看三页签详情：变更概览、文件 diff、评审轮次与意见。
          </p>

          <h3 class="sub-title">评审门禁检查项</h3>
          <ul class="check-list">
            <li v-for="row in gateItems" :key="row[0]">
              <span class="check-list__mark">✓</span>
              <span><strong>{{ row[0] }}</strong>：{{ row[1] }}</span>
            </li>
          </ul>

          <div class="callout">
            <div class="callout__title">自审回避</div>
            <p>
              变更集创建者不能给自己的变更集下「通过」结论，除非团队里没有其他可评审人。
              小团队单人管理员时允许自审，避免流程死锁。
            </p>
          </div>
        </section>

        <!-- 09 验收与发布 -->
        <section id="release" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">09</span>
            <div>
              <h2>验收与发布：门禁之后的最后两步</h2>
              <p class="chapter__lead">
                待验收不是走过场：验收人要看验收标准、看评审门禁，确认代码与需求一致后才通过。
              </p>
            </div>
          </div>
          <div class="flow-inline">
            <span>待验收</span><span>→</span><span>对照验收标准</span><span>→</span><span>验收通过</span><span>→</span><span>发布</span><span>→</span><span>同步分支 / 刷新部署预检</span>
          </div>
          <p class="chapter__text">
            验收不通过会打回「开发中」，必须填写原因。发布后需求单进入已完成区，列表会置底并标记「已完成」。
            发布动作还会触发项目分支同步与部署预检刷新，避免部署页看到旧分支。
          </p>
          <div class="callout callout--accent">
            <div class="callout__title">发布前最后检查</div>
            <p>评审门禁通过 → 验收标准逐条满足 → 目标分支与提交正确 → 流水线与服务器在线 → 生产回退点已知。</p>
          </div>
        </section>

        <!-- 10 交付部署 -->
        <section id="delivery" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">10</span>
            <div>
              <h2>交付部署：把发布变成可重放的流程</h2>
              <p class="chapter__lead">
                服务器接入、流水线阶段、部署记录三件套。目标不是「一键上线」，而是每次上线都能查到做了什么、失败在哪、怎么回退。
              </p>
            </div>
          </div>

          <div class="feature-grid">
            <article class="feature-card">
              <div class="feature-card__title">服务器配置</div>
              <p>添加云主机、选择厂商与系统、填写 SSH 凭据；凭据加密落库、不回显。连接测试会给出明确失败原因。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">流水线</div>
              <p>阶段可编排拉代码、装依赖、构建、迁移、健康检查；分支白名单限制可发布分支；同一团队串行执行。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">部署记录</div>
              <p>记录分支、提交、操作人、阶段状态与增量日志；失败可回退到上一个生产提交，回退本身也留痕。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">权限边界</div>
              <p>只有管理员能创建服务器与流水线；成员可以按白名单分支触发已配置的流水线。</p>
            </article>
          </div>
        </section>

        <!-- 11 通知与智能能力 -->
        <section id="assistant" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">11</span>
            <div>
              <h2>通知、助手与能力外接</h2>
              <p class="chapter__lead">
                平台内的变化要能被感知，平台外的工具要能安全接入。这三块负责「协作触达」与「能力延展」。
              </p>
            </div>
          </div>
          <div class="feature-grid">
            <article class="feature-card">
              <div class="feature-card__title">通知铃铛</div>
              <p>需求分配、状态变化、评审与部署结果都会进入通知；未读数显示在顶栏和「代码评审」导航上。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">平台助手</div>
              <p>只回答平台怎么用：页面在哪、字段什么意思、状态下一步是什么。不写数据、不跑流水线。</p>
            </article>
            <article class="feature-card">
              <div class="feature-card__title">能力外接（MCP）</div>
              <p>签发带 scopes 的个人令牌，把需求、评审、部署等能力开放给外部智能体；调用有审计记录。</p>
            </article>
          </div>
        </section>

        <!-- 12 FAQ -->
        <section id="faq" class="chapter">
          <div class="chapter__head">
            <span class="chapter__num u-mono">12</span>
            <div>
              <h2>常见问题</h2>
              <p class="chapter__lead">如果页面引导和上面的说明还没解决，先看这里。</p>
            </div>
          </div>
          <div class="faq">
            <CollapsePanel
              v-for="item in faqs"
              :key="item.q"
              :title="item.q"
              class="faq__item"
            >
              <p class="faq__answer">{{ item.a }}</p>
            </CollapsePanel>
          </div>

          <div class="guide__footer-cta">
            <div>
              <div class="u-label">下一步</div>
              <h3>回到工作台，用蒙版引导走一遍</h3>
              <p>左侧栏「新手引导」会按当前页面逐步高亮按钮；看完再回来查文档也可以。</p>
            </div>
            <div class="guide__footer-actions">
              <button class="btn btn--primary" type="button" @click="startTour">开始页面引导</button>
              <button class="btn" type="button" @click="goWorkspace">进入工作台</button>
            </div>
          </div>
        </section>
      </main>
    </div>
  </div>
</template>

<style scoped>
.guide {
  min-height: 100vh;
  padding-bottom: var(--space-16);
  background:
    radial-gradient(70% 40% at 50% 0%, color-mix(in srgb, var(--accent-blue) 10%, transparent), transparent 70%),
    var(--bg-paper);
}
.guide__top {
  position: sticky;
  top: 0;
  z-index: 30;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-6);
  height: var(--topbar-h);
  padding: 0 var(--margin);
  border-bottom: 1px solid var(--glass-border);
  background: var(--surface-glass);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
}
.guide__brand {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  font-weight: 650;
}
.guide__brand-mark {
  width: 18px;
  height: 18px;
  display: inline-flex;
}
.guide__brand-mark svg {
  width: 100%;
  height: 100%;
  fill: var(--accent);
  stroke: var(--accent-blue);
  stroke-width: 0.6;
}
.guide__top-actions {
  display: flex;
  gap: var(--space-2);
}
.guide__hero {
  max-width: 1180px;
  margin: 0 auto;
  padding: var(--space-16) var(--margin) var(--space-12);
  display: grid;
  grid-template-columns: 1.15fr 0.85fr;
  gap: var(--space-12);
  align-items: center;
}
.guide__eyebrow {
  color: var(--accent);
  letter-spacing: 0.16em;
}
.guide__title {
  margin-top: var(--space-4);
  font-size: clamp(34px, 4vw, 52px);
  line-height: 1.12;
  letter-spacing: -0.03em;
}
.guide__lead {
  margin-top: var(--space-4);
  max-width: 56ch;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.9;
}
.guide__hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
  margin-top: var(--space-6);
}
.guide__hero-stats {
  display: flex;
  gap: var(--space-8);
  margin-top: var(--space-8);
}
.guide__hero-stats > div {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
.guide__hero-stats strong {
  font-size: 30px;
  line-height: 1;
  font-weight: 650;
  color: var(--ink);
}
.guide__hero-card {
  padding: var(--space-5);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-xl);
  background: var(--card-fill);
  box-shadow: var(--shadow-2);
}
.hero-flow {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.hero-flow__row {
  display: grid;
  grid-template-columns: 30px 1fr auto;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--line-hair);
}
.hero-flow__row:last-child {
  border-bottom: 0;
}
.hero-flow__num {
  color: var(--accent);
  font-size: 11px;
}
.hero-flow__title {
  font-size: var(--fs-label);
  font-weight: 600;
}
.hero-flow__page {
  color: var(--ink-3);
  font-size: 10px;
}
.hero-flow__foot {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-4);
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
  color: var(--ink-2);
  font-size: var(--fs-label);
}
.hero-flow__dot {
  width: 6px;
  height: 6px;
  border-radius: var(--radius-pill);
  background: var(--accent);
  box-shadow: 0 0 8px var(--accent);
}
.guide__layout {
  max-width: 1180px;
  margin: 0 auto;
  padding: 0 var(--margin);
  display: grid;
  grid-template-columns: 190px minmax(0, 1fr);
  gap: var(--space-12);
  align-items: start;
}
.guide__toc {
  position: sticky;
  top: calc(var(--topbar-h) + var(--space-6));
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.guide__toc-title {
  margin-bottom: var(--space-2);
}
.guide__toc-link {
  padding: var(--space-2) var(--space-3);
  border: 0;
  border-left: 2px solid transparent;
  background: transparent;
  color: var(--ink-2);
  font-size: var(--fs-label);
  text-align: left;
  transition: color var(--t-hover) var(--ease-standard),
    border-color var(--t-hover) var(--ease-standard);
}
.guide__toc-link:hover {
  color: var(--ink);
}
.guide__toc-link.is-active {
  border-left-color: var(--accent);
  color: var(--accent-strong);
  background: color-mix(in srgb, var(--accent) 8%, transparent);
}
.guide__toc-help {
  margin-top: var(--space-6);
  padding: var(--space-3);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-md);
}
.guide__toc-help p {
  margin-top: var(--space-2);
  color: var(--ink-2);
  font-size: 11px;
  line-height: 1.7;
}
.guide__content {
  min-width: 0;
}
.chapter {
  padding: var(--space-8) 0 var(--space-12);
  border-bottom: 1px solid var(--line-hair);
  scroll-margin-top: calc(var(--topbar-h) + var(--space-4));
}
.chapter:last-child {
  border-bottom: 0;
}
.chapter__head {
  display: flex;
  gap: var(--space-4);
  align-items: flex-start;
  margin-bottom: var(--space-6);
}
.chapter__num {
  flex: 0 0 auto;
  padding-top: 4px;
  color: var(--accent);
  font-size: 12px;
}
.chapter h2 {
  font-size: 26px;
  line-height: 1.3;
  letter-spacing: -0.02em;
}
.chapter__lead {
  margin-top: var(--space-2);
  color: var(--ink-2);
  line-height: 1.85;
}
.chapter__text {
  color: var(--ink-2);
  line-height: 1.85;
  margin: var(--space-3) 0;
}
.sub-title {
  margin: var(--space-6) 0 var(--space-3);
  font-size: 16px;
  font-weight: 650;
}
.domain-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--space-3);
}
.domain-card {
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
}
.domain-card__title {
  font-weight: 650;
}
.domain-card__desc {
  margin: var(--space-1) 0 var(--space-2);
  color: var(--accent);
  font-size: 11px;
}
.domain-card p {
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.75;
}
.callout {
  margin: var(--space-6) 0;
  padding: var(--space-4) var(--space-5);
  border: 1px solid var(--line-base);
  border-left: 2px solid var(--accent-blue);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--accent-blue) 5%, transparent);
}
.callout--accent {
  border-left-color: var(--accent);
  background: color-mix(in srgb, var(--accent) 6%, transparent);
}
.callout__title {
  font-weight: 650;
  margin-bottom: var(--space-2);
}
.callout p {
  color: var(--ink-2);
  line-height: 1.8;
  font-size: var(--fs-label);
}
.page-map {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--space-3);
}
.page-map__group {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  font-size: var(--fs-label);
}
.page-map__group span {
  color: var(--ink-2);
}
.flow-list {
  display: flex;
  flex-direction: column;
}
.flow-item {
  display: grid;
  grid-template-columns: 46px minmax(0, 1fr);
  gap: var(--space-3);
}
.flow-item__rail {
  display: flex;
  flex-direction: column;
  align-items: center;
}
.flow-item__num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: 1px solid color-mix(in srgb, var(--accent) 42%, transparent);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent) 10%, transparent);
  color: var(--accent-strong);
  font-size: 11px;
}
.flow-item__line {
  flex: 1;
  width: 1px;
  min-height: 34px;
  background: linear-gradient(var(--line-base), transparent);
}
.flow-item__body {
  padding-bottom: var(--space-6);
}
.flow-item__title {
  font-weight: 650;
}
.flow-item__page {
  margin: 2px 0 var(--space-2);
  color: var(--ink-3);
}
.flow-item__body p {
  color: var(--ink-2);
  line-height: 1.8;
  font-size: var(--fs-label);
}
.state-path {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}
.state-chip {
  padding: 4px 12px;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-pill);
  background: var(--bg-sunken);
  color: var(--ink);
  font-size: var(--fs-label);
}
.state-chip[data-state="developing"] { border-color: color-mix(in srgb, var(--status-developing) 50%, transparent); color: var(--status-developing); }
.state-chip[data-state="pending_test"] { border-color: color-mix(in srgb, var(--status-pending-test) 50%, transparent); color: var(--status-pending-test); }
.state-chip[data-state="pending_accept"] { border-color: color-mix(in srgb, var(--status-pending-accept) 50%, transparent); color: var(--status-pending-accept); }
.state-chip[data-state="accepted"] { border-color: color-mix(in srgb, var(--status-accepted) 50%, transparent); color: var(--status-accepted); }
.state-chip[data-state="released"] { border-color: color-mix(in srgb, var(--status-released) 50%, transparent); color: var(--status-released); }
.state-arrow {
  color: var(--ink-3);
}
.state-side {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-4);
  margin-top: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px dashed var(--line-hair);
  color: var(--ink-2);
  font-size: var(--fs-label);
}
.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
}
.doc-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-label);
}
.doc-table th,
.doc-table td {
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  text-align: left;
  vertical-align: top;
  line-height: 1.7;
}
.doc-table th {
  background: var(--bg-sunken);
  color: var(--ink-2);
  font-weight: 600;
  white-space: nowrap;
}
.doc-table tr:last-child td {
  border-bottom: 0;
}
.doc-table td {
  color: var(--ink-2);
}
.doc-table td strong {
  color: var(--ink);
}
.feature-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-3);
}
.feature-card {
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
}
.feature-card__title {
  font-weight: 650;
  margin-bottom: var(--space-2);
}
.feature-card p {
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.8;
}
.mock-iter {
  margin-top: var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--line-base);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}
.mock-iter__top {
  display: flex;
  justify-content: space-between;
  gap: var(--space-2);
  font-size: 11px;
  color: var(--ink-2);
}
.mock-iter__bar {
  height: 4px;
  margin: var(--space-2) 0;
  border-radius: var(--radius-pill);
  background: var(--line-hair);
  overflow: hidden;
}
.mock-iter__bar span {
  display: block;
  width: 21%;
  height: 100%;
  background: var(--accent-grad);
}
.mock-iter__meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
}
.mock-iter__meta strong {
  font-size: 18px;
}
.mock-group {
  margin-top: var(--space-3);
  border: 1px solid var(--line-base);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  overflow: hidden;
}
.mock-group__head,
.mock-group__row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  font-size: 11px;
}
.mock-group__head {
  border-bottom: 1px solid var(--line-hair);
}
.mock-group__head .u-mono {
  margin-left: auto;
  color: var(--ink-3);
}
.mock-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent) 16%, transparent);
  color: var(--accent-strong);
  font-size: 10px;
}
.mock-group__row {
  border-bottom: 1px solid var(--line-hair);
  color: var(--ink-2);
}
.mock-group__row:last-child {
  border-bottom: 0;
}
.code-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-4);
  border: 1px solid var(--line-base);
  border-radius: var(--radius-md);
  background: var(--bg-void);
  font-family: var(--font-mono);
}
.code-block code {
  color: var(--accent-strong);
  font-size: var(--fs-mono);
}
.code-block span {
  color: var(--ink-3);
  font-size: 11px;
}
.detail-list {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  overflow: hidden;
}
.detail-list__row {
  display: grid;
  grid-template-columns: 130px minmax(0, 1fr);
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  font-size: var(--fs-label);
}
.detail-list__row:last-child {
  border-bottom: 0;
}
.detail-list__key {
  font-weight: 650;
  color: var(--ink);
}
.detail-list__val {
  color: var(--ink-2);
  line-height: 1.7;
}
.compare-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: var(--space-3);
}
.compare-card {
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
}
.compare-card--bug {
  border-color: color-mix(in srgb, var(--signal-warn) 34%, var(--line-hair));
}
.compare-card__title {
  font-weight: 650;
  margin-bottom: var(--space-2);
}
.compare-card ul {
  margin: 0;
  padding-left: 18px;
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.9;
}
.flow-inline {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-md);
  color: var(--ink-2);
  font-size: var(--fs-label);
}
.flow-inline span:nth-child(even) {
  color: var(--accent);
}
.check-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.check-list li {
  display: flex;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.7;
}
.check-list__mark {
  color: var(--accent);
  font-family: var(--font-mono);
}
.faq {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.faq__item :deep(.collapse__head) {
  padding: var(--space-3) var(--space-4);
}
.faq__answer {
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.85;
}
.guide__footer-cta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-6);
  margin-top: var(--space-8);
  padding: var(--space-6);
  border: 1px solid color-mix(in srgb, var(--accent) 32%, var(--line-hair));
  border-radius: var(--radius-xl);
  background: color-mix(in srgb, var(--accent) 6%, transparent);
}
.guide__footer-cta h3 {
  margin: var(--space-1) 0;
  font-size: 18px;
}
.guide__footer-cta p {
  color: var(--ink-2);
  font-size: var(--fs-label);
}
.guide__footer-actions {
  display: flex;
  gap: var(--space-2);
  flex: 0 0 auto;
}
@media (max-width: 1000px) {
  .guide__hero {
    grid-template-columns: 1fr;
    gap: var(--space-8);
  }
  .guide__layout {
    grid-template-columns: 1fr;
    gap: var(--space-6);
  }
  .guide__toc {
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
    gap: var(--space-1);
    padding-bottom: var(--space-3);
    border-bottom: 1px solid var(--line-hair);
  }
  .guide__toc-title,
  .guide__toc-help {
    display: none;
  }
  .guide__toc-link {
    border-left: 0;
    border-bottom: 2px solid transparent;
    padding: var(--space-1) var(--space-2);
  }
  .guide__toc-link.is-active {
    border-bottom-color: var(--accent);
  }
}
@media (max-width: 640px) {
  .guide__hero {
    padding-top: var(--space-8);
  }
  .guide__top-actions .btn--quiet {
    display: none;
  }
  .guide__footer-cta {
    flex-direction: column;
    align-items: flex-start;
  }
  .detail-list__row {
    grid-template-columns: 1fr;
    gap: var(--space-1);
  }
}
</style>
