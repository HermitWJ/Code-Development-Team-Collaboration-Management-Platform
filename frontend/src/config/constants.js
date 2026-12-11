// 展示用常量。状态/类型的「可用取值」由后端接口与枚举决定，这里只负责中文标签。
export const STATUS_LABELS = {
  planning: '规划中',
  developing: '开发中',
  pending_test: '待测试',
  pending_accept: '待验收',
  accepted: '验收通过',
  released: '已发布',
  cancelled: '已取消',
  suspended: '已挂起',
}

// 主线五态各占一个色相，取消/挂起共用「旁路」斜纹态。
// 不只靠颜色：每态另有图标/形状差异，色弱与灰度打印下也能区分。
export const STATUS_TONES = {
  planning: 'planning',
  developing: 'developing',
  pending_test: 'pending_test',
  pending_accept: 'pending_accept',
  accepted: 'accepted',
  released: 'released',
  cancelled: 'branch',
  suspended: 'branch',
}

export const STATUS_GLYPHS = {
  planning: '○',
  developing: '◐',
  pending_test: '◇',
  pending_accept: '◆',
  accepted: '◉',
  released: '✓',
  cancelled: '×',
  suspended: '∥',
}

export const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  ...Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label })),
]

// 状态主线：六步；已取消 / 已挂起走旁路，不塞进主线
export const STATUS_STEPS = [
  { key: 'planning', label: '规划中', tone: 'planning' },
  { key: 'developing', label: '开发中', tone: 'developing' },
  { key: 'pending_test', label: '待测试', tone: 'pending_test' },
  { key: 'pending_accept', label: '待验收', tone: 'pending_accept' },
  { key: 'accepted', label: '验收通过', tone: 'accepted' },
  { key: 'released', label: '已发布', tone: 'released' },
]

export const BRANCH_STATUSES = ['cancelled', 'suspended']

export const PRIORITY_LABELS = {
  low: '低',
  medium: '中',
  high: '高',
  urgent: '紧急',
}

export const PRIORITY_TONES = {
  low: 'low',
  medium: 'medium',
  high: 'high',
  urgent: 'urgent',
}

export const ROLE_LABELS = {
  owner: '管理员',
  acceptor: '验收负责人',
  member: '成员',
}

// 变更集状态：颜色复用主线五态，避免再引一套色板
export const REVIEW_STATUS_LABELS = {
  draft: '草稿',
  in_review: '评审中',
  changes_requested: '待修改',
  approved: '已通过',
  merged: '已合并',
  abandoned: '已废弃',
}

export const REVIEW_STATUS_TONES = {
  draft: 'planning',
  in_review: 'developing',
  changes_requested: 'pending_accept',
  approved: 'released',
  merged: 'released',
  abandoned: 'branch',
}

export const REVIEW_STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  ...Object.entries(REVIEW_STATUS_LABELS).map(([value, label]) => ({ value, label })),
]

export const SEVERITY_LABELS = {
  p0: 'P0 · 阻断',
  p1: 'P1 · 严重',
  p2: 'P2 · 建议',
}

export const SEVERITY_OPTIONS = Object.entries(SEVERITY_LABELS).map(
  ([value, label]) => ({ value, label })
)

// 团队管理员（owner）唯一，不参与分配；可分配的只有这两类
export const ASSIGNABLE_ROLES = [
  { value: 'member', label: '成员' },
  { value: 'acceptor', label: '验收负责人' },
]

export const STORY_TYPES = [
  { value: 'feat', label: 'feat · 新功能' },
  { value: 'fix', label: 'fix · 缺陷修复' },
  { value: 'docs', label: 'docs · 文档' },
  { value: 'refactor', label: 'refactor · 重构' },
  { value: 'perf', label: 'perf · 性能' },
  { value: 'test', label: 'test · 测试' },
  { value: 'chore', label: 'chore · 杂务' },
]

// 需求单不再提供 fix：缺陷单固定 fix，提交前缀直接由模块区分
export const REQUIREMENT_TYPES = STORY_TYPES.filter((item) => item.value !== 'fix')
export const BUG_TYPE = { value: 'fix', label: 'fix · 缺陷修复' }

/** 把 git@ / .git 形式的仓库地址规整成网页地址，供外链跳转用。 */
export function repoWebUrl(url) {
  let value = (url || '').trim()
  if (!value) return ''
  if (value.startsWith('git@')) {
    value = 'https://' + value.slice(4).replace(':', '/')
  }
  if (!/^https?:\/\//i.test(value)) return ''
  if (value.endsWith('.git')) value = value.slice(0, -4)
  return value.replace(/\/$/, '')
}

export function repoLinks(repoUrl, branch = '', baseBranch = '', sha = '') {
  const base = repoWebUrl(repoUrl)
  if (!base) return { repo: '', branch: '', compare: '', commit: '' }
  return {
    repo: base,
    branch: branch ? `${base}/tree/${branch}` : '',
    compare: baseBranch && branch ? `${base}/compare/${baseBranch}...${branch}` : '',
    commit: sha ? `${base}/commit/${sha}` : '',
  }
}

export function formatTime(iso) {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  })
}

// 交付部署：状态标签与耗时展示集中在这里，页面不再各写一份
export const DEPLOY_STATUS_LABELS = {
  queued: '排队中',
  running: '部署中',
  success: '成功',
  failed: '失败',
  canceled: '已取消',
  timeout: '超时',
}

export const DEPLOY_STATUS_TONES = {
  queued: 'planning',
  running: 'developing',
  success: 'released',
  failed: 'failed',
  canceled: 'canceled',
  timeout: 'failed',
}

export const DEPLOY_ENV_LABELS = {
  production: '生产',
  staging: '预发',
  test: '测试',
}

export function formatDuration(ms) {
  const value = Number(ms) || 0
  if (!value) return '—'
  if (value < 1000) return `${value} ms`
  const seconds = value / 1000
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  return rest ? `${minutes}m ${rest}s` : `${minutes}m`
}
