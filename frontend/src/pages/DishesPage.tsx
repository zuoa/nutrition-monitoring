import { useAuth } from '@/contexts/AuthContext'
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import * as Tabs from '@radix-ui/react-tabs'
import * as Dialog from '@radix-ui/react-dialog'
import { Plus, Search, Edit2, Trash2, X, Sparkles, Download, Upload, FileArchive, ImagePlus, Wand2, RefreshCw, Images, Clock3, CheckCircle2, AlertTriangle, Inbox, Crop, Move, ZoomIn, ScanSearch, Camera, Utensils } from 'lucide-react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { dishApi } from '@/api/client'
import { DataPagination } from '@/components/ui/DataPagination'
import { DishConfusionReportDialog } from '@/components/dishes/DishConfusionReportDialog'
import { DishTagsEditor, suggestedDishTags } from '@/components/dishes/DishTagsEditor'
import { useUrlPage } from '@/hooks/useUrlPage'
import { useIsMobile } from '@/hooks/useIsMobile'
import { MobileDishEditor, type CanteenDishForm } from '@/components/canteen/MobileDishEditor'
import type { PhotoDraft } from '@/components/canteen/DishPhotoPicker'
import { fmtDate, cn, isLocalRecognitionMode, STRUCTURED_DESCRIPTION_FIELDS, STRUCTURED_DESCRIPTION_SECTION, buildStructuredDescription, emptyStructuredDescription, type StructuredDescriptionKey } from '@/lib/utils'
import { NUTRITION_FIELDS, NUTRITION_KEYS, emptyNutritionValues, type NutritionKey } from '@/lib/nutrition'
import type { Dish, DishCategory, DishConfusionReport, DishSampleImage, EmbeddingStatus, MealSlot, RetrievalPipeline } from '@/types'
import toast from 'react-hot-toast'

const CATEGORIES: DishCategory[] = ['主食', '荤菜', '素菜', '汤', '其他']
const CATEGORY_COLORS: Record<string, string> = {
  '主食': 'bg-amber-100 text-amber-700',
  '荤菜': 'bg-red-100 text-red-700',
  '素菜': 'bg-green-100 text-green-700',
  '汤': 'bg-blue-100 text-blue-700',
  '其他': 'bg-gray-100 text-gray-600',
}
const EMBEDDING_STATUS_LABELS: Record<string, string> = {
  pending: '待生成',
  processing: '生成中',
  ready: '已就绪',
  failed: '失败',
}
const EMBEDDING_STATUS_COLORS: Record<string, string> = {
  pending: 'bg-amber-100 text-amber-700',
  processing: 'bg-blue-100 text-blue-700',
  ready: 'bg-green-100 text-green-700',
  failed: 'bg-red-100 text-red-700',
  none: 'bg-gray-100 text-gray-600',
}
const DISH_EMBEDDING_STATUS_LABELS: Record<string, string> = {
  none: '无样图',
  pending: '待生成',
  processing: '生成中',
  ready: '已向量化',
  failed: '有失败',
}
const MAX_SAMPLE_IMAGES = 12
type SampleEmbeddingFilter = 'all' | 'with' | 'ready' | 'not_ready' | 'failed' | 'none'
const SAMPLE_EMBEDDING_FILTER_OPTIONS: Array<{ value: SampleEmbeddingFilter; label: string }> = [
  { value: 'all', label: '全部向量状态' },
  { value: 'with', label: '有样图' },
  { value: 'ready', label: '已向量化' },
  { value: 'not_ready', label: '未完成向量化' },
  { value: 'failed', label: '向量化失败' },
  { value: 'none', label: '无样图' },
]

const getEmbeddingStatus = (image: DishSampleImage, pipeline: RetrievalPipeline): EmbeddingStatus => (
  pipeline === 'visual'
    ? image.visual_embedding_status || 'pending'
    : image.embedding_status || 'pending'
)

const getEmbeddingUpdatedAt = (image: DishSampleImage, pipeline: RetrievalPipeline) => (
  pipeline === 'visual' ? image.visual_embedding_updated_at : image.embedding_updated_at
)

const getEmbeddingError = (image: DishSampleImage, pipeline: RetrievalPipeline) => (
  pipeline === 'visual' ? image.visual_error_message : image.error_message
)

type DishFormData = CanteenDishForm

type StructuredDescriptionForm = Record<StructuredDescriptionKey, string>
type StructuredDescriptionPayload = Partial<Record<StructuredDescriptionKey | 'main_ingredients' | 'confusable_with', string>>

type PendingSampleImage = PhotoDraft

interface GeneratedDescriptionItem {
  position: string
  description: string
  structuredDescription: StructuredDescriptionForm
  notes: string
}

interface SampleCropEditorState {
  kind: 'pending' | 'existing'
  targetId: string | number
  imageUrl: string
  filename: string
  zoom: number
  offsetX: number
  offsetY: number
  cropRect: {
    x: number
    y: number
    width: number
    height: number
  }
}

interface BatchAnalysisProgress {
  current: number
  total: number
  dishName: string
  status?: string
  statusText?: string
}

const EMPTY_FORM: DishFormData = {
  name: '', description: '', ingredients: '', price: '', category: '荤菜', weight: '100', meal_slots: [], resident_meal_slots: [],
  food_groups: [], cooking_method: '', vegetable_types: [],
  ...emptyNutritionValues(),
}
const EMPTY_STRUCTURED_DESCRIPTION: StructuredDescriptionForm = emptyStructuredDescription()
const SAMPLE_CROP_MIN_ZOOM = 1
const SAMPLE_CROP_MAX_ZOOM = 3
const SAMPLE_CROP_MIN_SIZE = 120

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max)

const buildInitialSampleCropRect = (frameEl: HTMLDivElement | null) => {
  const frameWidth = frameEl?.clientWidth || 720
  const frameHeight = frameEl?.clientHeight || 720
  const inset = Math.max(Math.min(frameWidth, frameHeight) * 0.12, 36)
  return {
    x: inset,
    y: inset,
    width: Math.max(frameWidth - inset * 2, SAMPLE_CROP_MIN_SIZE),
    height: Math.max(frameHeight - inset * 2, SAMPLE_CROP_MIN_SIZE),
  }
}

const clampSampleCropRect = (
  cropRect: { x: number; y: number; width: number; height: number },
  frameEl: HTMLDivElement | null,
) => {
  const frameWidth = frameEl?.clientWidth || 720
  const frameHeight = frameEl?.clientHeight || 720
  const width = clamp(cropRect.width, SAMPLE_CROP_MIN_SIZE, frameWidth)
  const height = clamp(cropRect.height, SAMPLE_CROP_MIN_SIZE, frameHeight)
  const x = clamp(cropRect.x, 0, frameWidth - width)
  const y = clamp(cropRect.y, 0, frameHeight - height)
  return { x, y, width, height }
}

const getSampleCropMetrics = (
  imageEl: HTMLImageElement,
  frameEl: HTMLDivElement,
  zoom: number,
) => {
  const frameWidth = frameEl.clientWidth
  const frameHeight = frameEl.clientHeight
  const naturalWidth = imageEl.naturalWidth
  const naturalHeight = imageEl.naturalHeight
  if (!frameWidth || !frameHeight || !naturalWidth || !naturalHeight) return null

  const coverScale = Math.max(frameWidth / naturalWidth, frameHeight / naturalHeight)
  const displayWidth = naturalWidth * coverScale * zoom
  const displayHeight = naturalHeight * coverScale * zoom
  const maxOffsetX = Math.max((displayWidth - frameWidth) / 2, 0)
  const maxOffsetY = Math.max((displayHeight - frameHeight) / 2, 0)

  return {
    frameWidth,
    frameHeight,
    naturalWidth,
    naturalHeight,
    displayWidth,
    displayHeight,
    maxOffsetX,
    maxOffsetY,
  }
}

const clampSampleCropOffsets = (
  imageEl: HTMLImageElement | null,
  frameEl: HTMLDivElement | null,
  zoom: number,
  offsetX: number,
  offsetY: number,
) => {
  if (!imageEl || !frameEl) return { offsetX, offsetY }
  const metrics = getSampleCropMetrics(imageEl, frameEl, zoom)
  if (!metrics) return { offsetX, offsetY }

  return {
    offsetX: clamp(offsetX, -metrics.maxOffsetX, metrics.maxOffsetX),
    offsetY: clamp(offsetY, -metrics.maxOffsetY, metrics.maxOffsetY),
  }
}

const buildCroppedSampleFile = async ({
  imageEl,
  frameEl,
  zoom,
  offsetX,
  offsetY,
  cropRect,
  filename,
}: {
  imageEl: HTMLImageElement
  frameEl: HTMLDivElement
  zoom: number
  offsetX: number
  offsetY: number
  cropRect: { x: number; y: number; width: number; height: number }
  filename: string
}) => {
  const metrics = getSampleCropMetrics(imageEl, frameEl, zoom)
  if (!metrics) throw new Error('裁剪区域尚未准备好')

  const left = (metrics.frameWidth - metrics.displayWidth) / 2 + offsetX
  const top = (metrics.frameHeight - metrics.displayHeight) / 2 + offsetY
  const cropWidth = (cropRect.width / metrics.displayWidth) * metrics.naturalWidth
  const cropHeight = (cropRect.height / metrics.displayHeight) * metrics.naturalHeight
  const cropX = clamp(((cropRect.x - left) / metrics.displayWidth) * metrics.naturalWidth, 0, metrics.naturalWidth - cropWidth)
  const cropY = clamp(((cropRect.y - top) / metrics.displayHeight) * metrics.naturalHeight, 0, metrics.naturalHeight - cropHeight)

  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(cropWidth))
  canvas.height = Math.max(1, Math.round(cropHeight))

  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('浏览器不支持裁剪画布')

  ctx.drawImage(
    imageEl,
    cropX,
    cropY,
    cropWidth,
    cropHeight,
    0,
    0,
    canvas.width,
    canvas.height,
  )

  const blob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((result) => {
      if (result) resolve(result)
      else reject(new Error('生成裁剪图片失败'))
    }, 'image/jpeg', 0.92)
  })

  const baseName = filename.replace(/\.[^.]+$/, '') || 'sample-image'
  return new File([blob], `${baseName}-crop.jpg`, { type: 'image/jpeg' })
}

const normalizeStructuredDescriptionPayload = (raw: unknown): StructuredDescriptionForm => {
  const details = { ...EMPTY_STRUCTURED_DESCRIPTION }
  if (!raw || typeof raw !== 'object') return details

  const source = raw as StructuredDescriptionPayload
  details.mainIngredients = String(source.mainIngredients ?? source.main_ingredients ?? '').trim()
  details.colors = String(source.colors ?? '').trim()
  details.cuts = String(source.cuts ?? '').trim()
  details.texture = String(source.texture ?? '').trim()
  details.sauce = String(source.sauce ?? '').trim()
  details.garnishes = String(source.garnishes ?? '').trim()
  details.confusableWith = String(source.confusableWith ?? source.confusable_with ?? '').trim()
  return details
}

const hasStructuredDescriptionValues = (details: StructuredDescriptionForm) =>
  Object.values(details).some(value => value.trim())

const normalizeGeneratedDescriptionItem = (raw: unknown): GeneratedDescriptionItem | null => {
  if (!raw || typeof raw !== 'object') return null

  const source = raw as {
    position?: unknown
    description?: unknown
    notes?: unknown
    structured_description?: unknown
  }

  const description = String(source.description ?? '').trim()
  const notes = String(source.notes ?? '').trim()
  const structuredDescription = normalizeStructuredDescriptionPayload(source.structured_description)
  if (!description && !notes && !hasStructuredDescriptionValues(structuredDescription)) return null

  return {
    position: String(source.position ?? '').trim(),
    description,
    notes,
    structuredDescription,
  }
}

const normalizeGeneratedDescriptionItems = (raw: unknown): GeneratedDescriptionItem[] => {
  if (!raw || typeof raw !== 'object') return []

  const source = raw as {
    descriptions?: unknown[]
    position?: unknown
    description?: unknown
    notes?: unknown
    structured_description?: unknown
  }

  const items = Array.isArray(source.descriptions)
    ? source.descriptions
      .map(normalizeGeneratedDescriptionItem)
      .filter((item): item is GeneratedDescriptionItem => item !== null)
    : []

  if (items.length) return items

  const fallback = normalizeGeneratedDescriptionItem(source)
  return fallback ? [fallback] : []
}

