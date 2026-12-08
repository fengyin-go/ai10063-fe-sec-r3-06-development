<template>
  <section class="page review-detail" data-testid="risk-review" :data-record="String(entryId)">
    <header class="page-head">
      <div>
        <h2>风险记录 {{ entryId }} · 选区复核</h2>
        <p class="page-desc">
          按高亮选区逐处受理；同文不同位置各自独立。原文只按字符偏移定位，
          尖括号、实体文字与自定义标记都按普通文字显示。
        </p>
      </div>
      <div class="page-actions">
        <a class="btn" :href="`/risk_label`" data-testid="back-to-list">返回风险列表</a>
        <button class="btn" type="button" data-testid="reload-review" @click="load">刷新原文</button>
        <button class="btn" type="button" data-testid="export-review" @click="exportRecord">导出风险清单</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="review-error">{{ errorMessage }}</p>
    <p v-if="notice" class="inline-notice" data-testid="review-notice">{{ notice }}</p>

    <article class="source-panel">
      <h3>原文 · v{{ detail?.['原文版本'] ?? '—' }}</h3>
      <p class="source-meta">
        来源：{{ detail?.['原文来源'] ?? '—' }} · 登记人：{{ detail?.['原文登记人'] ?? '—' }}
        <span v-if="detail?.['待核原件']" class="stale-note" data-testid="stale-count">
          待核原件：{{ detail['待核原件'] }}
        </span>
      </p>
      <p class="source-text" data-testid="source-text">{{ detail?.['原文'] ?? '尚未登记原文' }}</p>
    </article>

    <div class="span-list">
      <article
        v-for="span in sortedSpans"
        :key="span.id"
        class="span-card"
        :data-testid="`span-${span.id}`"
        :data-status="span.status"
      >
        <header class="span-head">
          <strong>选区 #{{ span.id }}</strong>
          <span class="span-status" :data-status="span.status">{{ span.status }}</span>
          <span class="span-range" v-if="span.resolved">[{{ span.resolved.start }}, {{ span.resolved.end }})</span>
        </header>
        <template v-if="span.resolved">
          <p class="span-context">
            …{{ span.resolved.before }}<mark data-testid="highlight">{{ span.resolved.text }}</mark>{{ span.resolved.after }}…
          </p>
          <p class="span-quote">选中文字：<code>{{ span.resolved.text }}</code></p>
        </template>
        <p v-else class="span-missing" data-testid="span-unlocated">
          该选区已无法定位到当前原文。请保留待核原件，或按当前原文重新定位后再受理。
        </p>

        <p v-if="span.obsolete" class="stale-note" data-testid="span-snapshot">
          待核原件 v{{ span.obsolete.version }} [{{ span.obsolete.start }}, {{ span.obsolete.end }})
          在旧原文：<code>{{ span.obsolete.text }}</code>（旧结论：{{ span.obsolete.status }}）
        </p>

        <p v-if="span.reviewer || span.comment" class="span-remark">
          复核人：{{ span.reviewer || '—' }} · 说明：{{ span.comment || '—' }}
        </p>

        <div class="span-actions">
          <button
            class="btn primary"
            type="button"
            data-testid="confirm-span"
            :disabled="!span.resolved || busy"
            @click="act(span, 'confirm')"
          >确认本选区</button>
          <button
            class="btn"
            type="button"
            data-testid="dismiss-span"
            :disabled="!span.resolved || busy"
            @click="act(span, 'dismiss')"
          >驳回本选区</button>
          <button
            class="btn ghost"
            type="button"
            data-testid="hold-span"
            :disabled="busy"
            @click="act(span, 'hold')"
          >保留待核原件</button>
        </div>

        <form class="relocate-form" @submit.prevent="relocate(span)">
          <label>
            <span>重新定位到当前原文的字符区间</span>
            <input
              v-model="relocateStart[span.id]"
              :data-testid="`relocate-start-${span.id}`"
              type="number"
              min="0"
              placeholder="起始偏移"
            />
          </label>
          <label>
            <span>结束偏移（不含）</span>
            <input
              v-model="relocateEnd[span.id]"
              :data-testid="`relocate-end-${span.id}`"
              type="number"
              min="1"
              placeholder="结束偏移"
            />
          </label>
          <button class="btn" type="submit" data-testid="relocate-span" :disabled="busy">
            重新定位并保留旧结论
          </button>
        </form>

        <details v-if="span.history?.length" class="span-history">
          <summary>定位历史（{{ span.history.length }}）</summary>
          <ul>
            <li v-for="(item, index) in span.history" :key="index">
              v{{ item.version }} · [{{ item.start }}, {{ item.end }}) · {{ item.text }}
            </li>
          </ul>
        </details>
      </article>
      <p v-if="!sortedSpans.length" class="empty-state" data-testid="no-spans">
        该记录还没有高亮选区，可登记原文与选区后再复核。
      </p>
    </div>

    <article class="source-panel">
      <h3>原文更正历史</h3>
      <ul class="trace-list">
        <li v-for="trace in detail?.['原文溯源'] ?? []" :key="String(trace.version)">
          v{{ trace.version }} · {{ trace.origin }} · {{ trace.actor || '—' }} ·
          <code>{{ shorten(String(trace.source ?? '')) }}</code>
        </li>
        <li v-if="!(detail?.['原文溯源'] ?? []).length" class="empty-state">暂无更正历史</li>
      </ul>
    </article>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  attachRiskSource,
  downloadEntries,
  getRiskSelections,
  runSelectionAction,
} from '@/api/backend-service'
import type { SelectionDetail, SelectionSpan } from '@/api/backend-service'

