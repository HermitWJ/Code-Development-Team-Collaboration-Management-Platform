import { createRouter, createWebHistory } from 'vue-router'

import { getToken } from '../api/http'
import AppShell from '../layouts/AppShell.vue'
import Guide from '../views/Guide.vue'
import Login from '../views/Login.vue'
import Register from '../views/Register.vue'
import AssistantHome from '../views/agents/AssistantHome.vue'
import McpAccess from '../views/agents/McpAccess.vue'
import Dashboard from '../views/Dashboard.vue'
import PlatformTeams from '../views/PlatformTeams.vue'
import TeamSettings from '../views/TeamSettings.vue'
import BranchList from '../views/code/BranchList.vue'
import CommitDetail from '../views/code/CommitDetail.vue'
import CommitList from '../views/code/CommitList.vue'
import ProjectList from '../views/code/ProjectList.vue'
import ReviewDetail from '../views/code/ReviewDetail.vue'
import ReviewList from '../views/code/ReviewList.vue'
import DeploymentList from '../views/delivery/DeploymentList.vue'
import EnvironmentList from '../views/delivery/EnvironmentList.vue'
import PipelineList from '../views/delivery/PipelineList.vue'
import IterationBoard from '../views/iteration/IterationBoard.vue'
import StoryManage from '../views/story/StoryManage.vue'

const routes = [
  { path: '/login', name: 'login', component: Login, meta: { public: true } },
  { path: '/register', name: 'register', component: Register, meta: { public: true } },
  { path: '/guide', name: 'guide', component: Guide, meta: { public: true } },
  {
    path: '/',
    component: AppShell,
    children: [
      {
        path: '',
        redirect: () => {
          const teamId = localStorage.getItem('collab_team_id')
          return teamId ? `/teams/${teamId}/dashboard` : '/login'
        },
      },
      {
        path: 'teams/:teamId/dashboard',
        name: 'dashboard',
        component: Dashboard,
      },
      {
        path: 'teams/:teamId/settings',
        name: 'team-settings',
        component: TeamSettings,
      },
      // 兼容上一版工作台入口：按页签跳回对应页面
      {
        path: 'teams/:teamId/workbench',
        redirect: (to) => ({
          name: to.query.tab === 'team' ? 'team-settings' : 'dashboard',
          params: { teamId: to.params.teamId },
        }),
      },
      {
        path: 'platform/teams',
        name: 'platform-teams',
        component: PlatformTeams,
      },
      {
        path: 'teams/:teamId/projects',
        name: 'projects',
        component: ProjectList,
      },
      {
        // 兼容上一版入口
        path: 'teams/:teamId/code/projects',
        redirect: (to) => ({ name: 'projects', params: { teamId: to.params.teamId } }),
      },
      {
        path: 'teams/:teamId/stories',
        name: 'stories',
        component: StoryManage,
        meta: { category: 'story' },
      },
      {
        path: 'teams/:teamId/iterations',
        name: 'iterations',
        component: IterationBoard,
      },
      {
        path: 'teams/:teamId/bugs',
        name: 'bugs',
        component: StoryManage,
        meta: { category: 'bug' },
      },
      {
        path: 'teams/:teamId/code/branches',
        name: 'code-branches',
        component: BranchList,
      },
      {
        path: 'teams/:teamId/code/commits',
        name: 'code-commits',
        component: CommitList,
      },
      {
        path: 'teams/:teamId/code/commits/:sha',
        name: 'code-commit-detail',
        component: CommitDetail,
      },
      {
        path: 'teams/:teamId/reviews',
        name: 'code-reviews',
        component: ReviewList,
      },
      // 智能能力只保留两个入口：平台助手 + 能力外接
      {
        path: 'teams/:teamId/agents/assistant',
        name: 'platform-assistant',
        component: AssistantHome,
      },
      {
        path: 'teams/:teamId/agents/mcp',
        name: 'mcp-access',
        component: McpAccess,
      },
      // 旧多智能体页面统一回到平台助手，避免继续维护第二套配置面
      {
        path: 'teams/:teamId/agents',
        name: 'agents',
        redirect: (to) => `/teams/${to.params.teamId}/agents/assistant`,
      },
      {
        path: 'teams/:teamId/agents/new',
        name: 'agent-new',
        redirect: (to) => `/teams/${to.params.teamId}/agents/assistant`,
      },
      {
        path: 'teams/:teamId/agents/prompt-templates',
        name: 'prompt-templates',
        redirect: (to) => `/teams/${to.params.teamId}/agents/assistant`,
      },
      {
        path: 'teams/:teamId/agents/modules',
        name: 'capability-modules',
        redirect: (to) => `/teams/${to.params.teamId}/agents/assistant`,
      },
      {
        path: 'teams/:teamId/agents/:agentId',
        name: 'agent-edit',
        redirect: (to) => `/teams/${to.params.teamId}/agents/assistant`,
      },
      {
        path: 'teams/:teamId/reviews/:changeSetId',
        name: 'code-review-detail',
        component: ReviewDetail,
      },
      {
        path: 'teams/:teamId/pipelines',
        name: 'pipelines',
        component: PipelineList,
      },
      {
        path: 'teams/:teamId/environments',
        name: 'environments',
        component: EnvironmentList,
      },
      {
        path: 'teams/:teamId/deployments',
        name: 'deployments',
        component: DeploymentList,
      },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  // 顶栏是 sticky：切页/刷新必须回到顶部，否则上一页的滚动位置会把
  // 页面 48px 顶距卷到视口外，看起来像内容「顶格」。
  scrollBehavior(to, from, savedPosition) {
    if (savedPosition) return savedPosition
    return { top: 0, left: 0 }
  },
})

router.beforeEach((to) => {
  if (!to.meta.public && !getToken()) {
    return { name: 'login', query: { next: to.fullPath } }
  }
  if (to.name === 'login' && getToken()) {
    return { path: '/' }
  }
  return true
})

export default router
