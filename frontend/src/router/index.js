import { createRouter, createWebHistory } from 'vue-router'

import { getToken } from '../api/http'
import AppShell from '../layouts/AppShell.vue'
import Login from '../views/Login.vue'
import Register from '../views/Register.vue'
import AgentCenter from '../views/AgentCenter.vue'
import AgentEdit from '../views/AgentEdit.vue'
import CapabilityModules from '../views/agents/CapabilityModules.vue'
import PromptTemplates from '../views/agents/PromptTemplates.vue'
import PlatformTeams from '../views/PlatformTeams.vue'
import Workbench from '../views/Workbench.vue'
import BranchList from '../views/code/BranchList.vue'
import CommitDetail from '../views/code/CommitDetail.vue'
import CommitList from '../views/code/CommitList.vue'
import ProjectList from '../views/code/ProjectList.vue'
import ReviewDetail from '../views/code/ReviewDetail.vue'
import ReviewList from '../views/code/ReviewList.vue'
import DeploymentList from '../views/delivery/DeploymentList.vue'
import EnvironmentList from '../views/delivery/EnvironmentList.vue'
import PipelineList from '../views/delivery/PipelineList.vue'
import StoryManage from '../views/story/StoryManage.vue'

const routes = [
  { path: '/login', name: 'login', component: Login, meta: { public: true } },
  { path: '/register', name: 'register', component: Register, meta: { public: true } },
  {
    path: '/',
    component: AppShell,
    children: [
      {
        path: '',
        redirect: () => {
          const teamId = localStorage.getItem('collab_team_id')
          return teamId ? `/teams/${teamId}/workbench` : '/login'
        },
      },
      {
        path: 'teams/:teamId/workbench',
        name: 'workbench',
        component: Workbench,
      },
      // 兼容旧入口：工作看板与团队设置已合并到工作台页签
      {
        path: 'teams/:teamId/dashboard',
        name: 'dashboard',
        redirect: (to) => ({
          name: 'workbench',
          params: { teamId: to.params.teamId },
        }),
      },
      {
        path: 'platform/teams',
        name: 'platform-teams',
        component: PlatformTeams,
      },
      {
        path: 'teams/:teamId/settings',
        name: 'team-settings',
        redirect: (to) => ({
          name: 'workbench',
          params: { teamId: to.params.teamId },
          query: { tab: 'team' },
        }),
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
      {
        path: 'teams/:teamId/agents',
        name: 'agents',
        component: AgentCenter,
      },
      {
        path: 'teams/:teamId/agents/new',
        name: 'agent-new',
        component: AgentEdit,
      },
      // 智能能力配置资产：提示词模板与能力模块（静态路径须在 :agentId 之前）
      {
        path: 'teams/:teamId/agents/prompt-templates',
        name: 'prompt-templates',
        component: PromptTemplates,
      },
      {
        path: 'teams/:teamId/agents/modules',
        name: 'capability-modules',
        component: CapabilityModules,
      },
      {
        path: 'teams/:teamId/agents/:agentId',
        name: 'agent-edit',
        component: AgentEdit,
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
