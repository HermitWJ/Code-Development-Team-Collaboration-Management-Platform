<script setup>
/**
 * 路由切换进度条：每次路径变化重新播放一次，给出"页面正在切换"的即时反馈。
 * 只做视觉提示，不参与真实加载状态。
 */
import { useRoute } from 'vue-router'

const route = useRoute()
</script>

<template>
  <div class="route-progress" aria-hidden="true">
    <span :key="route.fullPath" class="route-progress__bar"></span>
  </div>
</template>

<style scoped>
.route-progress {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 2px;
  z-index: 80;
  pointer-events: none;
  overflow: hidden;
}
.route-progress__bar {
  display: block;
  height: 100%;
  width: 0;
  border-radius: 0 var(--radius-pill) var(--radius-pill) 0;
  background: var(--accent-grad);
  box-shadow: 0 0 14px 0 color-mix(in srgb, var(--accent) 65%, transparent);
  animation: route-progress 720ms var(--ease-out) both;
}
@keyframes route-progress {
  0% {
    width: 0;
    opacity: 1;
  }
  55% {
    width: 74%;
    opacity: 1;
  }
  88% {
    width: 96%;
    opacity: 1;
  }
  100% {
    width: 100%;
    opacity: 0;
  }
}
</style>