const parseStructuredDescription = (raw: string): { summary: string; details: StructuredDescriptionForm } => {
  const details = { ...EMPTY_STRUCTURED_DESCRIPTION }
  const normalized = String(raw || '').replace(/\r\n/g, '\n').trim()
  if (!normalized) return { summary: '', details }

  const summaryLines: string[] = []
  let inStructuredSection = false
  for (const rawLine of normalized.split('\n')) {
    const line = rawLine.trim()
    if (!line) {
      if (!inStructuredSection && summaryLines[summaryLines.length - 1] !== '') {
        summaryLines.push('')
      }
      continue
    }
    if (line === STRUCTURED_DESCRIPTION_SECTION) {
      inStructuredSection = true
      continue
    }
    if (!inStructuredSection) {
      summaryLines.push(line)
      continue
    }

    let matched = false
    for (const field of STRUCTURED_DESCRIPTION_FIELDS) {
      for (const separator of ['：', ':']) {
        const prefix = `${field.label}${separator}`
        if (line.startsWith(prefix)) {
          details[field.key] = line.slice(prefix.length).trim()
          matched = true
          break
        }
      }
      if (matched) break
    }

    if (!matched) {
      summaryLines.push(line)
    }
  }

  return {
    summary: summaryLines.join('\n').replace(/\n{3,}/g, '\n\n').trim(),
    details,
  }
}

