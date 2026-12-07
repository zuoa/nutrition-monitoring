import { NUTRITION_LABELS } from './nutrition'

export const DEFAULT_SENIOR_WEIGHTS = {
  calories: 21, protein: 21, carbohydrate: 20, fat: 14, calcium: 14, fiber: 10,
}
type SeniorKey = keyof typeof DEFAULT_SENIOR_WEIGHTS
export type SeniorWeights = Record<SeniorKey, number>
export type SeniorWeightsForm = Record<SeniorKey, string>

export const SENIOR_FIELDS = (Object.keys(DEFAULT_SENIOR_WEIGHTS) as SeniorKey[]).map(key => ({
  key, label: NUTRITION_LABELS[key], penalizeHigh: ['calories', 'carbohydrate', 'fat'].includes(key),
}))

export function seniorWeightsForm(weights?: Partial<SeniorWeights>): SeniorWeightsForm {
  return Object.fromEntries(SENIOR_FIELDS.map(({ key }) => [
    key, String(weights?.[key] ?? DEFAULT_SENIOR_WEIGHTS[key]),
  ])) as SeniorWeightsForm
}

export function serializeSeniorWeights(value: SeniorWeightsForm): SeniorWeights {
  const weights = {} as SeniorWeights
  for (const { key, label } of SENIOR_FIELDS) {
    const weight = Number(value[key])
    if (!Number.isInteger(weight) || weight < 4 || weight > 100) {
      throw new Error(`${label}权重须为至少 4 分的整数`)
    }
    weights[key] = weight
  }
  if (Object.values(weights).reduce((sum, weight) => sum + weight, 0) !== 100) {
    throw new Error('高中营养报告六项权重合计须为 100 分')
  }
  return weights
}
