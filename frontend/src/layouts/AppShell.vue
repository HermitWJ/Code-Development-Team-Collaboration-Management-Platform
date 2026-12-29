<script setup>
import { onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import ImageLightbox from '../components/ImageLightbox.vue'
import RouteProgress from '../components/RouteProgress.vue'
import SideNav from '../components/SideNav.vue'
import ToastHost from '../components/ToastHost.vue'
import TopBar from '../components/TopBar.vue'
import TourGuide from '../components/TourGuide.vue'
import { useProjectStore } from '../stores/project'
import { useTeamStore } from '../stores/team'

const route = useRoute()
const router = useRouter()
const teamStore = useTeamStore()
const projectStore = useProjectStore()

let lensFrame = 0
let lensTarget = null
let lensEvent = null

function clearLens() {
  if (lensTarget) {
    lensTarget.style.removeProperty('--glass-x')
    lensTarget.style.removeProperty('--glass-y')
    lensTarget = null
  }
}

function onPointerMove(event) {
  if (
    !window.matchMedia('(hover: hover) and (pointer: fine)').matches ||
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  ) {
    return
  }
  lensEvent = event
  if (lensFrame) return
  lensFrame = window.requestAnimationFrame(() => {
    lensFrame = 0
    if (!lensEvent || !(lensEvent.target instanceof Element)) return
    const nextTarget = lensEvent.target.closest(
      '.card, div.kpi, .filter-tray, .wb, .pane, .box'
    )
    if (lensTarget && lensTarget !== nextTarget) {
      lensTarget.style.removeProperty('--glass-x')
      lensTarget.style.removeProperty('--glass-y')
    }
    lensTarget = nextTarget
    if (!lensTarget) return
    const rect = lensTarget.getBoundingClientRect()
    lensTarget.style.setProperty('--glass-x', `${Math.round(lensEvent.clientX - rect.left)}px`)
    lensTarget.style.setProperty('--glass-y', `${Math.round(lensEvent.clientY - rect.top)}px`)
  })
}

function resetLens() {
  if (lensFrame) window.cancelAnimationFrame(lensFrame)
  lensFrame = 0
  clearLens()
}

onBeforeUnmount(resetLens)

onMounted(async () => {
  await teamStore.loadTeams()
  const routeTeamId = Number(route.params.teamId) || 0
  const target = routeTeamId || teamStore.teams[0]?.id || 0
  // 总是走一次 switchTeam：清缓存、重拉真实角色、epoch+1 触发页面加载
  await teamStore.switchTeam(target, { reload: false })
  await projectStore.loadProjects(target)
  if (!routeTeamId && target) {
    router.replace({ name: 'dashboard', params: { teamId: target } })
  }
})

// 直接改地址栏的 teamId 也要触发清缓存、重拉角色与项目列表
watch(
  () => route.params.teamId,
  async (value) => {
    const id = Number(value) || 0
    if (id && id !== teamStore.currentTeamId) {
      await teamStore.switchTeam(id, { reload: false })
      await projectStore.loadProjects(id)
    }
  }
)
</script>

<template>
  <div class="shell" @pointermove="onPointerMove" @pointerleave="resetLens">
    <RouteProgress />
    <SideNav />
    <div class="shell__body">
      <TopBar />
      <main class="shell__content">
        <router-view v-slot="{ Component, route: currentRoute }">
          <Transition name="route" mode="out-in">
            <component :is="Component" :key="currentRoute.path" />
          </Transition>
        </router-view>
      </main>
    </div>
    <TourGuide />
    <ToastHost />
    <ImageLightbox />
  </div>
</template>

<style scoped>
.shell {
  position: relative;
  display: flex;
  min-height: 100vh;
}
.shell__body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.shell__content {
  position: relative;
  flex: 1;
  min-width: 0;
}
</style>