export default function DishesPage() {
  const { user } = useAuth()
  const isCanteen = user?.role === 'canteen_manager'
  const isMobile = useIsMobile()
  const mobileCanteen = isCanteen && isMobile
  const [showMoreOperations, setShowMoreOperations] = useState(false)
  const [searchParams, setSearchParams] = useSearchParams()
  const navigate = useNavigate()
  const requestedReturnTo = searchParams.get('return_to') || ''
  const returnTo = requestedReturnTo === '/menus' || requestedReturnTo.startsWith('/menus?') ? requestedReturnTo : ''
  const [dishes, setDishes] = useState<Dish[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useUrlPage()
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')
  const [sampleEmbeddingFilter, setSampleEmbeddingFilter] = useState<SampleEmbeddingFilter>('all')
  const [loading, setLoading] = useState(true)
  const [showModal, setShowModal] = useState(false)
  const [editing, setEditing] = useState<Dish | null>(null)
  const [form, setForm] = useState<DishFormData>(EMPTY_FORM)
  const [visualSummary, setVisualSummary] = useState('')
  const [structuredDescription, setStructuredDescription] = useState<StructuredDescriptionForm>(EMPTY_STRUCTURED_DESCRIPTION)
  const [generatedDescriptionItems, setGeneratedDescriptionItems] = useState<GeneratedDescriptionItem[]>([])
  const [saving, setSaving] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [importing, setImporting] = useState(false)
  const [importingZip, setImportingZip] = useState(false)
  const [zipProgress, setZipProgress] = useState(0)
  const [zipTaskId, setZipTaskId] = useState<number | null>(null)
  const [zipTaskProgress, setZipTaskProgress] = useState<{ current: number; total: number; statusText: string } | null>(null)
  const [generatingDesc, setGeneratingDesc] = useState(false)
  const [rebuildingEmbeddings, setRebuildingEmbeddings] = useState(false)
  const [analyzingConfusion, setAnalyzingConfusion] = useState(false)
  const [confusionReport, setConfusionReport] = useState<DishConfusionReport | null>(null)
  const [showConfirmModal, setShowConfirmModal] = useState(false)
  const [pendingAiData, setPendingAiData] = useState<any>(null)
  const [batchAnalyzing, setBatchAnalyzing] = useState(false)
  const [showBatchAnalyzeDialog, setShowBatchAnalyzeDialog] = useState(false)
  const [batchOverwrite, setBatchOverwrite] = useState(false)
  const [batchProgress, setBatchProgress] = useState<BatchAnalysisProgress | null>(null)
  const [existingSampleImages, setExistingSampleImages] = useState<DishSampleImage[]>([])
  const [pendingSampleImages, setPendingSampleImages] = useState<PendingSampleImage[]>([])
  const [sampleCropEditor, setSampleCropEditor] = useState<SampleCropEditorState | null>(null)
  const [savingSampleCrop, setSavingSampleCrop] = useState(false)
  const [deletingImageId, setDeletingImageId] = useState<number | null>(null)
  const [activeModalTab, setActiveModalTab] = useState('basic')
  const [recognitionMode, setRecognitionMode] = useState('')
  const [retrievalPipeline, setRetrievalPipeline] = useState<RetrievalPipeline>('qwen')
  const [mealSlots, setMealSlots] = useState<MealSlot[]>([])
  const [metadataLoaded, setMetadataLoaded] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const zipInputRef = useRef<HTMLInputElement>(null)
  const descImageInputRef = useRef<HTMLInputElement>(null)
  const sampleImagesInputRef = useRef<HTMLInputElement>(null)
  const pendingSampleImagesRef = useRef<PendingSampleImage[]>([])
  const sampleCropFrameRef = useRef<HTMLDivElement>(null)
  const sampleCropImageRef = useRef<HTMLImageElement>(null)
  const batchPollTimeoutRef = useRef<number | null>(null)
  const zipPollTimeoutRef = useRef<number | null>(null)
  const handledDishIdRef = useRef<string | null>(null)
  const sampleCropBoxInteractionRef = useRef<{
    pointerId: number
    mode: 'move' | 'resize'
    handle?: 'nw' | 'ne' | 'sw' | 'se'
    startX: number
    startY: number
    cropRect: {
      x: number
      y: number
      width: number
      height: number
    }
  } | null>(null)

  const PAGE_SIZE = 15
  const localRecognitionModeEnabled = isLocalRecognitionMode(recognitionMode)
  const retrievalPipelineLabel = retrievalPipeline === 'visual' ? '纯视觉（SigLIP2 + DINOv3）' : 'Qwen3-VL'
  const totalSampleImages = existingSampleImages.length + pendingSampleImages.length
  const remainingSampleSlots = Math.max(MAX_SAMPLE_IMAGES - totalSampleImages, 0)
  const readySampleCount = existingSampleImages.filter(image => getEmbeddingStatus(image, retrievalPipeline) === 'ready').length
  const processingSampleCount = existingSampleImages.filter(image => getEmbeddingStatus(image, retrievalPipeline) === 'processing').length
  const failedSampleCount = existingSampleImages.filter(image => getEmbeddingStatus(image, retrievalPipeline) === 'failed').length
  const pendingSampleCount = existingSampleImages.filter(image => getEmbeddingStatus(image, retrievalPipeline) === 'pending').length + pendingSampleImages.length

  const revokePendingSampleImages = (images: PendingSampleImage[]) => {
    images.forEach(image => URL.revokeObjectURL(image.previewUrl))
  }

  const resetPendingSampleImages = () => {
    setPendingSampleImages(prev => {
      revokePendingSampleImages(prev)
      return []
    })
  }

  const clearDishIdSearchParam = () => {
    const nextParams = new URLSearchParams(searchParams)
    for (const key of ['dish_id', 'tab', 'create', 'name']) nextParams.delete(key)
    setSearchParams(nextParams, { replace: true })
  }

  const resetModalState = () => {
    setEditing(null)
    setForm(EMPTY_FORM)
    setVisualSummary('')
    setStructuredDescription(EMPTY_STRUCTURED_DESCRIPTION)
    setGeneratedDescriptionItems([])
    setExistingSampleImages([])
    resetPendingSampleImages()
    setSampleCropEditor(null)
    setActiveModalTab('basic')
    setShowModal(false)
    if (returnTo) navigate(returnTo)
    else clearDishIdSearchParam()
  }

  const load = async () => {
    setLoading(true)
    try {
      const params: Record<string, string | number> = {
        page,
        page_size: PAGE_SIZE,
        active_only: 'false',
      }
      if (search) params.search = search
      if (category) params.category = category
      if (sampleEmbeddingFilter === 'with') {
        params.has_sample_images = 'true'
      } else if (sampleEmbeddingFilter !== 'all') {
        params.embedding_status = sampleEmbeddingFilter
      }
      const res = await dishApi.list(params)
      const payload = res.data.data
      setRetrievalPipeline(payload.embedding_pipeline === 'visual' ? 'visual' : 'qwen')
      setDishes(payload.items)
      setTotal(payload.total)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [page, category, sampleEmbeddingFilter])
  useEffect(() => { const t = setTimeout(load, 300); return () => clearTimeout(t) }, [search])
  useEffect(() => {
    dishApi.metadata().then((res) => {
      setRecognitionMode(String(res.data.data.dish_recognition_mode || ''))
      setRetrievalPipeline(res.data.data.retrieval_pipeline === 'visual' ? 'visual' : 'qwen')
      setMealSlots(Array.isArray(res.data.data.meal_slots) ? res.data.data.meal_slots : [])
    }).catch(() => {}).finally(() => setMetadataLoaded(true))
  }, [])
  useEffect(() => {
    pendingSampleImagesRef.current = pendingSampleImages
  }, [pendingSampleImages])
  useEffect(() => () => revokePendingSampleImages(pendingSampleImagesRef.current), [])
  useEffect(() => {
    if (!metadataLoaded) return
    const requestedId = Number(searchParams.get('dish_id') || 0)
    if (searchParams.get('create') === '1' && !requestedId) {
      if (handledDishIdRef.current === 'create') return
      handledDishIdRef.current = 'create'
      openCreate(searchParams.get('name') || '')
      return
    }
    if (!requestedId) {
      handledDishIdRef.current = null
      return
    }
    const requestKey = `${retrievalPipeline}:${requestedId}`
    if (handledDishIdRef.current === requestKey) return

    handledDishIdRef.current = requestKey
    dishApi.get(requestedId, retrievalPipeline).then((res) => {
      const dish = res.data.data as Dish
      setDishes(prev => prev.some(item => item.id === dish.id) ? prev.map(item => item.id === dish.id ? dish : item) : prev)
      showDishEditor(dish)
      if (searchParams.get('tab') === 'samples') setActiveModalTab('samples')
    }).catch(() => {
      handledDishIdRef.current = null
      clearDishIdSearchParam()
      toast.error('加载菜品信息失败')
    })
  }, [searchParams, setSearchParams, retrievalPipeline, metadataLoaded])
  useEffect(() => () => clearBatchPollTimeout(), [])
  useEffect(() => () => clearZipPollTimeout(), [])

  const clearBatchPollTimeout = () => {
    if (batchPollTimeoutRef.current !== null) {
      window.clearTimeout(batchPollTimeoutRef.current)
      batchPollTimeoutRef.current = null
    }
  }

  const clearZipPollTimeout = () => {
    if (zipPollTimeoutRef.current !== null) {
      window.clearTimeout(zipPollTimeoutRef.current)
      zipPollTimeoutRef.current = null
    }
  }

  const updateBatchProgressFromTask = (task: any) => {
    const meta = task?.meta || {}
    const totalCount = Number(task?.total_count || meta.total_count || 0)
    const processedCount = Number(
      meta.processed_count ?? ((Number(task?.success_count || 0) + Number(task?.error_count || 0))),
    )
    setBatchProgress({
      current: Math.min(processedCount, totalCount),
      total: totalCount,
      dishName: String(meta.current_dish_name || meta.status_text || ''),
      status: String(task?.status || ''),
      statusText: String(meta.status_text || ''),
    })
  }

  const pollBatchAnalyzeTask = async (taskId: number) => {
    clearBatchPollTimeout()
    try {
      const res = await dishApi.task(taskId)
      const task = res.data.data
      updateBatchProgressFromTask(task)

      if (task.status === 'pending' || task.status === 'running') {
        batchPollTimeoutRef.current = window.setTimeout(() => pollBatchAnalyzeTask(taskId), 2000)
        return
      }

      setBatchAnalyzing(false)
      if (task.status === 'success' || task.status === 'partial') {
        toast.success(task.meta?.status_text || `分析完成：成功 ${task.success_count || 0} 个，失败 ${task.error_count || 0} 个`)
        const errors = task.meta?.errors || []
        if (Array.isArray(errors) && errors.length > 0) {
          setTimeout(() => toast.error(errors.slice(0, 3).join('\n')), 500)
        }
        load()
      } else {
        toast.error(task.error_message || '批量分析失败')
      }
      setBatchProgress(null)
    } catch (err: any) {
      setBatchAnalyzing(false)
      setBatchProgress(null)
      toast.error(err.response?.data?.message || '获取批量分析进度失败')
    }
  }

  const updateZipProgressFromTask = (task: any) => {
    const meta = task?.meta || {}
    const total = Number(task?.total_count || meta.total_count || 0)
    const processed = Number(meta.processed_count ?? 0)
    setZipTaskProgress({
      current: Math.min(processed, total),
      total,
      statusText: String(meta.status_text || ''),
    })
  }

  const resetZipImportUi = () => {
    setImportingZip(false)
    setZipProgress(0)
    setZipTaskId(null)
    setZipTaskProgress(null)
    if (zipInputRef.current) zipInputRef.current.value = ''
  }

  const pollZipTask = async (taskId: number) => {
    clearZipPollTimeout()
    try {
      const res = await dishApi.task(taskId)
      const task = res.data.data
      updateZipProgressFromTask(task)

      if (task.status === 'pending' || task.status === 'running') {
        zipPollTimeoutRef.current = window.setTimeout(() => pollZipTask(taskId), 2000)
        return
      }

      if (task.status === 'success' || task.status === 'partial') {
        const meta = task.meta || {}
        const imported = Number(meta.images_imported ?? 0)
        const skipped = Number(meta.images_skipped ?? 0)
        toast.success(
          `导入完成：新增 ${meta.created_count ?? 0} 条，更新 ${meta.updated_count ?? 0} 条；图片 ${imported} 张${skipped ? `（跳过 ${skipped}）` : ''}`,
        )
        const warnings = meta.warnings || []
        if (Array.isArray(warnings) && warnings.length > 0) {
          setTimeout(() => toast.error(warnings.slice(0, 3).join('\n')), 500)
        }
        resetZipImportUi()
        load()
      } else {
        toast.error(task.error_message || 'ZIP 导入失败')
        resetZipImportUi()
      }
    } catch (err: any) {
      resetZipImportUi()
      toast.error(err.response?.data?.message || '获取 ZIP 导入进度失败')
    }
  }

  const openCreate = (name = '') => {
    setEditing(null)
    setForm({ ...EMPTY_FORM, name })
    setVisualSummary('')
    setStructuredDescription(EMPTY_STRUCTURED_DESCRIPTION)
    setExistingSampleImages([])
    resetPendingSampleImages()
    setSampleCropEditor(null)
    setActiveModalTab('basic')
    setShowModal(true)
  }

  const showDishEditor = (dish: Dish) => {
    const parsedDescription = parseStructuredDescription(dish.description || '')
    setEditing(dish)
    setForm({
      name: dish.name,
      description: dish.description || '',
      ingredients: dish.ingredients || '',
      food_groups: dish.food_groups || [],
      cooking_method: dish.cooking_method || '',
      vegetable_types: dish.vegetable_types || [],
      price: String(dish.price),
      category: dish.category,
      weight: String(dish.weight ?? 100),
      meal_slots: Array.isArray(dish.meal_slots) ? dish.meal_slots : [],
      resident_meal_slots: Array.isArray(dish.resident_meal_slots) ? dish.resident_meal_slots : [],
      ...(Object.fromEntries(NUTRITION_KEYS.map(key => [key, String(dish[key] ?? '')])) as Record<NutritionKey, string>),
    })
    setVisualSummary(parsedDescription.summary)
    setStructuredDescription(parsedDescription.details)
    setGeneratedDescriptionItems([])
    setExistingSampleImages(dish.sample_images || [])
    resetPendingSampleImages()
    setSampleCropEditor(null)
    setActiveModalTab('basic')
    setShowModal(true)
  }

  const openEdit = async (dishId: number, tab = 'basic') => {
    try {
      const res = await dishApi.get(dishId, retrievalPipeline)
      const dish = res.data.data as Dish
      setDishes(prev => prev.map(item => item.id === dish.id ? dish : item))
      showDishEditor(dish)
      setActiveModalTab(tab)
    } catch { /* The API client displays request errors. */ }
  }

  const hasNutritionData = () => {
    return NUTRITION_KEYS.some(key => form[key]) || form.description
  }

  const applyAiData = (data: any) => {
    const nutrition = data.nutrition
    const aiCategory = data.category
    const validCategory = CATEGORIES.includes(aiCategory) ? aiCategory : form.category
    const parsedDescription = parseStructuredDescription(String(data.description || ''))
    const structuredFromApi = normalizeStructuredDescriptionPayload(data.structured_description)
    const nextStructured = hasStructuredDescriptionValues(structuredFromApi)
      ? structuredFromApi
      : parsedDescription.details
    const nextSummary = parsedDescription.summary || String(data.description || visualSummary || '')
    setForm(f => ({
      ...f,
      category: validCategory,
      ...suggestedDishTags(data),
      description: buildStructuredDescription(nextSummary, nextStructured),
      ...(Object.fromEntries(NUTRITION_KEYS.map(key => [key, String(nutrition[key] ?? '')])) as Record<NutritionKey, string>),
    }))
    setVisualSummary(nextSummary)
    setStructuredDescription(nextStructured)
    toast.success('AI 分析完成，请核对营养和标签建议后保存')
  }

  const handleAnalyze = async () => {
    if (!form.name.trim()) {
      toast.error('请先输入菜品名称')
      return
    }
    const weight = parseInt(form.weight) || 100
    if (weight <= 0 || weight > 10000) {
      toast.error('重量必须在 1-10000g 之间')
      return
    }
    setAnalyzing(true)
    try {
      const res = await dishApi.analyzePreview(form.name.trim(), weight, form.ingredients)
      const data = res.data.data
      if (hasNutritionData()) {
        setPendingAiData(data)
        setShowConfirmModal(true)
      } else {
        applyAiData(data)
      }
    } finally {
      setAnalyzing(false)
    }
  }

  const handleConfirmOverwrite = (overwrite: boolean) => {
    if (overwrite && pendingAiData) {
      applyAiData(pendingAiData)
    } else {
      toast('已跳过数据填充')
    }
    setShowConfirmModal(false)
    setPendingAiData(null)
  }

  const applyGeneratedDescription = (item: GeneratedDescriptionItem) => {
    const parsedDescription = parseStructuredDescription(item.description)
    const nextStructured = hasStructuredDescriptionValues(item.structuredDescription)
      ? item.structuredDescription
      : parsedDescription.details
    const nextSummary = parsedDescription.summary || item.description

    setVisualSummary(nextSummary)
    setStructuredDescription(nextStructured)
    setForm(f => ({ ...f, description: buildStructuredDescription(nextSummary, nextStructured) }))
  }

  const handleGenerateDescription = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    const allowedTypes = ['image/jpeg', 'image/png', 'image/webp']
    if (!allowedTypes.includes(file.type)) {
      toast.error('请上传 JPG、PNG 或 WebP 格式的图片')
      if (descImageInputRef.current) descImageInputRef.current.value = ''
      return
    }

    setGeneratingDesc(true)
    try {
      const res = await dishApi.generateDescription(file, form.name.trim() || undefined)
      const payload = res.data.data
      const items = normalizeGeneratedDescriptionItems(payload)
      setGeneratedDescriptionItems(items)

      if (!items.length) {
        toast.error('未能解析出可用的菜品描述')
        return
      }

      if (items.length === 1) {
        applyGeneratedDescription(items[0])
        toast.success('已从图片生成视觉描述')
        return
      }

      toast.success(`图片中识别到 ${items.length} 道菜，请选择当前菜品对应的一条描述`)
    } finally {
      setGeneratingDesc(false)
      if (descImageInputRef.current) descImageInputRef.current.value = ''
    }
  }

  const handleSelectSampleImages = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || [])
    e.target.value = ''
    if (!files.length) return

    const allowedTypes = ['image/jpeg', 'image/png', 'image/webp']
    const invalidFile = files.find(file => !allowedTypes.includes(file.type))
    if (invalidFile) {
      toast.error(`文件 ${invalidFile.name} 格式不支持`)
      if (sampleImagesInputRef.current) sampleImagesInputRef.current.value = ''
      return
    }

    if (existingSampleImages.length + pendingSampleImages.length + files.length > MAX_SAMPLE_IMAGES) {
      toast.error(`每个菜品最多上传 ${MAX_SAMPLE_IMAGES} 张样图`)
      if (sampleImagesInputRef.current) sampleImagesInputRef.current.value = ''
      return
    }

    setPendingSampleImages(prev => [
      ...prev,
      ...files.map(file => ({
        id: `${file.name}-${file.lastModified}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        previewUrl: URL.createObjectURL(file),
      })),
    ])

    if (sampleImagesInputRef.current) sampleImagesInputRef.current.value = ''
  }

  const removePendingSampleImage = (imageId: string) => {
    setPendingSampleImages(prev => {
      const target = prev.find(image => image.id === imageId)
      if (target) URL.revokeObjectURL(target.previewUrl)
      return prev.filter(image => image.id !== imageId)
    })
  }

  const openPendingSampleCropEditor = (imageId: string) => {
    const target = pendingSampleImages.find(image => image.id === imageId)
    if (!target) return

    setSampleCropEditor({
      kind: 'pending',
      targetId: imageId,
      imageUrl: target.previewUrl,
      filename: target.file.name,
      zoom: SAMPLE_CROP_MIN_ZOOM,
      offsetX: 0,
      offsetY: 0,
      cropRect: buildInitialSampleCropRect(sampleCropFrameRef.current),
    })
  }

  const openExistingSampleCropEditor = (image: DishSampleImage) => {
    if (!image.image_url) {
      toast.error('当前样图没有可用预览，无法裁剪')
      return
    }

    setSampleCropEditor({
      kind: 'existing',
      targetId: image.id,
      imageUrl: image.image_url,
      filename: image.original_filename || `sample-${image.id}.jpg`,
      zoom: SAMPLE_CROP_MIN_ZOOM,
      offsetX: 0,
      offsetY: 0,
      cropRect: buildInitialSampleCropRect(sampleCropFrameRef.current),
    })
  }

  const resetSampleCropViewport = () => {
    setSampleCropEditor(prev => prev ? {
      ...prev,
      zoom: SAMPLE_CROP_MIN_ZOOM,
      offsetX: 0,
      offsetY: 0,
      cropRect: buildInitialSampleCropRect(sampleCropFrameRef.current),
    } : prev)
  }

  const handleSampleCropZoomChange = (nextZoomValue: number) => {
    setSampleCropEditor(prev => {
      if (!prev) return prev
      const nextZoom = clamp(nextZoomValue, SAMPLE_CROP_MIN_ZOOM, SAMPLE_CROP_MAX_ZOOM)
      const nextOffsets = clampSampleCropOffsets(
        sampleCropImageRef.current,
        sampleCropFrameRef.current,
        nextZoom,
        prev.offsetX,
        prev.offsetY,
      )
      return {
        ...prev,
        zoom: nextZoom,
        offsetX: nextOffsets.offsetX,
        offsetY: nextOffsets.offsetY,
      }
    })
  }

  const handleSampleCropPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!sampleCropEditor) return
    sampleCropBoxInteractionRef.current = {
      pointerId: event.pointerId,
      mode: 'move',
      startX: event.clientX,
      startY: event.clientY,
      cropRect: sampleCropEditor.cropRect,
    }
    sampleCropFrameRef.current?.setPointerCapture(event.pointerId)
  }

  const handleSampleCropHandlePointerDown = (
    handle: 'nw' | 'ne' | 'sw' | 'se',
    event: ReactPointerEvent<HTMLDivElement>,
  ) => {
    if (!sampleCropEditor) return
    event.stopPropagation()
    sampleCropBoxInteractionRef.current = {
      pointerId: event.pointerId,
      mode: 'resize',
      handle,
      startX: event.clientX,
      startY: event.clientY,
      cropRect: sampleCropEditor.cropRect,
    }
    sampleCropFrameRef.current?.setPointerCapture(event.pointerId)
  }

  const handleSampleCropPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const interaction = sampleCropBoxInteractionRef.current
    if (!sampleCropEditor || !interaction || interaction.pointerId !== event.pointerId) return

    const dx = event.clientX - interaction.startX
    const dy = event.clientY - interaction.startY

    if (interaction.mode === 'move') {
      setSampleCropEditor(prev => prev ? {
        ...prev,
        cropRect: clampSampleCropRect({
          ...interaction.cropRect,
          x: interaction.cropRect.x + dx,
          y: interaction.cropRect.y + dy,
        }, sampleCropFrameRef.current),
      } : prev)
      return
    }

    const nextRect = { ...interaction.cropRect }
    if (interaction.handle === 'nw' || interaction.handle === 'sw') {
      nextRect.x = interaction.cropRect.x + dx
      nextRect.width = interaction.cropRect.width - dx
    }
    if (interaction.handle === 'ne' || interaction.handle === 'se') {
      nextRect.width = interaction.cropRect.width + dx
    }
    if (interaction.handle === 'nw' || interaction.handle === 'ne') {
      nextRect.y = interaction.cropRect.y + dy
      nextRect.height = interaction.cropRect.height - dy
    }
    if (interaction.handle === 'sw' || interaction.handle === 'se') {
      nextRect.height = interaction.cropRect.height + dy
    }

    setSampleCropEditor(prev => prev ? {
      ...prev,
      cropRect: clampSampleCropRect(nextRect, sampleCropFrameRef.current),
    } : prev)
  }

  const handleSampleCropPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (sampleCropBoxInteractionRef.current?.pointerId === event.pointerId) {
      sampleCropBoxInteractionRef.current = null
      sampleCropFrameRef.current?.releasePointerCapture(event.pointerId)
    }
  }

  const handleSaveSampleCrop = async () => {
    if (!sampleCropEditor || !sampleCropImageRef.current || !sampleCropFrameRef.current) {
      toast.error('裁剪器尚未准备好')
      return
    }

    setSavingSampleCrop(true)
    try {
      const croppedFile = await buildCroppedSampleFile({
        imageEl: sampleCropImageRef.current,
        frameEl: sampleCropFrameRef.current,
        zoom: sampleCropEditor.zoom,
        offsetX: sampleCropEditor.offsetX,
        offsetY: sampleCropEditor.offsetY,
        cropRect: sampleCropEditor.cropRect,
        filename: sampleCropEditor.filename,
      })

      if (sampleCropEditor.kind === 'pending') {
        const nextPreviewUrl = URL.createObjectURL(croppedFile)
        setPendingSampleImages(prev => prev.map(image => {
          if (image.id !== sampleCropEditor.targetId) return image
          URL.revokeObjectURL(image.previewUrl)
          return {
            ...image,
            file: croppedFile,
            previewUrl: nextPreviewUrl,
            edited: true,
          }
        }))
        toast.success('待上传样图已更新裁剪')
      } else {
        const res = await dishApi.updateImage(Number(sampleCropEditor.targetId), croppedFile)
        const nextImage = res.data.data.image as DishSampleImage
        setExistingSampleImages(prev => prev.map(image => image.id === nextImage.id ? nextImage : image))
        setEditing(prev => prev ? {
          ...prev,
          sample_images: (prev.sample_images || []).map(image => image.id === nextImage.id ? nextImage : image),
        } : prev)
        toast.success('样图裁剪已保存')
      }

      setSampleCropEditor(null)
    } finally {
      setSavingSampleCrop(false)
    }
  }

  const deleteExistingSampleImage = async (imageId: number) => {
    setDeletingImageId(imageId)
    try {
      await dishApi.deleteImage(imageId)
      setExistingSampleImages(prev => prev.filter(image => image.id !== imageId))
      setEditing(prev => prev ? {
        ...prev,
        sample_images: (prev.sample_images || []).filter(image => image.id !== imageId),
        sample_image_count: Math.max((prev.sample_image_count || 1) - 1, 0),
      } : prev)
      toast.success('样图已删除')
      load()
    } finally {
      setDeletingImageId(null)
    }
  }

  const save = async () => {
    if (!form.name.trim()) { toast.error('菜品名称不能为空'); return }
    if (!form.price) { toast.error('价格不能为空'); return }

    setSaving(true)
    try {
      const payload = {
        ...form,
        price: parseFloat(form.price),
        weight: form.weight ? parseFloat(form.weight) : 100,
        ...Object.fromEntries(NUTRITION_KEYS.map(key => [key, form[key] ? parseFloat(form[key]) : null])),
      }

      let dishId = editing?.id
      if (editing) {
        await dishApi.update(editing.id, payload)
      } else {
        const res = await dishApi.create(payload)
        dishId = res.data.data.id
        // A failed image upload can be retried without creating the dish twice.
        setEditing(res.data.data as Dish)
      }

      if (dishId && pendingSampleImages.length > 0) {
        await dishApi.uploadImages(dishId, pendingSampleImages.map(image => image.file))
      }

      toast.success(
        `${editing ? '菜品已更新' : '菜品已创建'}${pendingSampleImages.length > 0 ? `，已上传 ${pendingSampleImages.length} 张样图` : ''}`,
      )
      resetModalState()
      load()
    } catch { /* The API client displays errors; retain the form and images for retry. */
    } finally {
      setSaving(false)
    }
  }

  const toggleActive = async (dish: Dish) => {
    if (mobileCanteen && dish.is_active && !window.confirm(`停用「${dish.name}」？之后添加菜单时将不再显示。`)) return
    await dishApi.update(dish.id, { is_active: !dish.is_active })
    toast.success(dish.is_active ? '已停用菜品' : '已启用菜品')
    load()
  }

  const handleDownloadTemplate = async (exportData = false) => {
    try {
      const res = await (exportData ? dishApi.export() : dishApi.downloadTemplate())
      const url = window.URL.createObjectURL(res.data)
      const a = document.createElement('a')
      a.href = url
      a.download = exportData ? '菜品档案.xlsx' : '菜品导入模板.xlsx'
      a.click()
      window.URL.revokeObjectURL(url)
    } catch {
      toast.error('下载失败')
    }
  }

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (!file.name.endsWith('.xlsx') && !file.name.endsWith('.xls')) {
      toast.error('请上传 Excel 文件 (.xlsx 或 .xls)')
      return
    }
    setImporting(true)
    try {
      const res = await dishApi.import(file)
      const data = res.data.data
      toast.success(`导入完成：新增 ${data.created_count} 条，更新 ${data.updated_count} 条`)
      if (data.warnings?.length) {
        setTimeout(() => toast.error(data.warnings.slice(0, 3).join('\n')), 500)
      }
      load()
    } finally {
      setImporting(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleImportZipFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.zip')) {
      toast.error('请上传 ZIP 文件 (.zip)')
      return
    }
    clearZipPollTimeout()
    setImportingZip(true)
    setZipProgress(0)
    setZipTaskId(null)
    setZipTaskProgress(null)

    let queued = false
    try {
      const res = await dishApi.importZip(file, setZipProgress)
      const data = res.data.data
      const taskId = Number(data.task_id)
      if (!taskId) {
        toast.success(data.message || '导入完成')
        load()
        return
      }
      queued = true
      setZipTaskId(taskId)
      setZipTaskProgress({ current: 0, total: 0, statusText: '任务已提交，等待执行' })
      toast.success(data.message || 'ZIP 导入任务已提交，后台执行中')
      pollZipTask(taskId)
    } catch (err: any) {
      toast.error(err.response?.data?.message || '上传 ZIP 失败')
    } finally {
      if (!queued) {
        setImportingZip(false)
        setZipProgress(0)
      }
      if (zipInputRef.current) zipInputRef.current.value = ''
    }
  }

  const openBatchAnalyzeDialog = () => {
    setBatchOverwrite(false)
    setShowBatchAnalyzeDialog(true)
  }

  const handleBatchAnalyze = async () => {
    if (batchAnalyzing) return
    setShowBatchAnalyzeDialog(false)
    clearBatchPollTimeout()
    setBatchAnalyzing(true)
    setBatchProgress(null)

    let queued = false
    try {
      const res = await dishApi.batchAnalyze(batchOverwrite)
      const data = res.data.data

      if (!data.task_id) {
        toast.success(data.message || '所有菜品都已分析过')
        load()
        return
      }

      queued = true
      if (data.task) {
        updateBatchProgressFromTask(data.task)
      } else {
        setBatchProgress({
          current: 0,
          total: Number(data.total || 0),
          dishName: '任务已提交，等待执行',
          status: 'pending',
          statusText: '任务已提交，等待执行',
        })
      }
      toast.success(data.message || '批量营养分析任务已提交')
      pollBatchAnalyzeTask(Number(data.task_id))
    } catch (err: any) {
      toast.error(err.response?.data?.message || '提交批量分析任务失败')
    } finally {
      if (!queued) {
        setBatchAnalyzing(false)
        setBatchProgress(null)
      }
    }
  }

  const handleRebuildSampleEmbeddings = async () => {
    setRebuildingEmbeddings(true)
    try {
      await dishApi.rebuildSampleEmbeddings(retrievalPipeline)
      toast.success(`${retrievalPipelineLabel}样图 embedding 重建任务已提交`)
    } finally {
      setRebuildingEmbeddings(false)
    }
  }

  const handleAnalyzeConfusion = async () => {
    setAnalyzingConfusion(true)
    try {
      const res = await dishApi.analyzeConfusion(retrievalPipeline)
      setConfusionReport(res.data.data as DishConfusionReport)
    } catch (err: any) {
      toast.error(err.response?.data?.message || '菜品混淆分析失败')
    } finally {
      setAnalyzingConfusion(false)
    }
  }

  const inspectDishFromConfusionReport = async (dishId: number) => {
    try {
      await openEdit(dishId)
      setConfusionReport(null)
    } catch (err: any) {
      toast.error(err.response?.status === 404 ? '该菜品已删除，无法打开' : '加载菜品信息失败')
    }
  }

  const totalPages = Math.ceil(total / PAGE_SIZE)
  const composedDescription = buildStructuredDescription(visualSummary, structuredDescription)
  const sampleCropMetrics = sampleCropEditor && sampleCropImageRef.current && sampleCropFrameRef.current
    ? getSampleCropMetrics(sampleCropImageRef.current, sampleCropFrameRef.current, sampleCropEditor.zoom)
    : null

  return (
    <div className={cn('p-4 sm:p-6', mobileCanteen && 'mx-auto max-w-2xl !px-4 !pt-5')}>
      <div className={cn('flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-6', mobileCanteen && '!flex-row items-center justify-between !gap-2')}>
        <div>
          <h1 className={cn('text-xl sm:text-2xl font-semibold', mobileCanteen && '!text-2xl')}>{mobileCanteen ? '菜品库' : '菜品管理'}</h1>
          <p className="text-sm text-muted-foreground mt-0.5">共 {total} 个菜品</p>
        </div>
        <div className={cn('flex w-full flex-wrap items-center gap-2 sm:w-auto', mobileCanteen && '!w-auto shrink-0')}>
          {(returnTo || isCanteen) && !mobileCanteen && <Link to={returnTo || '/menus'} className="rounded-lg border border-border px-3 py-2 text-sm hover:bg-secondary">{returnTo ? '返回菜单（已保留草稿）' : '配置菜单'}</Link>}
          {isCanteen && !mobileCanteen && <button onClick={() => setShowMoreOperations(value => !value)} aria-expanded={showMoreOperations} className="rounded-lg border border-border px-3 py-2 text-sm hover:bg-secondary">{showMoreOperations ? '收起批量操作' : '导入与批量操作'}</button>}
          <div className={cn('flex flex-wrap items-center gap-2', isCanteen && !showMoreOperations && 'hidden', mobileCanteen && 'hidden')}>

          {!isCanteen && localRecognitionModeEnabled && (
            <>
              <button
                onClick={handleAnalyzeConfusion}
                disabled={analyzingConfusion || rebuildingEmbeddings}
                className="flex items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-sm text-white transition-colors hover:bg-slate-800 disabled:opacity-50"
              >
                <ScanSearch className={cn('h-4 w-4', analyzingConfusion && 'animate-pulse')} />
                {analyzingConfusion ? '体检中...' : '混淆体检'}
              </button>
              <button
                onClick={handleRebuildSampleEmbeddings}
                disabled={rebuildingEmbeddings || analyzingConfusion}
                className="flex items-center justify-center gap-1.5 text-sm px-3 py-2 rounded-lg bg-amber-100 text-amber-700 hover:bg-amber-200 transition-colors disabled:opacity-50"
              >
                <RefreshCw className={cn('w-4 h-4', rebuildingEmbeddings && 'animate-spin')} />
                {rebuildingEmbeddings ? '重建中...' : `重建${retrievalPipeline === 'visual' ? '纯视觉' : 'Qwen'}样图`}
              </button>
            </>
          )}
          <button
            onClick={openBatchAnalyzeDialog}
            disabled={batchAnalyzing}
            className="flex items-center justify-center gap-1.5 text-sm px-3 py-2 rounded-lg bg-purple-100 text-purple-700 hover:bg-purple-200 transition-colors disabled:opacity-50"
          >
            <Wand2 className="w-4 h-4" />
            {batchAnalyzing && batchProgress
              ? `分析中 ${batchProgress.current}/${batchProgress.total}`
              : batchAnalyzing ? '分析中...' : '一键分析'}
          </button>
          <button
            onClick={() => handleDownloadTemplate()}
            className="flex items-center justify-center gap-1.5 text-sm px-3 py-2 rounded-lg border border-border hover:bg-secondary transition-colors"
          >
            <Download className="w-4 h-4" />
            模板
          </button>
          <button onClick={() => handleDownloadTemplate(true)} className="flex items-center justify-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm transition-colors hover:bg-secondary">
            <Download className="h-4 w-4" />导出档案
          </button>
          <label className="flex items-center justify-center gap-1.5 text-sm px-3 py-2 rounded-lg border border-border hover:bg-secondary transition-colors cursor-pointer">
            <Upload className="w-4 h-4" />
            {importing ? '导入中...' : '导入'}
            <input
              ref={fileInputRef}
              type="file"
              accept=".xlsx,.xls"
              onChange={handleImportFile}
              className="hidden"
              disabled={importing}
            />
          </label>
          <label
            title="批量导入：ZIP 内含 Excel 和各菜品同名文件夹，文件夹内放 jpg/png 样图"
            className="flex items-center justify-center gap-1.5 text-sm px-3 py-2 rounded-lg border border-border hover:bg-secondary transition-colors cursor-pointer"
          >
            <FileArchive className="w-4 h-4" />
            {importingZip
              ? (zipProgress > 0 && zipProgress < 100 ? `上传 ${zipProgress}%` : '导入中...')
              : '导入ZIP'}
            <input
              ref={zipInputRef}
              type="file"
              accept=".zip"
              onChange={handleImportZipFile}
              className="hidden"
              disabled={importingZip}
            />
          </label>
          </div>
          <button
            onClick={() => openCreate()}
            className={cn('flex items-center justify-center gap-2 bg-primary text-primary-foreground text-sm px-4 py-2 rounded-lg hover:bg-primary/90 transition-colors', mobileCanteen && 'canteen-button')}
          >
            <Plus className="w-4 h-4" />
            新增菜品
          </button>
        </div>
      </div>
      {mobileCanteen && returnTo && <Link to={returnTo} className="canteen-button mb-4 w-full border border-border bg-card text-sm">返回菜单 · 草稿已保留</Link>}

      {batchAnalyzing && batchProgress && (
        <div className="mb-4 p-4 bg-purple-50 border border-purple-200 rounded-xl">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-purple-700">正在批量分析菜品营养成分</span>
            <span className="text-sm text-purple-600">{batchProgress.current} / {batchProgress.total}</span>
          </div>
          <div className="h-2.5 bg-purple-200 rounded-full overflow-hidden">
            <div
              className="h-full bg-purple-500 transition-all duration-300 ease-out"
              style={{ width: `${batchProgress.total > 0 ? (batchProgress.current / batchProgress.total) * 100 : 0}%` }}
            />
          </div>
          <div className="mt-2 text-xs text-purple-600 truncate" title={batchProgress.dishName}>
            {batchProgress.statusText || '当前'}: {batchProgress.dishName}
          </div>
        </div>
      )}

      {importingZip && (
        <div className="mb-4 p-4 bg-indigo-50 border border-indigo-200 rounded-xl">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-indigo-700">
              {zipTaskProgress
                ? '后台导入中…'
                : zipProgress < 100
                  ? '正在上传 ZIP…'
                  : '上传完成，已提交后台处理…'}
            </span>
            <span className="text-sm text-indigo-600">
              {zipTaskProgress
                ? `${zipTaskProgress.current} / ${zipTaskProgress.total}`
                : `${zipProgress}%`}
            </span>
          </div>
          <div className="h-2.5 bg-indigo-200 rounded-full overflow-hidden">
            <div
              className="h-full bg-indigo-500 transition-all duration-200 ease-out"
              style={{
                width: `${zipTaskProgress
                  ? (zipTaskProgress.total > 0 ? (zipTaskProgress.current / zipTaskProgress.total) * 100 : 0)
                  : zipProgress}%`,
              }}
            />
          </div>
          {zipTaskProgress?.statusText && (
            <div className="mt-2 text-xs text-indigo-600 truncate" title={zipTaskProgress.statusText}>
              {zipTaskProgress.statusText}
            </div>
          )}
        </div>
      )}

      <div className={cn('flex flex-col sm:flex-row sm:items-center gap-3 mb-4', mobileCanteen && '!flex-col !items-stretch')}>
        <div className={cn('relative flex-1 sm:max-w-64', mobileCanteen && '!max-w-none')}>
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-muted-foreground" />
          <input
            value={search}
            onChange={e => { setSearch(e.target.value); setPage(1) }}
            placeholder="搜索菜品名称..."
            aria-label="搜索菜品"
            className={cn('w-full pl-8 pr-4 py-2 text-sm bg-card border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20', mobileCanteen && 'canteen-input !pl-9')}
          />
        </div>
        <div className={cn('flex gap-1.5 flex-wrap', mobileCanteen && '!flex-nowrap overflow-x-auto pb-1 [&>button]:min-h-11 [&>button]:shrink-0 [&>button]:text-sm')}>
          <button
            onClick={() => { setCategory(''); setPage(1) }}
            className={cn('px-3 py-1.5 text-xs rounded-md transition-colors', !category ? 'bg-primary text-primary-foreground' : 'bg-secondary text-muted-foreground hover:text-foreground')}
          >全部</button>
          {CATEGORIES.map(item => (
            <button
              key={item}
              onClick={() => { setCategory(item); setPage(1) }}
              className={cn('px-3 py-1.5 text-xs rounded-md transition-colors', category === item ? 'bg-primary text-primary-foreground' : 'bg-secondary text-muted-foreground hover:text-foreground')}
            >{item}</button>
          ))}
        </div>
        <div className={cn('flex flex-wrap items-center gap-1.5', mobileCanteen && '[&>button]:min-h-11 [&>button]:flex-1 [&>button]:text-sm')}>
          {(isCanteen ? [{ value: 'all' as const, label: '全部样图' }, { value: 'with' as const, label: '已上传样图' }, { value: 'none' as const, label: '待补样图' }] : SAMPLE_EMBEDDING_FILTER_OPTIONS).map((option, index) => (
            <button
              key={option.value}
              onClick={() => { setSampleEmbeddingFilter(option.value); setPage(1) }}
              className={cn(
                'inline-flex min-w-[72px] items-center justify-center gap-1.5 px-3 py-1.5 text-xs rounded-md transition-colors',
                sampleEmbeddingFilter === option.value
                  ? 'bg-emerald-600 text-white'
                  : 'bg-secondary text-muted-foreground hover:text-foreground',
              )}
            >
              {index === 0 && <Images className="h-3.5 w-3.5" />}
              {option.label}
            </button>
          ))}
        </div>
      </div>

      {isCanteen && (
        <div className="space-y-3 lg:hidden">
          {loading ? <p className="py-10 text-center text-sm text-muted-foreground">加载中…</p>
            : dishes.length === 0 ? <p className="py-10 text-center text-sm text-muted-foreground">暂无菜品，可调整筛选或新增菜品。</p>
              : dishes.map(dish => (
                <article key={dish.id} className="rounded-xl border border-border bg-card p-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-secondary text-muted-foreground">
                      {(dish.sample_images?.[0]?.image_url || dish.image_url) ? <img src={dish.sample_images?.[0]?.image_url || dish.image_url} alt="" loading="lazy" className="h-full w-full object-cover" /> : <Utensils className="h-6 w-6" />}
                    </div>
                    <div className="min-w-0 flex-1">
                      <h2 className="text-base font-semibold">{dish.name}</h2>
                      <div className="mt-2 flex flex-wrap gap-2 text-xs">
                        <span className={cn('rounded-full px-2 py-0.5', CATEGORY_COLORS[dish.category])}>{dish.category}</span>
                        {!dish.is_active && <span className="text-muted-foreground">已停用</span>}
                        <span className="text-muted-foreground">{dish.sample_image_count ? `${dish.sample_image_count} 张样图` : '待补样图'}</span>
                      </div>
                    </div>
                    <span className="shrink-0 font-mono text-lg font-medium">¥{dish.price.toFixed(2)}</span>
                  </div>
                  <div className="mt-4 flex gap-2 border-t border-border pt-3">
                    <button onClick={() => void openEdit(dish.id)} className="canteen-button flex-1 border border-border px-3 !text-sm" aria-label={`编辑${dish.name}`}><Edit2 className="h-4 w-4" />编辑</button>
                    {dish.is_active && !dish.sample_image_count && <button onClick={() => void openEdit(dish.id, 'samples')} className="canteen-button flex-1 border border-amber-200 bg-amber-50 px-3 !text-sm text-amber-800" aria-label={`为${dish.name}补拍照片`}><Camera className="h-4 w-4" />补拍照片</button>}
                    <button onClick={() => void toggleActive(dish)} className="canteen-button px-3 !text-sm text-muted-foreground" aria-label={`${dish.is_active ? '停用' : '启用'}${dish.name}`}>{dish.is_active ? '停用' : '启用'}</button>
                  </div>
                </article>
              ))}
        </div>
      )}

      <div className={cn('bg-card border border-border rounded-xl overflow-x-auto', isCanteen && 'hidden lg:block')}>
        <table className="data-table min-w-[640px]">
          <thead>
            <tr>
              <th>菜品名称</th>
              <th>分类</th>
              <th>单价</th>
              <th>能量<span className="normal-case font-normal ml-1 opacity-60">kcal</span></th>
              <th>蛋白质<span className="normal-case font-normal ml-1 opacity-60">g</span></th>
              <th>
                <span className="block">{isCanteen ? '菜品样图' : '样图向量'}</span>
                {!isCanteen && <span className="text-[10px] font-normal text-muted-foreground">当前：{retrievalPipelineLabel}</span>}
              </th>
              <th>状态</th>
              <th>更新时间</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr><td colSpan={9} className="text-center text-muted-foreground py-12">加载中...</td></tr>
            ) : dishes.length === 0 ? (
              <tr><td colSpan={9} className="text-center text-muted-foreground py-12">暂无数据</td></tr>
            ) : dishes.map(dish => (
              <tr key={dish.id} className={!dish.is_active ? 'opacity-40' : ''}>
                <td>
                  <span className="font-medium">{dish.name}</span>
                  {dish.description && <p className="text-xs text-muted-foreground mt-0.5 truncate max-w-48">{dish.description}</p>}
                  {localRecognitionModeEnabled && (
                    <p className="text-xs text-muted-foreground mt-1">样图 {dish.sample_image_count || 0} 张</p>
                  )}
                  {(dish.meal_slots || []).length > 0 ? (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {dish.meal_slots.map((slotKey) => (
                        <span key={slotKey} className="rounded-full bg-sky-50 px-2 py-0.5 text-[11px] text-sky-700">
                          {mealSlots.find((slot) => slot.key === slotKey)?.label || slotKey}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </td>
                <td>
                  <span className={cn('text-xs px-2 py-0.5 rounded-full font-medium', CATEGORY_COLORS[dish.category])}>{dish.category}</span>
                </td>
                <td><span className="font-mono">¥{dish.price.toFixed(2)}</span></td>
                <td><span className="font-mono">{dish.calories ?? '—'}</span></td>
                <td><span className="font-mono">{dish.protein ?? '—'}</span></td>
                <td>
                  <div className="flex flex-col items-start gap-1">
                    <span className={cn(
                      'rounded-full px-2 py-0.5 text-xs font-medium',
                      EMBEDDING_STATUS_COLORS[dish.sample_embedding_status || 'none'],
                    )}>
                      {isCanteen ? ((dish.sample_image_count || 0) > 0 ? `${dish.sample_image_count} 张样图` : '待补样图') : DISH_EMBEDDING_STATUS_LABELS[dish.sample_embedding_status || 'none']}
                    </span>
                    {!isCanteen && (dish.sample_image_count || 0) > 0 && (
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {dish.sample_embedding_pipeline === 'visual' ? '纯视觉' : 'Qwen3-VL'} · {dish.sample_embedding_ready_count || 0}/{dish.sample_image_count || 0} 已就绪
                        {(dish.sample_embedding_failed_count || 0) > 0 ? ` · ${dish.sample_embedding_failed_count} 失败` : ''}
                      </span>
                    )}
                  </div>
                </td>
                <td>
                  <span className={cn('text-xs', dish.is_active ? 'text-health-green' : 'text-muted-foreground')}>
                    {dish.is_active ? '启用' : '停用'}
                  </span>
                </td>
                <td className="text-xs text-muted-foreground font-mono">{fmtDate(dish.updated_at)}</td>
                <td>
                  <div className="flex items-center gap-1">
                    <button onClick={() => void openEdit(dish.id)} className="p-1.5 hover:bg-secondary rounded-md transition-colors">
                      <Edit2 className="w-3.5 h-3.5 text-muted-foreground" />
                    </button>
                    <button onClick={() => toggleActive(dish)} className="p-1.5 hover:bg-secondary rounded-md transition-colors">
                      <Trash2 className="w-3.5 h-3.5 text-muted-foreground" />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <DataPagination
          page={page}
          totalPages={totalPages}
          totalItems={total}
          onPageChange={setPage}
          className="mt-4"
          ariaLabel="菜品分页"
        />
      )}

      {mobileCanteen && <details className="mt-6 rounded-xl border border-border bg-card text-sm">
        <summary className="cursor-pointer px-4 py-4 text-muted-foreground">导入与批量操作</summary>
        <div className="grid grid-cols-2 gap-3 border-t border-border p-4">
          <button onClick={() => handleDownloadTemplate()} className="canteen-button border border-border !text-sm"><Download className="h-4 w-4" />下载模板</button>
          <button onClick={() => handleDownloadTemplate(true)} className="canteen-button border border-border !text-sm"><Download className="h-4 w-4" />导出档案</button>
          <label className="canteen-button cursor-pointer border border-border !text-sm"><Upload className="h-4 w-4" />{importing ? '导入中…' : '导入表格'}<input type="file" accept=".xlsx,.xls" onChange={handleImportFile} disabled={importing} className="sr-only" /></label>
          <label className="canteen-button cursor-pointer border border-border !text-sm"><FileArchive className="h-4 w-4" />{importingZip ? '导入中…' : '导入 ZIP'}<input type="file" accept=".zip" onChange={handleImportZipFile} disabled={importingZip} className="sr-only" /></label>
          <button onClick={openBatchAnalyzeDialog} disabled={batchAnalyzing} className="canteen-button border border-border !text-sm"><Wand2 className="h-4 w-4" />{batchAnalyzing ? '分析中…' : '批量营养分析'}</button>
        </div>
      </details>}

      {showModal && (mobileCanteen ? <MobileDishEditor editing={Boolean(editing)} form={form} setForm={setForm} mealSlots={mealSlots}
        saving={saving} analyzing={analyzing} onAnalyze={() => void handleAnalyze()} onSave={() => void save()} onClose={resetModalState}
        suspended={Boolean(sampleCropEditor) || showConfirmModal}
        focusPhotos={activeModalTab === 'samples'} onDescription={(value) => {
          const parsed = parseStructuredDescription(value)
          setVisualSummary(parsed.summary)
          setStructuredDescription(parsed.details)
          setForm((current) => ({ ...current, description: value }))
        }}
        photos={{ pending: pendingSampleImages, existing: existingSampleImages, onSelect: handleSelectSampleImages,
          onRemove: removePendingSampleImage, onDelete: (id) => void deleteExistingSampleImage(id), deletingId: deletingImageId,
          onCropPending: openPendingSampleCropEditor, onCropExisting: openExistingSampleCropEditor }} /> : (
        <div className="fixed inset-0 bg-black/60 z-50 flex items-center justify-center p-4">
          <div className="bg-white border border-border rounded-xl w-full max-w-3xl shadow-xl animate-fade-in max-h-[90vh] flex flex-col">
            <div className="flex items-center justify-between p-5 border-b border-border">
              <h3 className="font-medium">{editing ? '编辑菜品' : '新增菜品'}</h3>
              <button onClick={resetModalState} disabled={saving} aria-label="关闭菜品编辑" className="p-1 hover:bg-secondary rounded-md disabled:opacity-50"><X className="w-4 h-4" /></button>
            </div>
            <Tabs.Root value={activeModalTab} onValueChange={setActiveModalTab} className="flex min-h-0 flex-1 flex-col">
              <div className="border-b border-border px-5 pt-4">
                <Tabs.List className="flex gap-2">
                  {[
                    { value: 'basic', label: '基础信息' },
                    { value: 'nutrition', label: '营养成分' },
                    { value: 'samples', label: isCanteen || !localRecognitionModeEnabled ? '菜品样图' : `${retrievalPipeline === 'visual' ? '纯视觉' : 'Qwen3-VL'} 样图`, count: existingSampleImages.length + pendingSampleImages.length },
                  ].map(tab => (
                    <Tabs.Trigger
                      key={tab.value}
                      value={tab.value}
                      className="inline-flex items-center gap-2 rounded-t-lg border border-transparent px-3 py-2 text-sm text-muted-foreground transition-colors data-[state=active]:border-border data-[state=active]:border-b-white data-[state=active]:bg-white data-[state=active]:text-foreground"
                    >
                      <span>{tab.label}</span>
                      {typeof tab.count === 'number' && (
                        <span className="rounded-full bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground">
                          {tab.count}
                        </span>
                      )}
                    </Tabs.Trigger>
                  ))}
                </Tabs.List>
              </div>

              <div className="min-h-0 flex-1 overflow-y-auto p-5">
                <Tabs.Content value="basic" className="space-y-5 focus:outline-none">
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <div className="md:col-span-2">
                      <p className="text-xs font-medium text-muted-foreground">菜品名称 * / 每份重量</p>
                      <div className="mt-1 flex flex-col gap-2 sm:flex-row">
                        <input
                          value={form.name}
                          onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
                          className="flex-1 px-3 py-2 text-sm bg-background border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20"
                        />
                        <div className="flex items-center gap-1 px-2 bg-secondary rounded-lg border border-border sm:w-[92px]">
                          <input
                            type="number"
                            aria-label="每份重量（克）"
                            value={form.weight}
                            onChange={e => setForm(f => ({ ...f, weight: e.target.value }))}
                            className="w-full text-sm bg-transparent text-right focus:outline-none"
                            placeholder="100"
                          />
                          <span className="text-xs text-muted-foreground">g</span>
                        </div>
                        <button
                          onClick={handleAnalyze}
                          disabled={analyzing || !form.name.trim()}
                          className="flex items-center justify-center gap-1.5 px-3 py-2 text-sm bg-purple-100 text-purple-700 rounded-lg hover:bg-purple-200 transition-colors disabled:opacity-50 whitespace-nowrap"
                        >
                          <Sparkles className="w-4 h-4" />
                          {analyzing ? '分析中...' : 'AI分析'}
                        </button>
                      </div>
                    </div>

                    <div className="md:col-span-2">
                      <label className="text-xs font-medium text-muted-foreground">配菜描述（选填）</label>
                      <textarea
                        value={form.ingredients}
                        onChange={e => setForm(f => ({ ...f, ingredients: e.target.value }))}
                        rows={2}
                        placeholder="描述菜品的主要食材、配菜组成，例如：红烧肉配土豆、青菜炒香菇。可用于更精确的营养成分分析..."
                        className="mt-1 w-full px-3 py-2 text-sm bg-background border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20 resize-none"
                      />
                      <p className="mt-1 text-xs text-muted-foreground">填写每份重量，AI 将按该重量估算一份的营养成分。</p>
                    </div>

                    <div>
                      <label className="text-xs font-medium text-muted-foreground">分类 *</label>
                      <select
                        value={form.category}
                        onChange={e => setForm(f => ({ ...f, category: e.target.value }))}
                        className="mt-1 w-full px-3 py-2 text-sm bg-background border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20"
                      >
                        {CATEGORIES.map(item => <option key={item}>{item}</option>)}
                      </select>
                    </div>

                    <div>
                      <label className="text-xs font-medium text-muted-foreground">单价(元) *</label>
                      <input
                        type="number"
                        value={form.price}
                        onChange={e => setForm(f => ({ ...f, price: e.target.value }))}
                        className="mt-1 w-full px-3 py-2 text-sm bg-background border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20"
                      />
                    </div>

                    <div className="md:col-span-2"><DishTagsEditor value={form} onChange={patch => setForm(current => ({ ...current, ...patch }))} /></div>
                    {([
                      { field: 'resident_meal_slots', label: '常驻餐次', description: '新日期菜单默认选中这些餐次的常驻菜品，当天可取消；已有菜单不受影响。缺少样图时需先补图。' },
                      { field: 'meal_slots', label: '适用餐次', description: '被设置为固定菜品池的餐次，会召回这里勾选的全部启用菜品。' },
                    ] as const).map(({ field, label, description }) => (
                      <div key={field} className="md:col-span-2">
                        <span className="text-xs font-medium text-muted-foreground">{label}</span>
                        <p className="mt-1 text-xs text-muted-foreground">{description}</p>
                        <div className="mt-2 flex flex-wrap gap-2">
                          {mealSlots.map((slot) => {
                            const checked = form[field].includes(slot.key)
                            return (
                              <label
                                key={slot.key}
                                className={cn(
                                  'flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm transition-colors',
                                  checked ? 'border-sky-300 bg-sky-50 text-sky-800' : 'border-border bg-background text-muted-foreground hover:bg-secondary/50',
                                )}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => setForm((current) => ({
                                    ...current,
                                    [field]: checked
                                      ? current[field].filter((key) => key !== slot.key)
                                      : [...current[field], slot.key],
                                  }))}
                                  className="h-4 w-4 rounded border-border"
                                />
                                {slot.label}
                              </label>
                            )
                          })}
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="rounded-xl border border-border bg-secondary/20 p-4">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <label className="text-xs font-medium text-muted-foreground">视觉描述（复用 description 字段）</label>
                        <p className="mt-1 text-xs text-muted-foreground">下面的摘要和结构化特征会自动拼成一个 description 文本保存，不新增数据库字段。</p>
                      </div>
                      <label className="flex items-center gap-1.5 text-xs text-purple-600 cursor-pointer hover:text-purple-700 transition-colors whitespace-nowrap">
                        <ImagePlus className="w-3.5 h-3.5" />
                        {generatingDesc ? '生成中...' : '上传图片生成'}
                        <input
                          ref={descImageInputRef}
                          type="file"
                          accept="image/jpeg,image/png,image/webp"
                          onChange={handleGenerateDescription}
                          className="hidden"
                          disabled={generatingDesc}
                        />
                      </label>
                    </div>
                    <textarea
                      value={visualSummary}
                      onChange={e => {
                        const nextSummary = e.target.value
                        setVisualSummary(nextSummary)
                        setForm(f => ({ ...f, description: buildStructuredDescription(nextSummary, structuredDescription) }))
                      }}
                      rows={4}
                      placeholder="先写一段简洁视觉摘要，例如：红烧排骨呈深红褐色，排骨块较大，表面有油亮酱汁，常配土豆块和青椒。"
                      className="mt-3 w-full px-3 py-2 text-sm bg-white border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20 resize-none"
                    />
                    {generatedDescriptionItems.length > 1 && (
                      <div className="mt-4 rounded-lg border border-blue-200 bg-blue-50/80 p-3">
                        <p className="text-xs font-medium text-blue-700">
                          当前图片识别到 {generatedDescriptionItems.length} 道菜，请选择当前菜品对应的一条描述写入表单。
                        </p>
                        <div className="mt-3 space-y-2">
                          {generatedDescriptionItems.map((item, index) => (
                            <div
                              key={`generated-description-${index}-${item.position}-${item.description}`}
                              className="rounded-lg border border-blue-100 bg-white px-3 py-3"
                            >
                              <div className="flex items-start justify-between gap-3">
                                <div className="min-w-0 flex-1">
                                  <p className="text-xs font-medium text-blue-700">
                                    菜品 {index + 1}
                                    {item.position ? ` · ${item.position}` : ''}
                                  </p>
                                  <p className="mt-1 text-sm text-foreground whitespace-pre-wrap break-words">
                                    {item.description || '无摘要描述'}
                                  </p>
                                  {item.notes && (
                                    <p className="mt-1 text-xs text-muted-foreground whitespace-pre-wrap break-words">
                                      备注：{item.notes}
                                    </p>
                                  )}
                                </div>
                                <button
                                  type="button"
                                  onClick={() => applyGeneratedDescription(item)}
                                  className="shrink-0 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-blue-700"
                                >
                                  使用这条
                                </button>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                    <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
                      {STRUCTURED_DESCRIPTION_FIELDS.map(field => (
                        <div key={field.key}>
                          <label className="text-xs font-medium text-muted-foreground">{field.label}</label>
                          <input
                            value={structuredDescription[field.key]}
                            onChange={e => {
                              const nextValue = e.target.value
                              setStructuredDescription(prev => {
                                const next = { ...prev, [field.key]: nextValue }
                                setForm(current => ({ ...current, description: buildStructuredDescription(visualSummary, next) }))
                                return next
                              })
                            }}
                            placeholder={field.placeholder}
                            className="mt-1 w-full px-3 py-2 text-sm bg-white border border-border rounded-lg focus:outline-none focus:ring-1 focus:ring-foreground/20"
                          />
                        </div>
                      ))}
                    </div>
                    <div className="mt-4">
                      <label className="text-xs font-medium text-muted-foreground">菜品描述预览</label>
                      <textarea
                        value={composedDescription}
                        readOnly
                        rows={Math.max(4, composedDescription ? composedDescription.split('\n').length : 4)}
                        className="mt-1 w-full px-3 py-2 text-sm bg-slate-50 border border-border rounded-lg text-muted-foreground focus:outline-none resize-none"
                      />
                    </div>
                  </div>
                </Tabs.Content>

                <Tabs.Content value="nutrition" className="space-y-4 focus:outline-none">
                  <div className="flex items-center justify-between rounded-xl border border-border bg-secondary/20 px-4 py-3">
                    <div>
                      <p className="text-xs font-medium text-muted-foreground">能量与营养成分</p>
                      <p className="mt-1 text-xs text-muted-foreground">AI 按填写的每份重量估算。手动录入请填整份总量，报告直接汇总录入值。</p>
                      {editing && <p className="mt-1 text-xs text-muted-foreground">请核对已有数值是否对应当前份量。</p>}
                    </div>
                    <button
                      onClick={handleAnalyze}
                      disabled={analyzing || !form.name.trim()}
                      className="flex items-center gap-1.5 px-3 py-2 text-sm bg-purple-100 text-purple-700 rounded-lg hover:bg-purple-200 transition-colors disabled:opacity-50 whitespace-nowrap"
                    >
                      <Sparkles className="w-4 h-4" />
                      {analyzing ? '分析中...' : '重新分析'}
                    </button>
                  </div>

                  <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                    {[
                      ...NUTRITION_FIELDS,
                    ].map(({ key, label, unit }) => (
                      <div key={key} className="rounded-lg border border-border bg-white p-3">
                        <label className="text-xs text-muted-foreground">{label} {unit}</label>
                        <input
                          type="number"
                          value={form[key]}
                          onChange={e => setForm(f => ({ ...f, [key]: e.target.value }))}
                          className="mt-2 w-full px-2 py-2 text-sm bg-background border border-border rounded-md focus:outline-none focus:ring-1 focus:ring-foreground/20"
                        />
                      </div>
                    ))}
                  </div>
                </Tabs.Content>

                <Tabs.Content value="samples" className="focus:outline-none">
                  <div className="space-y-4 rounded-[24px] border border-border bg-[linear-gradient(180deg,rgba(249,251,250,0.98),rgba(242,247,244,0.96))] p-4 shadow-[0_18px_40px_rgba(15,23,42,0.06)]">
                    <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
                      <div className="space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-foreground px-3 py-1 text-[11px] font-medium text-background">
                            <Images className="h-3.5 w-3.5" />
                            {isCanteen || !localRecognitionModeEnabled ? '菜品样图' : `${retrievalPipelineLabel}样图向量`}
                          </span>
                          <span className="rounded-full border border-border bg-white/90 px-3 py-1 text-[11px] font-medium text-muted-foreground">
                            {totalSampleImages} / {MAX_SAMPLE_IMAGES}
                          </span>
                          <span className="rounded-full border border-border bg-white/90 px-3 py-1 text-[11px] font-medium text-muted-foreground">
                            剩余 {remainingSampleSlots}
                          </span>
                        </div>
                        <p className="text-sm text-muted-foreground">
                          {isCanteen || !localRecognitionModeEnabled ? '上传清晰的菜品照片，可先裁剪再保存。' : `当前统计与重建均使用 ${retrievalPipelineLabel} 模式；新图和已入库样图都可以先裁剪再保存。`}
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <div className="rounded-full bg-white/90 px-3 py-1 text-[11px] text-muted-foreground shadow-sm">
                          待上传会在底部保存时一并提交
                        </div>
                        <label className={cn(
                          'inline-flex items-center justify-center gap-2 rounded-xl px-3 py-2.5 text-sm transition-colors',
                          remainingSampleSlots > 0
                            ? 'cursor-pointer bg-foreground text-background hover:bg-foreground/90'
                            : 'cursor-not-allowed bg-secondary text-muted-foreground',
                        )}>
                          <ImagePlus className="h-4 w-4" />
                          {remainingSampleSlots > 0 ? '添加样图' : '样图已达上限'}
                          <input
                            ref={sampleImagesInputRef}
                            type="file"
                            accept="image/jpeg,image/png,image/webp"
                            multiple
                            onChange={handleSelectSampleImages}
                            className="hidden"
                            disabled={remainingSampleSlots <= 0}
                          />
                        </label>
                      </div>
                    </div>

                    <div className={cn("grid gap-2 sm:grid-cols-2 xl:grid-cols-4", isCanteen && "hidden")}>
                      {[
                        {
                          label: '已就绪',
                          value: readySampleCount,
                          sub: '可检索',
                          icon: CheckCircle2,
                          tone: 'bg-green-50 text-green-700 border-green-100',
                        },
                        {
                          label: '生成中',
                          value: processingSampleCount,
                          sub: '等待 embedding',
                          icon: RefreshCw,
                          tone: 'bg-blue-50 text-blue-700 border-blue-100',
                        },
                        {
                          label: '待生成 / 上传',
                          value: pendingSampleCount,
                          sub: '尚未可检索',
                          icon: Clock3,
                          tone: 'bg-amber-50 text-amber-700 border-amber-100',
                        },
                        {
                          label: '失败',
                          value: failedSampleCount,
                          sub: '建议重裁剪',
                          icon: AlertTriangle,
                          tone: 'bg-red-50 text-red-700 border-red-100',
                        },
                      ].map(({ label, value, sub, icon: Icon, tone }) => (
                        <div key={label} className={cn('rounded-[16px] border px-4 py-3', tone)}>
                          <div className="flex items-center justify-between gap-3">
                            <div>
                              <p className="text-[11px] font-medium uppercase tracking-[0.16em] opacity-70">{label}</p>
                              <p className="mt-1.5 text-2xl font-semibold">{value}</p>
                            </div>
                            <Icon className={cn('h-5 w-5', label === '生成中' && value > 0 && 'animate-spin')} />
                          </div>
                          <p className="mt-1 text-[11px] opacity-80">{sub}</p>
                        </div>
                      ))}
                    </div>

                    {pendingSampleImages.length > 0 && (
                      <section className="rounded-[20px] border border-amber-200 bg-[linear-gradient(180deg,rgba(255,251,235,0.98),rgba(255,247,214,0.9))] p-4">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <p className="text-sm font-semibold text-amber-900">待上传</p>
                            <span className="rounded-full bg-white/90 px-2.5 py-1 text-[11px] font-medium text-amber-700">
                              {pendingSampleImages.length} 张
                            </span>
                          </div>
                          <p className="text-[11px] text-amber-800/80">可先裁剪，保存菜品时一并上传。</p>
                        </div>
                        <div className="mt-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
                          {pendingSampleImages.map(image => (
                            <article
                              key={`pending-${image.id}`}
                              className="overflow-hidden rounded-[18px] border border-amber-200 bg-white shadow-[0_12px_30px_rgba(245,158,11,0.08)]"
                            >
                              <div className="relative aspect-[0.96] overflow-hidden bg-secondary">
                                <img src={image.previewUrl} alt={image.file.name} className="h-full w-full object-cover transition-transform duration-300 hover:scale-[1.03]" />
                                <div className="absolute left-3 top-3 flex flex-wrap gap-1.5">
                                  <span className="rounded-full bg-amber-500 px-2 py-1 text-[10px] font-medium text-white">
                                    待上传
                                  </span>
                                  {image.edited && (
                                    <span className="rounded-full bg-black/70 px-2 py-1 text-[10px] font-medium text-white">
                                      已裁剪
                                    </span>
                                  )}
                                </div>
                              </div>
                              <div className="space-y-3 p-3">
                                <div>
                                  <p className="truncate text-xs font-medium text-foreground">{image.file.name}</p>
                                  <p className="mt-1 text-[11px] text-muted-foreground">
                                    {(image.file.size / 1024 / 1024).toFixed(2)} MB
                                  </p>
                                </div>
                                <div className="grid grid-cols-2 gap-2">
                                  <button
                                    type="button"
                                    onClick={() => openPendingSampleCropEditor(image.id)}
                                    className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-200 px-3 py-2 text-xs font-medium text-amber-800 transition-colors hover:bg-amber-50"
                                  >
                                    <Crop className="h-3.5 w-3.5" />
                                    裁剪
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => removePendingSampleImage(image.id)}
                                    className="rounded-xl border border-red-200 px-3 py-2 text-xs font-medium text-red-700 transition-colors hover:bg-red-50"
                                  >
                                    移除
                                  </button>
                                </div>
                              </div>
                            </article>
                          ))}
                        </div>
                      </section>
                    )}

                    <section className="rounded-[20px] border border-border bg-white/92 p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <p className="text-sm font-semibold text-foreground">已入库样图</p>
                          <span className="rounded-full bg-secondary px-2.5 py-1 text-[11px] text-muted-foreground">
                            {existingSampleImages.length} 张
                          </span>
                        </div>
                        <p className="text-[11px] text-muted-foreground">支持再次裁剪，保存后自动更新。</p>
                      </div>

                      {existingSampleImages.length > 0 ? (
                        <div className="mt-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
                          {existingSampleImages.map(image => (
                            <article
                              key={`existing-${image.id}`}
                              className="group overflow-hidden rounded-[18px] border border-border bg-[linear-gradient(180deg,rgba(255,255,255,1),rgba(248,250,249,0.96))] shadow-[0_14px_30px_rgba(15,23,42,0.05)] transition-transform duration-200 hover:-translate-y-0.5"
                            >
                              <div className="relative aspect-[0.96] overflow-hidden bg-secondary">
                                {image.image_url ? (
                                  <img
                                    src={image.image_url}
                                    alt={image.original_filename || `样图-${image.id}`}
                                    className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.04]"
                                  />
                                ) : (
                                  <div className="flex h-full w-full items-center justify-center text-xs text-muted-foreground">无预览</div>
                                )}
                                <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/60 via-black/10 to-transparent p-3 pt-8">
                                  <div className="flex flex-wrap items-center gap-2">
                                    <span className={cn('rounded-full px-2 py-1 text-[10px] font-medium', EMBEDDING_STATUS_COLORS[getEmbeddingStatus(image, retrievalPipeline)] || 'bg-secondary text-muted-foreground')}>
                                      {isCanteen ? '已上传' : EMBEDDING_STATUS_LABELS[getEmbeddingStatus(image, retrievalPipeline)] || getEmbeddingStatus(image, retrievalPipeline)}
                                    </span>
                                    {image.is_cover && (
                                      <span className="rounded-full bg-white/90 px-2 py-1 text-[10px] font-medium text-slate-700">
                                        封面
                                      </span>
                                    )}
                                  </div>
                                </div>
                              </div>
                              <div className="space-y-3 p-3">
                                <div>
                                  <p className="truncate text-xs font-medium text-foreground">
                                    {image.original_filename || `样图 ${image.id}`}
                                  </p>
                                  <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-muted-foreground">
                                    <span>排序 #{image.sort_order}</span>
                                    {getEmbeddingUpdatedAt(image, retrievalPipeline) && <span>{fmtDate(getEmbeddingUpdatedAt(image, retrievalPipeline))}</span>}
                                  </div>
                                  {!isCanteen && getEmbeddingError(image, retrievalPipeline) && (
                                    <p className="mt-2 line-clamp-2 text-[11px] text-red-600">
                                      {getEmbeddingError(image, retrievalPipeline)}
                                    </p>
                                  )}
                                </div>
                                <div className="grid grid-cols-2 gap-2">
                                  <button
                                    type="button"
                                    onClick={() => openExistingSampleCropEditor(image)}
                                    disabled={!image.image_url}
                                    className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-border px-3 py-2 text-xs font-medium text-foreground transition-colors hover:bg-secondary disabled:opacity-50"
                                  >
                                    <Crop className="h-3.5 w-3.5" />
                                    裁剪
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => deleteExistingSampleImage(image.id)}
                                    disabled={deletingImageId === image.id}
                                    className="rounded-xl border border-red-200 px-3 py-2 text-xs font-medium text-red-700 transition-colors hover:bg-red-50 disabled:opacity-50"
                                  >
                                    {deletingImageId === image.id ? '删除中...' : '删除'}
                                  </button>
                                </div>
                              </div>
                            </article>
                          ))}
                        </div>
                      ) : (
                        <div className="mt-4 rounded-[18px] border border-dashed border-border bg-secondary/25 px-4 py-10 text-center">
                          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-white text-muted-foreground shadow-sm">
                            <Inbox className="h-5 w-5" />
                          </div>
                          <p className="mt-4 text-sm font-medium text-foreground">当前还没有已入库样图</p>
                          <p className="mt-1 text-xs text-muted-foreground">
                            先补几张清晰、稳定、真实场景的样图。
                          </p>
                        </div>
                      )}
                    </section>
                  </div>
                </Tabs.Content>
              </div>
            </Tabs.Root>
            <div className="flex gap-3 p-5 border-t border-border">
              <button onClick={resetModalState} disabled={saving} className="flex-1 px-4 py-2 text-sm bg-secondary rounded-lg hover:bg-secondary/80 transition-colors disabled:opacity-50">{returnTo ? '取消并返回菜单' : '取消'}</button>
              <button onClick={save} disabled={saving} className="flex-1 px-4 py-2 text-sm bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition-colors disabled:opacity-50">
                {saving ? '保存中...' : '保存'}
              </button>
            </div>
          </div>
        </div>
      ))}

      {sampleCropEditor && (
        <div className={cn('fixed inset-0 z-[70] flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm', mobileCanteen && 'canteen-mobile !p-2')}>
          <div className="flex max-h-[96dvh] w-full max-w-5xl flex-col overflow-hidden rounded-[24px] border border-white/10 bg-[#0f172a] text-white shadow-[0_24px_80px_rgba(15,23,42,0.45)]">
            <div className="flex items-center justify-between border-b border-white/10 px-5 py-4">
              <div>
                <h3 className="text-sm font-semibold">{isCanteen ? '裁剪菜品照片' : '裁剪 Embedding 样图'}</h3>
                <p className="mt-1 text-xs text-white/65">{mobileCanteen ? '拖动边框调整范围，保留完整菜品。' : '拖动图片调整主体位置，保存后会覆盖当前样图。'}</p>
              </div>
              <button
                type="button"
                onClick={() => setSampleCropEditor(null)}
                disabled={savingSampleCrop}
                aria-label="关闭裁剪"
                className={cn('rounded-full p-2 text-white/70 transition-colors hover:bg-white/10 hover:text-white', mobileCanteen && 'canteen-icon-button shrink-0')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid min-h-0 flex-1 gap-0 overflow-y-auto lg:grid-cols-[minmax(0,1fr)_320px]">
              <div className="flex min-h-0 items-center justify-center bg-[radial-gradient(circle_at_top,rgba(59,130,246,0.18),transparent_42%),linear-gradient(180deg,rgba(15,23,42,1),rgba(2,6,23,1))] p-5">
                <div
                  ref={sampleCropFrameRef}
                  className="relative aspect-square w-full max-w-[720px] overflow-hidden rounded-[28px] border border-white/10 bg-black/35 shadow-[0_22px_60px_rgba(2,6,23,0.45)] touch-none"
                  onPointerMove={handleSampleCropPointerMove}
                  onPointerUp={handleSampleCropPointerUp}
                  onPointerCancel={handleSampleCropPointerUp}
                >
                  <img
                    ref={sampleCropImageRef}
                    src={sampleCropEditor.imageUrl}
                    alt={sampleCropEditor.filename}
                    onLoad={resetSampleCropViewport}
                    className="absolute left-1/2 top-1/2 max-w-none select-none"
                    style={{
                      width: sampleCropMetrics ? `${sampleCropMetrics.displayWidth}px` : '100%',
                      height: sampleCropMetrics ? `${sampleCropMetrics.displayHeight}px` : '100%',
                      transform: `translate(calc(-50% + ${sampleCropEditor.offsetX}px), calc(-50% + ${sampleCropEditor.offsetY}px))`,
                      willChange: 'transform',
                    }}
                    draggable={false}
                  />
                  <div className="pointer-events-none absolute inset-0 border-[10px] border-black/35" />
                  <div
                    className="absolute border border-white/85 bg-transparent shadow-[0_0_0_9999px_rgba(2,6,23,0.38)]"
                    style={{
                      left: `${sampleCropEditor.cropRect.x}px`,
                      top: `${sampleCropEditor.cropRect.y}px`,
                      width: `${sampleCropEditor.cropRect.width}px`,
                      height: `${sampleCropEditor.cropRect.height}px`,
                    }}
                  >
                    <div
                      className="absolute inset-0 cursor-move"
                      onPointerDown={handleSampleCropPointerDown}
                    />
                    {([
                      ['nw', 'left-0 top-0 -translate-x-1/2 -translate-y-1/2 cursor-nwse-resize'],
                      ['ne', 'right-0 top-0 translate-x-1/2 -translate-y-1/2 cursor-nesw-resize'],
                      ['sw', 'left-0 bottom-0 -translate-x-1/2 translate-y-1/2 cursor-nesw-resize'],
                      ['se', 'right-0 bottom-0 translate-x-1/2 translate-y-1/2 cursor-nwse-resize'],
                    ] as const).map(([handle, positionClass]) => (
                      <div
                        key={handle}
                        className={cn(
                          'absolute h-4 w-4 rounded-full border-2 border-slate-900 bg-white shadow-sm',
                          positionClass,
                        )}
                        onPointerDown={event => handleSampleCropHandlePointerDown(handle, event)}
                      />
                    ))}
                  </div>
                  <div className="pointer-events-none absolute inset-x-0 top-1/2 h-px -translate-y-1/2 bg-white/20" />
                  <div className="pointer-events-none absolute left-1/2 top-0 h-full w-px -translate-x-1/2 bg-white/20" />
                </div>
              </div>

              <div className="flex flex-col gap-5 border-t border-white/10 bg-white/[0.04] p-5 lg:border-l lg:border-t-0">
                <div className={cn('rounded-[20px] border border-white/10 bg-white/[0.03] p-4', mobileCanteen && 'hidden')}>
                  <p className="truncate text-sm font-medium text-white">{sampleCropEditor.filename}</p>
                  <div className="mt-3 flex flex-wrap gap-2 text-[11px] text-white/65">
                    <span className="rounded-full bg-white/10 px-2.5 py-1">
                      {sampleCropEditor.kind === 'pending' ? '待上传样图' : '已入库样图'}
                    </span>
                    <span className="rounded-full bg-white/10 px-2.5 py-1">拖动裁剪框</span>
                    <span className="rounded-full bg-white/10 px-2.5 py-1">拉四角调大小</span>
                  </div>
                </div>

                <div className="space-y-4 rounded-[20px] border border-white/10 bg-white/[0.03] p-4">
                  <div>
                    <div className="mb-2 flex items-center justify-between text-xs text-white/70">
                      <span className="inline-flex items-center gap-1.5">
                        <ZoomIn className="h-3.5 w-3.5" />
                        缩放
                      </span>
                      <span>{sampleCropEditor.zoom.toFixed(2)}x</span>
                    </div>
                    <input
                      type="range"
                      aria-label="缩放照片"
                      min={SAMPLE_CROP_MIN_ZOOM}
                      max={SAMPLE_CROP_MAX_ZOOM}
                      step="0.01"
                      value={sampleCropEditor.zoom}
                      onChange={e => handleSampleCropZoomChange(Number(e.target.value))}
                      className="w-full accent-white"
                    />
                  </div>

                  <div className={cn(mobileCanteen && 'hidden')}>
                    <div className="mb-2 flex items-center justify-between text-xs text-white/70">
                      <span className="inline-flex items-center gap-1.5">
                        <Move className="h-3.5 w-3.5" />
                        水平
                      </span>
                      <span>{Math.round(sampleCropEditor.offsetX)} px</span>
                    </div>
                    <input
                      type="range"
                      aria-label="水平移动照片"
                      min={sampleCropMetrics ? -sampleCropMetrics.maxOffsetX : 0}
                      max={sampleCropMetrics ? sampleCropMetrics.maxOffsetX : 0}
                      step="1"
                      value={sampleCropEditor.offsetX}
                      onChange={e => setSampleCropEditor(prev => prev ? { ...prev, offsetX: Number(e.target.value) } : prev)}
                      className="w-full accent-white"
                    />
                  </div>

                  <div className={cn(mobileCanteen && 'hidden')}>
                    <div className="mb-2 flex items-center justify-between text-xs text-white/70">
                      <span className="inline-flex items-center gap-1.5">
                        <Move className="h-3.5 w-3.5" />
                        垂直
                      </span>
                      <span>{Math.round(sampleCropEditor.offsetY)} px</span>
                    </div>
                    <input
                      type="range"
                      aria-label="垂直移动照片"
                      min={sampleCropMetrics ? -sampleCropMetrics.maxOffsetY : 0}
                      max={sampleCropMetrics ? sampleCropMetrics.maxOffsetY : 0}
                      step="1"
                      value={sampleCropEditor.offsetY}
                      onChange={e => setSampleCropEditor(prev => prev ? { ...prev, offsetY: Number(e.target.value) } : prev)}
                      className="w-full accent-white"
                    />
                  </div>
                </div>

                <div className={cn('rounded-[20px] border border-white/10 bg-white/[0.03] p-4 text-xs leading-relaxed text-white/65', mobileCanteen && 'hidden')}>
                  重新裁剪会覆盖当前样图内容，保存后会自动更新。
                </div>

                <div className="mt-auto flex gap-3">
                  <button
                    type="button"
                    onClick={resetSampleCropViewport}
                    className="flex-1 rounded-xl border border-white/15 px-4 py-2.5 text-sm text-white/80 transition-colors hover:bg-white/10 hover:text-white"
                  >
                    复位
                  </button>
                  <button
                    type="button"
                    onClick={handleSaveSampleCrop}
                    disabled={savingSampleCrop}
                    className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-white px-4 py-2.5 text-sm font-medium text-slate-900 transition-colors hover:bg-white/90 disabled:opacity-60"
                  >
                    <Crop className="h-4 w-4" />
                    {savingSampleCrop ? '保存中...' : '保存裁剪'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {confusionReport && (
        <DishConfusionReportDialog
          report={confusionReport}
          onClose={() => setConfusionReport(null)}
          onInspectDish={inspectDishFromConfusionReport}
        />
      )}

      <Dialog.Root open={showBatchAnalyzeDialog} onOpenChange={setShowBatchAnalyzeDialog}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/60" />
          <Dialog.Content className={cn('fixed left-1/2 top-1/2 z-50 w-[calc(100%_-_2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border bg-white shadow-xl', isCanteen && 'canteen-mobile')}>
            <div className="p-5">
              <div className="flex items-center justify-between gap-3">
                <Dialog.Title className="font-semibold">一键分析菜品</Dialog.Title>
                <Dialog.Close aria-label="关闭分析选项" className="rounded-lg p-2 text-muted-foreground hover:bg-secondary">
                  <X className="h-4 w-4" />
                </Dialog.Close>
              </div>
              <Dialog.Description className="mt-1 text-sm text-muted-foreground">
                批量分析按各菜品录入的每份重量估算营养。请选择分析范围。
              </Dialog.Description>
              <fieldset className="mt-5 space-y-3">
                <legend className="sr-only">分析范围</legend>
                <label className={cn('flex cursor-pointer items-start gap-3 rounded-lg border p-4 transition-colors', !batchOverwrite ? 'border-primary bg-primary/5' : 'border-border hover:bg-secondary/50')}>
                  <input type="radio" name="batch-analysis-scope" checked={!batchOverwrite} onChange={() => setBatchOverwrite(false)} className="mt-1 accent-primary" aria-label="仅分析未分析菜品" aria-describedby="batch-analysis-missing-description" />
                  <span>
                    <span className="block text-sm font-medium">仅分析未分析菜品</span>
                    <span id="batch-analysis-missing-description" className="mt-1 block text-xs leading-relaxed text-muted-foreground">分析营养数据缺失或不完整的启用菜品，保留营养数据完整的菜品。</span>
                  </span>
                </label>
                <label className={cn('flex cursor-pointer items-start gap-3 rounded-lg border p-4 transition-colors', batchOverwrite ? 'border-primary bg-primary/5' : 'border-border hover:bg-secondary/50')}>
                  <input type="radio" name="batch-analysis-scope" checked={batchOverwrite} onChange={() => setBatchOverwrite(true)} className="mt-1 accent-primary" aria-label="覆盖全部重新分析" aria-describedby="batch-analysis-overwrite-description" />
                  <span>
                    <span className="block text-sm font-medium">覆盖全部重新分析</span>
                    <span id="batch-analysis-overwrite-description" className="mt-1 block text-xs leading-relaxed text-muted-foreground">重新分析所有启用菜品，覆盖已有营养数据，并更新菜品描述。</span>
                  </span>
                </label>
              </fieldset>
            </div>
            <div className="flex gap-3 border-t border-border p-5">
              <Dialog.Close className="flex-1 rounded-lg bg-secondary px-4 py-2.5 text-sm hover:bg-secondary/80">取消</Dialog.Close>
              <button onClick={handleBatchAnalyze} disabled={batchAnalyzing} className="flex-1 rounded-lg bg-primary px-4 py-2.5 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50">
                {batchOverwrite ? '确认覆盖' : '开始分析'}
              </button>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {showConfirmModal && (
        <div className="fixed inset-0 bg-black/60 z-[60] flex items-center justify-center p-4">
          <div className="bg-white border border-border rounded-xl w-full max-w-sm shadow-xl animate-fade-in">
            <div className="p-5">
              <h3 className="font-medium mb-2">数据已存在</h3>
              <p className="text-sm text-muted-foreground">
                表单中已有数据，是否填入 AI 建议的营养、标签和描述？核对后点击保存才会更新菜品。
              </p>
            </div>
            <div className="flex gap-3 p-5 border-t border-border">
              <button
                onClick={() => handleConfirmOverwrite(false)}
                className="flex-1 px-4 py-2 text-sm bg-secondary rounded-lg hover:bg-secondary/80 transition-colors"
              >
                跳过
              </button>
              <button
                onClick={() => handleConfirmOverwrite(true)}
                className="flex-1 px-4 py-2 text-sm bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition-colors"
              >
                覆盖
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