const props = defineProps<{ entryId: string }>()
const entryId = Number(props.entryId)
const detail = ref<SelectionDetail | null>(null)
const errorMessage = ref('')
const notice = ref('')
const busy = ref(false)
const relocateStart = ref<Record<number, string>>({})
const relocateEnd = ref<Record<number, string>>({})

const sortedSpans = computed(() => {
  const spans = detail.value?.selections ?? []
  return [...spans].sort((a, b) => {
    const left = a.resolved?.start ?? a.obsolete?.start ?? Number.MAX_SAFE_INTEGER
    const right = b.resolved?.start ?? b.obsolete?.start ?? Number.MAX_SAFE_INTEGER
    return left - right || a.id - b.id
  })
})

function shorten(text: string) {
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}

async function load() {
  errorMessage.value = ''
  try {
    detail.value = await getRiskSelections(entryId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '原文读取失败'
  }
}

async function act(span: SelectionSpan, action: string) {
  busy.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await runSelectionAction(entryId, span.id, action, {
      reviewer: '复核人',
      segmentVersion: span.version,
    })
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '选区复核失败'
  } finally {
    busy.value = false
  }
}

async function relocate(span: SelectionSpan) {
  const start = Number(relocateStart.value[span.id])
  const end = Number(relocateEnd.value[span.id])
  if (!Number.isInteger(start) || !Number.isInteger(end)) {
    errorMessage.value = '重新定位需要填写整数偏移'
    return
  }
  busy.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await runSelectionAction(entryId, span.id, 'relocate', {
      reviewer: '复核人',
      relocation: { start, end },
    })
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重新定位失败'
  } finally {
    busy.value = false
  }
}

async function exportRecord() {
  errorMessage.value = ''
  try {
    await downloadEntries('risk_label', {})
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

// 预留：前端若需要修正原文，走同一个登记入口，提交内容按纯文本处理。
async function replaceSource(source: string, quotes: string[]) {
  const result = await attachRiskSource(entryId, source, {
    origin: '原文更正',
    actor: '整理人',
    segments: quotes.map((quote) => ({ quote })),
  })
  if (!result.ok) throw new Error(result.message ?? '原文更正失败')
  await load()
}

onMounted(load)
defineExpose({ replaceSource })
</script>
