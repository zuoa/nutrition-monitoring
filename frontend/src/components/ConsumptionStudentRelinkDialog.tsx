import { useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { ArrowRight, RefreshCw, X } from 'lucide-react'
import { client } from '@/api/client'
import { fieldClassName, primaryButtonClassName, secondaryButtonClassName } from '@/components/students/AdminDialogShell'

const api = '/v1/consumption/student-relink'

type Scope = { date_from: string; date_to: string; enrollment_student_no: string }
type Entry = {
  id: number
  transaction_id: string
  transaction_time: string
  account_number: string
  previous_students: { id: number; name: string | null; student_no: string | null }[]
  target_student: { id: number; name: string; student_no: string }
}
type UnmatchedDiagnostics = {
  roster_with_enrollment_number: number
  coverage: { field: string; populated: number; enrollment_matches: number; current_matches: number }[]
  samples: { transaction_id: string; AccNum: string; AccountPerCode: string | null; CardCode: string | null }[]
}
type Preview = {
  summary: Record<'total' | 'fill' | 'conflict' | 'unmatched' | 'source_unverified' | 'unchanged', number>
  fill: Entry[]
  conflict: Entry[]
  unmatched_diagnostics?: UnmatchedDiagnostics
  timezone: string
  preview_token: string
}
type Job = {
  id: number
  date_from: string
  date_to: string
  status: 'pending' | 'success' | 'failed'
  filled: number
  moved: number
  logs_recomputed: number
  reports_refreshed: number
  error_message: string | null
}

const statusLabels: Record<Job['status'], string> = { pending: '刷新任务已提交', success: '刷新完成', failed: '刷新失败' }

function UnmatchedAccountDetails({ diagnostics, allUnmatched }: { diagnostics: UnmatchedDiagnostics; allUnmatched: boolean }) {
  return (
    <details open={allUnmatched} className="rounded-md border border-border p-3 text-sm">
      <summary className="cursor-pointer font-medium">核对未匹配的账号</summary>
      <div className="mt-3 space-y-3">
        <p className="text-xs text-muted-foreground">
          已填写入学学号的学生共 {diagnostics.roster_with_enrollment_number} 名。下表按本次预览的流水笔数统计，归属修正使用 AccNum 匹配入学学号。
        </p>
        <div className="overflow-auto rounded-md border border-border">
          <table className="data-table min-w-[460px]" aria-label="源字段与学生档案匹配情况">
            <thead><tr><th scope="col">原始字段</th><th scope="col">有值</th><th scope="col">匹配入学学号</th><th scope="col">匹配现学号</th></tr></thead>
            <tbody>{diagnostics.coverage.map(field => (
              <tr key={field.field}>
                <th scope="row" className="font-mono text-xs">{field.field}</th>
                <td>{field.populated}</td><td>{field.enrollment_matches}</td><td>{field.current_matches}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        <div className="overflow-auto rounded-md border border-border">
          <table className="data-table min-w-[460px]" aria-label="未匹配的原始账号样本">
            <thead><tr><th scope="col">样本流水</th><th scope="col">AccNum</th><th scope="col">AccountPerCode / PerCode</th><th scope="col">CardCode</th></tr></thead>
            <tbody>{diagnostics.samples.map(sample => (
              <tr key={sample.transaction_id} className="font-mono text-xs">
                <td>{sample.transaction_id}</td><td>{sample.AccNum}</td><td>{sample.AccountPerCode ?? '—'}</td><td>{sample.CardCode ?? '—'}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </div>
    </details>
  )
}

export function ConsumptionStudentRelinkDialog({ onApplied }: { onApplied: () => void }) {
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState<Scope>({ date_from: '', date_to: '', enrollment_student_no: '' })
  const [preview, setPreview] = useState<Preview | null>(null)
  const [linkMissing, setLinkMissing] = useState(true)
  const [conflictIds, setConflictIds] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  const [jobs, setJobs] = useState<Job[]>([])
  const [jobId, setJobId] = useState<number | null>(null)
  const job = jobs.find(item => item.id === jobId)
  const pending = job?.status === 'pending'
  const count = (linkMissing ? preview?.summary.fill ?? 0 : 0) + conflictIds.length

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    client.get<{ data: Job[] }>(`${api}/jobs`, { signal: controller.signal }).then(({ data }) => {
      setJobs(data.data)
      setJobId(current => data.data.some(item => item.id === current) ? current : data.data[0]?.id ?? null)
    }).catch(() => { /* The API interceptor reports errors. */ })
    return () => controller.abort()
  }, [open])

  useEffect(() => {
    if (!open || !pending || jobId === null) return
    const controller = new AbortController()
    const tick = async () => {
      try {
        const { data } = await client.get<{ data: Job }>(`${api}/jobs/${jobId}`, {
          signal: controller.signal, headers: { 'X-Silent-Error': '1' },
        })
        setJobs(current => current.map(item => item.id === jobId ? data.data : item))
      } catch { /* A later poll can recover from a transient error. */ }
    }
    const timer = window.setInterval(() => void tick(), 2500)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [open, pending, jobId])

  const changeScope = (field: keyof Scope, value: string) => {
    setScope(current => ({ ...current, [field]: value }))
    setPreview(null)
    setConflictIds([])
  }

  const runPreview = async () => {
    setBusy(true)
    setPreview(null)
    setConflictIds([])
    try {
      const { data } = await client.post<{ data: Preview }>(`${api}/preview`, scope)
      setPreview(data.data)
      setLinkMissing(true)
    } catch { /* The API interceptor reports errors. */ } finally { setBusy(false) }
  }

  const updateJob = (next: Job) => {
    setJobs(current => [next, ...current.filter(item => item.id !== next.id)].slice(0, 10))
    setJobId(next.id)
  }

  const apply = async () => {
    if (!preview || count === 0 || busy) return
    if (!window.confirm(`确认更新 ${count} 条流水的学生归属？不会修改配图或人工确认状态。`)) return
    setBusy(true)
    try {
      const { data } = await client.post<{ data: Job }>(`${api}/apply`, {
        ...scope, preview_token: preview.preview_token, link_missing: linkMissing, conflict_ids: conflictIds,
      })
      updateJob(data.data)
      setPreview(null)
      setConflictIds([])
      onApplied()
    } catch { setPreview(null); setConflictIds([]) } finally { setBusy(false) }
  }

  const retry = async () => {
    if (!job || busy) return
    setBusy(true)
    try {
      const { data } = await client.post<{ data: Job }>(`${api}/jobs/${job.id}/retry`)
      updateJob(data.data)
    } catch { /* The API interceptor reports errors. */ } finally { setBusy(false) }
  }

  const table = (entries: Entry[], conflict: boolean) => (
    <div className="max-h-72 overflow-auto rounded-md border border-border">
      <table className="data-table min-w-[570px]">
        <thead><tr>{conflict && <th scope="col">确认</th>}<th scope="col">流水</th><th scope="col">食堂账号</th><th scope="col">学生归属：当前 → 建议</th></tr></thead>
        <tbody>{entries.map(entry => (
          <tr key={entry.id}>
            {conflict && <td><input type="checkbox" checked={conflictIds.includes(entry.id)} disabled={busy}
              aria-label={`确认更正流水 ${entry.transaction_id}`} onChange={event => {
                const checked = event.target.checked
                setConflictIds(current => checked ? [...current, entry.id] : current.filter(id => id !== entry.id))
              }} /></td>}
            <td><span className="block font-mono text-xs">{entry.transaction_id}</span><span className="text-xs text-muted-foreground">{entry.transaction_time.slice(0, 19).replace('T', ' ')}</span></td>
            <td className="font-mono text-xs">{entry.account_number}</td>
            <td><div className="flex items-center gap-2 text-sm">
              <span className="text-muted-foreground">
                {entry.previous_students.map(person => person.student_no ? `${person.name}（${person.student_no}）` : person.name || `学生 #${person.id}`).join('、') || '未关联'}
              </span>
              <ArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="font-medium">{entry.target_student.name} <span className="font-mono text-xs text-muted-foreground">{entry.target_student.student_no}</span></span>
            </div></td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  )

  return (
    <Dialog.Root open={open} onOpenChange={value => { if (!busy) setOpen(value) }}>
      <Dialog.Trigger asChild>
        <button type="button" className={`${secondaryButtonClassName} gap-1.5 whitespace-nowrap px-3`}><RefreshCw className="h-4 w-4" />修正历史学生归属</button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-slate-950/55 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[92vh] w-[calc(100%-1.5rem)] max-w-4xl -translate-x-1/2 -translate-y-1/2 overflow-auto rounded-xl border border-border bg-card text-card-foreground shadow-2xl">
          <header className="flex items-start justify-between gap-3 border-b border-border px-5 py-4">
            <div><Dialog.Title className="font-semibold">修正历史学生归属</Dialog.Title><Dialog.Description className="mt-1 text-xs text-muted-foreground">只核对一卡通同步流水：按原始 AccNum 匹配学生入学学号，不重新配图。</Dialog.Description></div>
            <Dialog.Close disabled={busy} className="rounded-md p-1.5 text-muted-foreground hover:bg-secondary" aria-label="关闭"><X className="h-4 w-4" /></Dialog.Close>
          </header>
          <div className="space-y-5 p-5">
            <form onSubmit={event => { event.preventDefault(); void runPreview() }} className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
              <label className="text-xs">开始日期<input required type="date" disabled={busy} className={`${fieldClassName} mt-1`} value={scope.date_from} onChange={e => changeScope('date_from', e.target.value)} /></label>
              <label className="text-xs">结束日期<input required type="date" min={scope.date_from || undefined} disabled={busy} className={`${fieldClassName} mt-1`} value={scope.date_to} onChange={e => changeScope('date_to', e.target.value)} /></label>
              <label className="text-xs">入学学号（可选）<input type="text" maxLength={64} disabled={busy} className={`${fieldClassName} mt-1`} placeholder="可先核对一名学生" value={scope.enrollment_student_no} onChange={e => changeScope('enrollment_student_no', e.target.value)} /></label>
              <button type="submit" disabled={busy} className={primaryButtonClassName}>预览归属</button>
            </form>
            {preview && <div className="space-y-4">
              <p className="text-sm leading-6 text-muted-foreground" role="status">
                共 {preview.summary.total} 笔（{preview.timezone}）：可补关联 {preview.summary.fill}，归属冲突 {preview.summary.conflict}，已正确 {preview.summary.unchanged}，
                未找到学生 {preview.summary.unmatched}，缺少可用的原始 AccNum {preview.summary.source_unverified}。
              </p>
              {preview.unmatched_diagnostics && <UnmatchedAccountDetails
                diagnostics={preview.unmatched_diagnostics}
                allUnmatched={preview.summary.unmatched === preview.summary.total}
              />}
              {preview.fill.length > 0 && <section className="space-y-2">
                <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={linkMissing} disabled={busy} onChange={e => setLinkMissing(e.target.checked)} />补全 {preview.summary.fill} 笔缺失的学生归属</label>
                {preview.fill.length < preview.summary.fill && <p className="text-xs text-muted-foreground">仅展示前 {preview.fill.length} 笔，勾选后补全全部 {preview.summary.fill} 笔。</p>}
                {table(preview.fill, false)}
              </section>}
              {preview.conflict.length > 0 && <section className="space-y-2">
                <h3 className="text-sm font-semibold">归属冲突：逐笔勾选才会改绑</h3>
                {preview.conflict.length < preview.summary.conflict && <p className="text-xs text-muted-foreground">只可确认表中的 {preview.conflict.length} 笔，其余请缩小范围后再处理。</p>}
                {table(preview.conflict, true)}
              </section>}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
                <p className="text-xs text-muted-foreground">保留原始流水和已有配图，写入后刷新受影响的营养日志和个人周报／月报。</p>
                <button type="button" disabled={busy || !count} className={primaryButtonClassName} onClick={() => void apply()}>确认更新 {count} 笔</button>
              </div>
            </div>}
            {job && <section aria-live="polite" className="space-y-2 border-t border-border pt-4 text-sm">
              <label className="flex flex-wrap items-center gap-2 font-medium">最近的归属修正
                <select className="max-w-full rounded-md border border-border bg-background px-2 py-1 text-xs" value={job.id} onChange={e => setJobId(Number(e.target.value))}>
                  {jobs.map(item => <option key={item.id} value={item.id}>#{item.id} · {item.date_from} 至 {item.date_to}</option>)}
                </select>
              </label>
              <p className="text-muted-foreground">已补关联 {job.filled}，已改绑 {job.moved}。{statusLabels[job.status]}：营养日志 {job.logs_recomputed}，个人报告 {job.reports_refreshed}。</p>
              {job.status === 'failed' && <div className="flex flex-wrap items-center gap-3"><p className="text-destructive">{job.error_message}</p><button type="button" disabled={busy} className={secondaryButtonClassName} onClick={() => void retry()}>重试刷新</button></div>}
            </section>}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
