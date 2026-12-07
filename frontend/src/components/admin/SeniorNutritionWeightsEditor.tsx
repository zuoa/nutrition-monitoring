import { Settings } from 'lucide-react'
import { ASSESSMENT_STATUSES } from '@/lib/nutrition'
import { SENIOR_FIELDS, seniorWeightsForm, serializeSeniorWeights, type SeniorWeightsForm } from '@/lib/seniorNutrition'

type Props = {
  value: SeniorWeightsForm
  onChange: (value: SeniorWeightsForm) => void
  onSave: () => void
  saving: boolean
  dirty: boolean
}

export default function SeniorNutritionWeightsEditor({ value, onChange, onSave, saving, dirty }: Props) {
  let error = ''
  try {
    serializeSeniorWeights(value)
  } catch (issue) {
    error = issue instanceof Error ? issue.message : '请检查高中营养权重'
  }

  return <section className="rounded-xl border border-border bg-card p-5">
    <h2 className="mb-3 flex items-center gap-2 text-sm font-medium"><Settings className="h-4 w-4 text-muted-foreground" />高中营养报告计分权重</h2>
    <p className="text-xs leading-5 text-muted-foreground">六项满分合计 100 分。保存后，权重用于新生成或覆盖生成的高中报告。</p>
    <div className="mt-3 overflow-x-auto">
      <table className="w-full min-w-[32rem] text-sm">
        <thead><tr className="text-left text-xs text-muted-foreground">
          <th scope="col" className="px-2 py-2">营养素</th><th scope="col" className="px-2 py-2">权重</th>
          {ASSESSMENT_STATUSES.map(({ key, label }) => <th scope="col" key={key} className="px-2 py-2">{label}</th>)}
        </tr></thead>
        <tbody>{SENIOR_FIELDS.map(({ key, label, penalizeHigh }) => {
          const weight = Number(value[key])
          const low = Math.floor(weight / 4)
          const slight = weight - low
          const points = [low, slight, weight, penalizeHigh ? slight : weight, penalizeHigh ? low : weight]
          return <tr key={key} className="border-t border-border">
            <th scope="row" className="px-2 py-2 text-left font-medium">{label}</th>
            <td className="px-2 py-2">
              <input aria-label={`${label}权重`} type="number" min={4} max={100} step={1} inputMode="numeric"
                value={value[key]} disabled={saving} onChange={event => onChange({ ...value, [key]: event.target.value })}
                className="min-h-10 w-20 rounded-lg border border-border bg-background px-3 text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" />
            </td>
            {ASSESSMENT_STATUSES.map((status, index) => <td key={status.key} className="px-2 py-2 tabular-nums">
              {Number.isInteger(weight) && weight >= 4 && weight <= 100 && (key !== 'calcium' || index < 3) ? points[index] : '—'}
            </td>)}
          </tr>
        })}</tbody>
      </table>
    </div>
    {error && <p role="status" className="mt-2 text-xs text-destructive">{error}</p>}
    <div className="mt-4 flex flex-wrap gap-3">
      <button type="button" onClick={onSave} disabled={saving || !dirty || !!error}
        className="min-h-10 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50">
        {saving ? '保存中…' : dirty ? '保存业务规则' : '业务规则已保存'}
      </button>
      <button type="button" onClick={() => onChange(seniorWeightsForm())} disabled={saving}
        className="min-h-10 rounded-lg border border-border px-4 py-2 text-sm hover:bg-secondary disabled:opacity-50">恢复默认权重</button>
    </div>
  </section>
}
