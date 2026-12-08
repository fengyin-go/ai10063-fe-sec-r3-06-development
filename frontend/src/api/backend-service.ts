import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult, ContractRisk, ClassificationResult,
  DiffResult, EntryRow, OverviewResult, PageResult, ReviewSubmit,
  TemplateMatch,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---------------------------------------------------------------------------
// 合同审查 AI API
// ---------------------------------------------------------------------------

/** AI 条款分类 */
export async function classifyClause(
  contractId: number, clauseText: string,
): Promise<ClassificationResult> {
  const response = await request('/api/contract-ai/classify', {
    method: 'POST',
    body: JSON.stringify({ contract_id: contractId, clause_text: clauseText }),
  })
  if (!response.ok) throw new Error('AI条款分类失败')
  return await response.json()
}

/** 批量 AI 条款分类 */
export async function batchClassifyClauses(
  contractId: number, clauses: string[],
): Promise<{ contract_id: number; total: number; items: ClassificationResult[] }> {
  const query = new URLSearchParams({ contract_id: String(contractId), clauses: JSON.stringify(clauses) })
  const response = await request(`/api/contract-ai/batch-classify?${query}`)
  if (!response.ok) throw new Error('批量AI分类失败')
  return await response.json()
}

/** 人工复核提交 */
export async function submitReview(item: ReviewSubmit): Promise<Record<string, unknown>> {
  const response = await request('/api/contract-ai/review', {
    method: 'POST',
    body: JSON.stringify(item),
  })
  if (!response.ok) throw new Error('提交复核失败')
  return await response.json()
}

/** 获取待人工复核列表 */
export async function getPendingReviews(): Promise<{ total: number; items: Record<string, unknown>[] }> {
  const response = await request('/api/contract-ai/pending-reviews')
  if (!response.ok) throw new Error('获取待复核列表失败')
  return await response.json()
}

/** 合同文本比对 */
export async function compareContracts(
  contractId: number, original: string, revised: string,
): Promise<DiffResult> {
  const response = await request('/api/contract-ai/diff', {
    method: 'POST',
    body: JSON.stringify({ contract_id: contractId, original, revised }),
  })
  if (!response.ok) throw new Error('合同比对失败')
  return await response.json()
}

/** 查询AI模型状态 */
// ---------------------------------------------------------------------------
// 风险选区 API
// ---------------------------------------------------------------------------

export type SelectionSpan = {
  id: number
  start: number
  end: number
  text: string
  quote?: string
  status: string
  version: number
  reviewer?: string
  comment?: string
  history?: Record<string, unknown>[]
  obsolete?: {
    source: string
    version: number
    start: number
    end: number
    text: string
    status: string
  } | null
  resolved: {
    start: number
    end: number
    text: string
    before: string
    after: string
  } | null
}

export type SelectionDetail = {
  id: number
  '原文版本': number
  '原文': string
  '原文来源': string
  '原文登记人': string
  '原文溯源': Record<string, unknown>[]
  '待核原件': string
  selections: SelectionSpan[]
}

/** 登记或更正风险记录的原文快照（可同时给出高亮选区）。 */
export async function attachRiskSource(
  id: number,
  source: string,
  options: {
    origin?: string
    actor?: string
    segments?: { quote?: string; start?: number; end?: number }[]
  } = {},
): Promise<{ ok: boolean; message?: string; entry?: EntryRow }> {
  const response = await request(`/api/risk_label/${id}/source`, {
    method: 'POST',
    body: JSON.stringify({
      source,
      origin: options.origin ?? '原文更正',
      actor: options.actor ?? '',
      segments: options.segments ?? [],
    }),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(body.message ?? '原文登记失败')
  return body
}

/** 读取风险记录的原文、选区定位与更正历史。 */
export async function getRiskSelections(id: number): Promise<SelectionDetail> {
  const response = await request(`/api/risk_label/${id}/selections`)
  if (!response.ok) throw new Error('原文与选区读取失败')
  return await response.json()
}

/** 按选区受理：confirm / dismiss / hold / relocate。 */
export async function runSelectionAction(
  id: number,
  segmentId: number,
  action: string,
  options: {
    reviewer?: string
    comment?: string
    relocation?: { start?: number; end?: number }
    segmentVersion?: number
  } = {},
): Promise<{ ok: boolean; message: string; entry?: EntryRow }> {
  const response = await request(`/api/risk_label/${id}/selections/${segmentId}/actions`, {
    method: 'POST',
    body: JSON.stringify({
      action,
      reviewer: options.reviewer ?? '',
      comment: options.comment ?? '',
      relocation: options.relocation,
      segment_version: options.segmentVersion,
    }),
  })
  return await response.json()
}

export async function getModelStatus(): Promise<{
  labels: string[]; builtin_samples: number; vote_pool: Record<string, unknown>[]
}> {
  const response = await request('/api/contract-ai/model-status')
  if (!response.ok) throw new Error('获取模型状态失败')
  return await response.json()
}

/** 合同风险评分 */
export async function computeContractRisk(
  contractId: number, clauses: string[],
): Promise<ContractRisk> {
  const response = await request(`/api/risk-label/compute/${contractId}`, {
    method: 'POST',
    body: JSON.stringify({ clauses }),
  })
  if (!response.ok) throw new Error('风险计算失败')
  return await response.json()
}

/** 条款模板匹配 */
export async function matchTemplate(clauseText: string): Promise<TemplateMatch> {
  const q = encodeURIComponent(clauseText)
  const response = await request(`/api/clause-dict/match?text=${q}`)
  if (!response.ok) throw new Error('模板匹配失败')
  return await response.json()
}