<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const teamId = computed(() => Number(route.params.teamId) || 0)
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 智能能力 / 平台助手</nav>
        <h1 class="display">平台助手</h1>
        <p class="u-muted page__lead">
          只解释这个平台怎么用：页面在哪、字段什么意思、需求单怎么流转。
          它不接写工具，不会替你改需求、过评审或发生产。
        </p>
      </div>
      <div class="page__head-right">
        <button
          class="btn btn--primary btn--sm"
          @click="router.push({ name: 'mcp-access', params: { teamId } })"
        >
          去能力外接
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="assistant-grid" data-tour="assistant-panel">
      <article class="box">
        <div class="u-label u-mono">scope 01</div>
        <h2 class="box__title">能回答什么</h2>
        <ul class="list">
          <li>某个页面在哪里、某个按钮为什么不可点。</li>
          <li>需求单状态机的下一步、验收门禁缺什么。</li>
          <li>变更集、评审轮次、流水线阶段的字段含义。</li>
        </ul>
      </article>

      <article class="box">
        <div class="u-label u-mono">scope 02</div>
        <h2 class="box__title">不做什么</h2>
        <ul class="list">
          <li>不创建、不修改需求单与成员。</li>
          <li>不提交评审结论、不确认 P0、不验收。</li>
          <li>不运行流水线，也不读取仓库源码。</li>
        </ul>
      </article>

      <article class="box">
        <div class="u-label u-mono">scope 03</div>
        <h2 class="box__title">当前状态</h2>
        <p class="u-muted">
          本期先落只读介绍与帮助入口，问答循环后续接入。
          需要 AI 真正动手时，走「能力外接」签发令牌，用自己的客户端完成。
        </p>
        <span class="chip chip--accent">只读</span>
      </article>
    </div>
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-12) var(--margin) var(--space-16);
}
.page__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-8);
}
.page__crumb { margin-bottom: var(--space-4); }
.page__head-right { display: flex; gap: var(--space-2); }
.page__lead { margin-top: var(--space-2); max-width: 720px; }
.page__rule {
  height: 1px;
  margin-bottom: var(--space-8);
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 52%, transparent),
    color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%,
    var(--line-hair) 82%
  );
}
.assistant-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: var(--space-4);
}
.box {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
}
.box__title { margin: 0; font-size: 15px; font-weight: 600; }
.list {
  margin: 0;
  padding-left: 18px;
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.9;
}
.chip {
  align-self: flex-start;
  padding: 1px 7px;
  border: 1px solid var(--line-hair);
  font-size: 10px;
  color: var(--ink-2);
}
.chip--accent { border-color: var(--accent); color: var(--accent); }
</style>
