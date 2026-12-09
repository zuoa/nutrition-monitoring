import axios, { AxiosError } from 'axios'
import toast from 'react-hot-toast'
import type { ReportExportPeriod, ReportExportTask, ReportFormat, ReportGenerationTask } from '@/types'

const BASE = '/api'
const DEFAULT_REQUEST_TIMEOUT_MS = 30000
const LONG_RUNNING_REQUEST_TIMEOUT_MS = 300000
export type ManagedModelType = 'embedding' | 'reranker' | 'siglip2' | 'dinov3'

export const client = axios.create({
  baseURL: BASE,
  timeout: DEFAULT_REQUEST_TIMEOUT_MS,
  headers: { 'Content-Type': 'application/json' },
})

// Attach token
client.interceptors.request.use((config) => {
  const token = localStorage.getItem('auth_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

// Handle errors globally
client.interceptors.response.use(
  (res) => res,
  async (err: AxiosError<{ message?: string }>) => {
    if (axios.isCancel(err)) return Promise.reject(err)
    if (err.response?.data instanceof Blob && err.response.data.type.includes('json')) {
      try { err.response.data = JSON.parse(await err.response.data.text()) } catch { /* Keep the original error. */ }
    }
    const msg = err.response?.data?.message || err.message || '请求失败'
    const silentErrorHeader = err.config?.headers && (
      typeof err.config.headers.get === 'function'
        ? err.config.headers.get('X-Silent-Error')
        : (err.config.headers as Record<string, unknown>)['X-Silent-Error']
    )
    const suppressToast = String(silentErrorHeader || '').toLowerCase() === '1'
    if (err.response?.status === 401) {
      localStorage.removeItem('auth_token')
      localStorage.removeItem('auth_user')
      window.location.href = '/login'
    } else if (err.response?.status !== 404 && !suppressToast) {
      toast.error(msg)
    }
    return Promise.reject(err)
  },
)

// ─── Auth ─────────────────────────────────────────────────────────────────────
export const authApi = {
  getCaptcha: () => client.get<any>('/auth/captcha'),
  login: (data: { username: string; password: string; captcha_id: string; captcha_code: string }) =>
    client.post<any>('/auth/login', data),
  getDingTalkConfig: () => client.get<any>('/auth/dingtalk-config', {
    headers: { 'X-Silent-Error': '1' },
  }),
  loginDingTalk: (authCode: string) =>
    client.post<any>('/auth/dingtalk-login', { authCode }),
  me: () => client.get<any>('/auth/me'),
  refresh: () => client.post<any>('/auth/refresh'),
}

// ─── Dishes ───────────────────────────────────────────────────────────────────
export const dishApi = {
  task: (id: number) => client.get<any>(`/v1/dishes/tasks/${id}`),
  metadata: () => client.get<any>('/v1/dishes/metadata'),
  list: (params?: Record<string, any>) =>
    client.get<any>('/v1/dishes/', { params }),
  get: (id: number, embeddingPipeline?: 'qwen' | 'visual') => client.get<any>(`/v1/dishes/${id}`, {
    params: embeddingPipeline ? { embedding_pipeline: embeddingPipeline } : undefined,
  }),
  create: (data: Record<string, any>) => client.post<any>('/v1/dishes/', data),
  update: (id: number, data: Record<string, any>) =>
    client.put<any>(`/v1/dishes/${id}`, data),
  delete: (id: number) => client.delete<any>(`/v1/dishes/${id}`),
  categories: () => client.get<any>('/v1/dishes/categories'),
  analyzePreview: (dish_name: string, weight: number, ingredients?: string) =>
    client.post<any>('/v1/dishes/analyze-nutrition-preview', { dish_name, weight, ingredients }),
  analyze: (id: number, weight: number) =>
    client.post<any>(`/v1/dishes/${id}/analyze-nutrition`, { weight }),
  downloadTemplate: () =>
    client.get('/v1/dishes/import-template', { responseType: 'blob' }),
  export: () => client.get('/v1/dishes/export', { responseType: 'blob' }),
  import: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return client.post<any>('/v1/dishes/import', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  importZip: (file: File, onProgress?: (percent: number) => void) => {
    const fd = new FormData()
    fd.append('file', file)
    return client.post<any>('/v1/dishes/import-zip', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
      onUploadProgress: (e) => {
        if (onProgress && e.total) {
          onProgress(Math.min(100, Math.round((e.loaded / e.total) * 100)))
        }
      },
    })
  },
  generateDescription: (file: File, dishName?: string) => {
    const fd = new FormData()
    fd.append('image', file)
    if (dishName) fd.append('dish_name', dishName)
    return client.post<any>('/v1/dishes/generate-description', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  uploadImages: (id: number, files: File[]) => {
    const fd = new FormData()
    files.forEach(file => fd.append('images', file))
    return client.post<any>(`/v1/dishes/${id}/images`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  updateImage: (imageId: number, file: File) => {
    const fd = new FormData()
    fd.append('image', file)
    return client.put<any>(`/v1/dishes/images/${imageId}`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  deleteImage: (imageId: number) =>
    client.delete<any>(`/v1/dishes/images/${imageId}`),
  rebuildSampleEmbeddings: (pipeline?: 'qwen' | 'visual') =>
    client.post<any>('/v1/dishes/rebuild-sample-embeddings', pipeline ? { pipeline } : {}),
  analyzeConfusion: (pipeline?: 'qwen' | 'visual') =>
    client.post<any>('/v1/dishes/confusion-analysis', pipeline ? { pipeline } : {}, {
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
      headers: { 'X-Silent-Error': '1' },
    }),
  exportConfusionPdf: (report: unknown) =>
    client.post('/v1/dishes/confusion-analysis/pdf', { report }, {
      responseType: 'blob',
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
      headers: { 'X-Silent-Error': '1' },
    }),
  batchAnalyze: (overwrite = false) =>
    client.post<any>('/v1/dishes/batch-analyze-nutrition', { overwrite }),
}

// ─── Menus ────────────────────────────────────────────────────────────────────
export const menuApi = {
  get: (date: string) => client.get<any>(`/v1/menus/${date}`),
  upsert: (date: string, data: { meal_dish_ids: Record<string, number[]> }) =>
    client.put<any>(`/v1/menus/${date}`, data),
  list: (start: string, end: string) =>
    client.get<any>('/v1/menus/', { params: { start, end } }),
}

// ─── Analysis ─────────────────────────────────────────────────────────────────
export const analysisApi = {
  tasks: (params?: Record<string, any>) =>
    client.get<any>('/v1/analysis/tasks', { params }),
  task: (id: number) =>
    client.get<any>(`/v1/analysis/tasks/${id}`),
  retryTask: (id: number) =>
    client.post<any>(`/v1/analysis/tasks/${id}/retry`),
  cancelTask: (id: number) =>
    client.post<any>(`/v1/analysis/tasks/${id}/cancel`),
  triggerAnalysis: (date?: string, force?: boolean) =>
    client.post<any>('/v1/analysis/tasks/trigger', { date, force }),
  uploadVideo: (file: File, videoStartTime: string, channelId?: string) => {
    const fd = new FormData()
    fd.append('video_file', file)
    fd.append('video_start_time', videoStartTime)
    if (channelId) fd.append('channel_id', channelId)
    return client.post<any>('/v1/analysis/upload-video', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    })
  },
  images: (params?: Record<string, any>) =>
    client.get<any>('/v1/analysis/images', { params }),
  getImage: (id: number) => client.get<any>(`/v1/analysis/images/${id}`),
  deleteImage: (id: number) =>
    client.delete<any>(`/v1/analysis/images/${id}`),
  deleteImages: (imageIds: number[]) =>
    client.delete<any>('/v1/analysis/images', { data: { image_ids: imageIds } }),
  recognizeImage: (id: number) =>
    client.post<any>(`/v1/analysis/images/${id}/recognize`),
  matchImage: (id: number) =>
    client.post<any>(`/v1/analysis/images/${id}/match`),
  rerunRecognition: (date: string) =>
    client.post<any>('/v1/analysis/tasks/rerun-recognition', { date }),
  describeImage: (id: number) =>
    client.post<any>(`/v1/analysis/images/${id}/describe`),
  annotateImage: (
    id: number,
    data: {
      dish_id: number
      bbox: { x1: number; y1: number; x2: number; y2: number }
    },
  ) => client.post<any>(`/v1/analysis/images/${id}/annotations`, data),
  proposeImageRegions: (id: number, data?: { prompt?: string }) =>
    client.post<any>(`/v1/analysis/images/${id}/region-proposals`, data || {}),
  regions: (params?: Record<string, any>) =>
    client.get<any>('/v1/analysis/regions', { params }),
  bindRegion: (id: number, dish_id?: number) =>
    client.post<any>(`/v1/analysis/regions/${id}/bind`, dish_id ? { dish_id } : {}),
  ignoreRegion: (id: number) =>
    client.post<any>(`/v1/analysis/regions/${id}/ignore`, {}),
  batchBindRegions: (region_ids: number[]) =>
    client.post<any>('/v1/analysis/regions/batch-bind', { region_ids }),
  reviewImage: (id: number, dish_ids: number[]) =>
    client.put<any>(`/v1/analysis/images/${id}/review`, { dish_ids }),
  pipeline: (data: Record<string, any>) =>
    client.post<any>('/v1/analysis/pipeline', data, { timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS }),
  pipelineUpload: (file: File, data: Record<string, any>) => {
    const fd = new FormData()
    fd.append('image_file', file)
    Object.entries(data).forEach(([key, value]) => {
      if (value === undefined || value === null) return
      fd.append(key, typeof value === 'string' ? value : JSON.stringify(value))
    })
    return client.post<any>('/v1/analysis/pipeline', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    })
  },
  summary: (params?: string | { date?: string; start_date?: string; end_date?: string }) =>
    client.get<any>('/v1/analysis/summary', {
      params: typeof params === 'string' ? { date: params } : params,
    }),
}

// ─── Consumption ──────────────────────────────────────────────────────────────
export type ConsumptionImportMapping = Partial<Record<
  'student_id' | 'enrollment_student_no' | 'student_name' | 'transaction_time' | 'amount' | 'transaction_id' | 'channel_id',
  string
>>

export interface ConsumptionRawField {
  column: string
  value: string | null
}

export const consumptionApi = {
  importSettings: () =>
    client.get<any>('/v1/consumption/import-settings'),
  updateImportSettings: (data: { allowed_locations: string[] }) =>
    client.put<any>('/v1/consumption/import-settings', data),
  downloadTemplate: () =>
    client.get('/v1/consumption/import-template', { responseType: 'blob' }),
  preview: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return client.post<any>('/v1/consumption/preview', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  import: (file: File, fieldMapping?: ConsumptionImportMapping) => {
    const fd = new FormData()
    fd.append('file', file)
    if (fieldMapping) fd.append('field_mapping', JSON.stringify(fieldMapping))
    return client.post<any>('/v1/consumption/import', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  records: (params?: Record<string, any>) =>
    client.get<any>('/v1/consumption/records', { params }),
  record: (id: number) =>
    client.get<any>(`/v1/consumption/records/${id}`),
  recordRaw: (id: number, signal?: AbortSignal) =>
    client.get<{ data: { fields: ConsumptionRawField[] } }>(`/v1/consumption/records/${id}/raw`, {
      signal,
      headers: { 'X-Silent-Error': '1' },
    }),
  recordBatches: (params?: Record<string, any>) =>
    client.get<any>('/v1/consumption/records/batches', { params }),
  deleteRecord: (id: number) =>
    client.delete<any>(`/v1/consumption/records/${id}`),
  deleteBatch: (batchId: string) =>
    client.delete<any>(`/v1/consumption/records/batches/${encodeURIComponent(batchId)}`),
  matches: (params?: Record<string, any>) =>
    client.get<any>('/v1/consumption/matches', { params }),
  matchChannels: () =>
    client.get<any>('/v1/consumption/matches/channels'),
  match: (id: number) =>
    client.get<any>(`/v1/consumption/matches/${id}`),
  unmatchedImages: (params?: Record<string, any>) =>
    client.get<any>('/v1/consumption/matches/unmatched-images', { params }),
  confirmMatch: (id: number, image_id?: number) =>
    client.put<any>(`/v1/consumption/matches/${id}/confirm`, { image_id }),
  rematch: (date?: string) =>
    client.post<any>('/v1/consumption/matches/rematch', { date }),
  dbSyncStatus: () =>
    client.get<any>('/v1/consumption/db-sync/status'),
  dbSyncTrigger: () =>
    client.post<any>('/v1/consumption/db-sync/trigger'),
  dbSyncTimeOffsetHistory: (hours?: number) =>
    client.get<any>('/v1/consumption/db-sync/time-offset-history', { params: hours ? { hours } : undefined }),
  getDbSyncConfig: () =>
    client.get<any>('/v1/consumption/db-sync/config'),
  updateDbSyncConfig: (data: Record<string, any>) =>
    client.put<any>('/v1/consumption/db-sync/config', data),
  testDbSync: (data?: Record<string, any>) =>
    client.post<any>('/v1/consumption/db-sync/test', data),
}

export type StudentRecordExportDates = { date_from: string; date_to: string }

export const studentRecordExportApi = {
  defaults: (signal: AbortSignal) => client.get<{ data: StudentRecordExportDates & { timezone: string } }>(
    '/v1/student-record-exports/defaults', { signal, headers: { 'X-Silent-Error': '1' } },
  ),
  download: (data: StudentRecordExportDates & { student_no: string }) => client.post<Blob>(
    '/v1/student-record-exports/download', data,
    { responseType: 'blob', timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS, headers: { 'X-Silent-Error': '1' } },
  ),
}

// ─── Reports ──────────────────────────────────────────────────────────────────
export const reportApi = {
  downloadPng: (id: number, format: ReportFormat = 'detailed') => client.get<Blob>(`/v1/reports/${id}/export.png`, { params: { format }, responseType: 'blob', timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS }),
  exportPeriods: (classId: number, type = 'personal_weekly') => client.get<{ data: ReportExportPeriod[] }>(`/v1/reports/class/${classId}/export-periods`, { params: { type } }),
  exportClass: (classId: number, period: ReportExportPeriod, type = 'personal_weekly', format: ReportFormat = 'detailed') =>
    client.post<{ data: ReportExportTask }>(`/v1/reports/class/${classId}/exports`, { ...period, type, format }),
  exportTask: (taskId: number) => client.get<{ data: ReportExportTask }>(`/v1/reports/exports/${taskId}`),
  downloadClass: (taskId: number) => client.get<Blob>(`/v1/reports/exports/${taskId}/download`, { responseType: 'blob', timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS }),
  studentLatest: (studentId: number, params?: { type: string; period?: string }) =>
    client.get<any>(`/v1/reports/student/${studentId}/latest`, { params }),
  studentReports: (studentId: number, params?: Record<string, any>) =>
    client.get<any>(`/v1/reports/student/${studentId}`, { params }),
  classReports: (classId: string, params?: Record<string, any>) =>
    client.get<any>(`/v1/reports/class/${classId}`, { params }),
  groupLatest: (scopeType: 'class' | 'grade' | 'campus', scopeId: number, params?: { type: string; period?: string }) =>
    client.get<any>(`/v1/reports/${scopeType}/${scopeId}/latest`, { params }),
  get: (id: number) => client.get<any>(`/v1/reports/${id}`),
  push: (id: number) => client.post<any>(`/v1/reports/${id}/push`),
  refreshWeekly: (id: number) => client.post<{ data: ReportGenerationTask }>(`/v1/reports/${id}/refresh`),
  generate: (type: string, period_start: string, period_end: string, overwrite: boolean) =>
    client.post<{ data: ReportGenerationTask }>('/v1/reports/generate', { type, period_start, period_end, overwrite }),
  generationTasks: () => client.get<{ data: ReportGenerationTask[] }>('/v1/reports/generation-tasks', { headers: { 'X-Silent-Error': '1' } }),
  alerts: () => client.get<any>('/v1/reports/alerts'),
}

// ─── Admin ────────────────────────────────────────────────────────────────────
export const adminApi = {
  createUser: (data: Record<string, unknown>) => client.post<any>('/v1/admin/users', data),
  users: (params?: Record<string, any>) =>
    client.get<any>('/v1/admin/users', { params }),
  departments: (params?: Record<string, any>) =>
    client.get<any>('/v1/admin/departments', { params }),
  updateUser: (id: number, data: Record<string, any>) =>
    client.put<any>(`/v1/admin/users/${id}`, data),
  deleteUser: (id: number) =>
    client.delete<any>(`/v1/admin/users/${id}`),
  students: (params?: Record<string, any>) =>
    client.get<any>('/v1/admin/students', { params }),
  config: () => client.get<any>('/v1/admin/config'),
  reportAdviceTemplate: () => client.get<Blob>('/v1/admin/report-advice/import-template', { responseType: 'blob' }),
  previewReportAdvice: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return client.post<any>('/v1/admin/report-advice/import-preview', form, { headers: { 'Content-Type': 'multipart/form-data' } })
  },
  updateConfig: (data: Record<string, any>) => client.put<any>('/v1/admin/config', data),
  testMenuReminderWebhook: () => client.post<any>('/v1/admin/config/menu-reminder-webhook/test'),
  testSystemRuntimeWebhook: () => client.post<any>('/v1/admin/config/system-runtime-webhook/test'),
  listVideoSources: () => client.get<any>('/v1/admin/video-sources'),
  getVideoSource: (id: number) => client.get<any>(`/v1/admin/video-sources/${id}`),
  createVideoSource: (data: Record<string, any>) => client.post<any>('/v1/admin/video-sources', data),
  discoverHikvisionVideoSource: (data: Record<string, any>) => client.post<any>('/v1/admin/video-sources/hikvision/discover', data),
  discoverNvrVideoSource: (data: Record<string, any>) => client.post<any>('/v1/admin/video-sources/nvr/discover', data),
  updateVideoSource: (id: number, data: Record<string, any>) => client.put<any>(`/v1/admin/video-sources/${id}`, data),
  activateVideoSource: (id: number) => client.post<any>(`/v1/admin/video-sources/${id}/activate`, {}),
  validateVideoSource: (id: number) => client.post<any>(`/v1/admin/video-sources/${id}/validate`, {}),
  listVideoSourceChannels: (id: number) => client.get<any>(`/v1/admin/video-sources/${id}/channels`),
  listVideoChannelBindingSuggestions: (params?: { days?: number }) =>
    client.get<any>('/v1/admin/video-channel-binding-suggestions', { params }),
  captureVideoSourceChannelSnapshot: (id: number, channelId: string) =>
    client.post<any>(`/v1/admin/video-sources/${id}/channels/${encodeURIComponent(channelId)}/snapshot`, {}),
  getVideoSourceChannelPluginPreviewConfig: (id: number, channelId: string) =>
    client.get<any>(`/v1/admin/video-sources/${id}/channels/${encodeURIComponent(channelId)}/plugin-preview-config`),
  updateVideoSourceChannelRoi: (
    id: number,
    channelId: string,
    data: { roi_region: { x: number; y: number; w: number; h: number } | null; image_width?: number; image_height?: number },
  ) => client.put<any>(`/v1/admin/video-sources/${id}/channels/${encodeURIComponent(channelId)}/roi`, data),
  updateVideoSourceChannelLocationAlias: (
    id: number,
    channelId: string,
    data: { location_alias: string },
  ) => client.put<any>(`/v1/admin/video-sources/${id}/channels/${encodeURIComponent(channelId)}/location-alias`, data),
  deleteVideoSource: (id: number) => client.delete<any>(`/v1/admin/video-sources/${id}`),
  downloadLocalModel: (modelType: ManagedModelType, variant?: '2B' | '8B', opts?: { force?: boolean }) =>
    client.post<any>(`/v1/admin/config/local-models/${modelType}/download`, {
      ...(variant ? { variant } : {}),
      ...(opts?.force ? { force: true } : {}),
    }),
  activateLocalModel: (modelType: ManagedModelType, variant?: '2B' | '8B') =>
    client.post<any>(`/v1/admin/config/local-models/${modelType}/activate`, variant ? { variant } : {}),
  activateRetrievalPipeline: (pipeline: 'qwen' | 'visual') =>
    client.post<any>('/v1/admin/config/retrieval-pipeline', { pipeline }),
  vlTest: (file: File, data: { userPrompt: string; systemPrompt?: string; temperature?: number }) => {
    const fd = new FormData()
    fd.append('image', file)
    fd.append('user_prompt', data.userPrompt)
    if (data.systemPrompt) fd.append('system_prompt', data.systemPrompt)
    if (typeof data.temperature === 'number') fd.append('temperature', String(data.temperature))
    return client.post<any>('/v1/admin/vl-test', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    })
  },
  localEmbeddingTest: (file: File, data?: { candidateDishIds?: number[] }) => {
    const fd = new FormData()
    fd.append('image', file)
    if (data?.candidateDishIds?.length) {
      fd.append('candidate_dish_ids', JSON.stringify(data.candidateDishIds))
    }
    return client.post<any>('/v1/admin/local-embedding-test', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    })
  },
  uploadYoloModel: (file: File) => {
    const fd = new FormData()
    fd.append('model_file', file)
    return client.post<any>('/v1/admin/config/yolo-model', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    })
  },
}

// ─── Sync ─────────────────────────────────────────────────────────────────────
export const syncApi = {
  status: () => client.get<any>('/v1/sync/dingtalk/status'),
  trigger: () => client.post<any>('/v1/sync/dingtalk/trigger'),
  importStudents: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return client.post<any>('/v1/sync/students/import', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
}

// ─── 学生与组织（students module）─────────────────────────────────────────────
export const orgApi = {
  schools: () => client.get<any>('/v1/org/schools'),
  tree: (includeArchived = false) => client.get<any>('/v1/org/tree', { params: includeArchived ? { include_archived: true } : undefined }),
  classStudents: (classId: number, params?: Record<string, any>) =>
    client.get<any>(`/v1/org/classes/${classId}/students`, { params }),
  create: (kind: string, data: Record<string, any>) => client.post<any>(`/v1/org/${kind}`, data),
  update: (kind: string, id: number, data: Record<string, any>) => client.put<any>(`/v1/org/${kind}/${id}`, data),
  deletePreview: (kind: string, id: number) => client.get<{ data: { node_count: number; student_count: number } }>(`/v1/org/${kind}/${id}/delete-preview`),
  delete: (kind: string, id: number, data: { expected_node_count: number; expected_student_count: number; delete_students: boolean }) =>
    client.delete(`/v1/org/${kind}/${id}`, { data }),
  archive: (kind: string, id: number) => client.post<any>(`/v1/org/${kind}/${id}/archive`),
  restore: (kind: string, id: number) => client.post<any>(`/v1/org/${kind}/${id}/restore`),
  previewPromotion: (data: Record<string, any>) => client.post<any>('/v1/org/promotions/preview', data),
  applyPromotion: (data: Record<string, any>) => client.post<any>('/v1/org/promotions/apply', data),
}

export const studentApi = {
  list: (params?: Record<string, any>) =>
    client.get<any>('/v1/students/', { params }),
  syncMeasurements: () =>
    client.post<{ data: { matched: number; updated: number; unchanged: number } }>('/v1/students/sync-measurements', undefined, { timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS }),
  create: (data: Record<string, any>) => client.post<any>('/v1/students/', data),
  get: (id: number) => client.get<any>(`/v1/students/${id}`),
  update: (id: number, data: Record<string, any>) =>
    client.put<any>(`/v1/students/${id}`, data),
  delete: (id: number) => client.delete<any>(`/v1/students/${id}`),
  guardians: (id: number) => client.get<any>(`/v1/students/${id}/guardians`),
  createGuardian: (id: number, data: Record<string, any>) => client.post<any>(`/v1/students/${id}/guardians`, data),
  updateGuardian: (studentId: number, guardianId: number, data: Record<string, any>) =>
    client.put<any>(`/v1/students/${studentId}/guardians/${guardianId}`, data),
  deleteGuardian: (studentId: number, guardianId: number) =>
    client.delete<any>(`/v1/students/${studentId}/guardians/${guardianId}`),
  importTemplate: () => client.get('/v1/students/import-template', { responseType: 'blob' }),
  previewImport: (file: File, removeMissing = false) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('remove_missing', String(removeMissing))
    return client.post<any>('/v1/students/import/preview', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
  },
  applyImport: (file: File, removeMissing = false, previewToken?: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('remove_missing', String(removeMissing))
    if (previewToken) fd.append('preview_token', previewToken)
    return client.post<any>('/v1/students/import/apply', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
  },
}

export const studentSyncApi = {
  trigger: () => client.post<any>('/v1/students/sync/trigger'),
  status: () => client.get<any>('/v1/students/sync/status'),
  webhook: (data: Record<string, any>) => client.post<any>('/v1/students/sync/webhook', data),
}

// ─── Demo ─────────────────────────────────────────────────────────────────────
export const demoApi = {
  cameras: () => client.get<any>('/v1/demo/cameras'),
  capture: (data: { channel_id?: string; host?: string; port?: number; username?: string; password?: string }) =>
    client.post<any>('/v1/demo/capture', data),
  analyze: (imageBase64: string) =>
    client.post<any>('/v1/demo/analyze', { image_base64: imageBase64 }),
  quickAnalyze: (
    imageBase64: string,
    options?: {
      include_follow_up_questions?: boolean
      silentErrors?: boolean
    },
  ) => client.post<any>(
    '/v1/demo/quick-analyze',
    {
      image_base64: imageBase64,
      ...(typeof options?.include_follow_up_questions === 'boolean'
        ? { include_follow_up_questions: options.include_follow_up_questions }
        : {}),
    },
    options?.silentErrors
      ? { headers: { 'X-Silent-Error': '1' }, timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS }
      : { timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS },
  ),
  chat: (data: {
    message: string
    history?: Array<{ role: 'assistant' | 'user'; content: string }>
    analysis_result?: Record<string, any> | null
  }) => client.post<any>('/v1/demo/chat', data),
}

export interface SportRecord {
  id: number
  school_id: string
  product_type: number
  sport_type: number
  mode: number
  person_id: string
  student_name: string | null
  sport_name: string | null
  product_name: string | null
  start_time: number
  score: number
  score_unit: string | null
  all_time: number | null
  video_file_id: string | null
  face_file_id: string | null
  received_at: string
}

/** Full record including the vendor raw_result payload (detail endpoint only). */
export interface SportRecordDetail extends SportRecord {
  raw_result: Record<string, unknown> | null
}

export interface SportsMeta {
  sports: Array<{ id: number; name: string }>
  products: Array<{ id: number; name: string }>
  modes: Array<{ id: number; name: string }>
}

export type SportsStudentNumberType = 'student_no' | 'enrollment_student_no'

export const sportsApi = {
  config: () => client.get<{ data: { school_ids: string[]; check_string_configured: boolean; student_number_type: SportsStudentNumberType | null } }>('/v1/sports/config'),
  saveConfig: (data: { school_ids?: string[]; check_string?: string; student_number_type?: SportsStudentNumberType }) => client.put('/v1/sports/config', data),
  meta: () => client.get<{ data: SportsMeta }>('/v1/sports/meta'),
  records: (params: Record<string, string | number>, signal: AbortSignal) =>
    client.get<{ data: { items: SportRecord[]; total: number; total_pages: number } }>('/v1/sports/records', { params, signal }),
  record: (id: number, signal: AbortSignal) =>
    client.get<{ data: SportRecordDetail }>(`/v1/sports/records/${id}`, { signal }),
}
