// ─── Users & Auth ─────────────────────────────────────────────────────────────
export type Role = 'admin' | 'teacher' | 'grade_leader' | 'parent' | 'canteen_manager'

export interface User {
  id: number
  dingtalk_user_id: string
  username?: string | null
  has_password?: boolean
  name: string
  role: Role
  dept_id?: string
  dept_name?: string
  managed_class_ids?: string[]
  managed_grade_ids?: string[]
  student_ids?: number[]
  is_active: boolean
  sync_at?: string
}

export interface Department {
  id: number
  dingtalk_dept_id: string
  name: string
  parent_dingtalk_dept_id?: string | null
  sort_order: number
  is_active: boolean
  sync_at?: string
  user_count?: number
}

// ─── Dishes ───────────────────────────────────────────────────────────────────
export type DishCategory = '主食' | '荤菜' | '素菜' | '汤' | '其他'
export type EmbeddingStatus = 'pending' | 'processing' | 'ready' | 'failed'
export type DishSampleEmbeddingStatus = EmbeddingStatus | 'none'
export type RetrievalPipeline = 'qwen' | 'visual'

export interface DishSampleImage {
  id: number
  dish_id: number
  image_path?: string
  image_url?: string
  original_filename?: string
  sort_order: number
  is_cover: boolean
  is_active: boolean
  embedding_status: EmbeddingStatus
  embedding_model?: string
  embedding_version?: string
  embedding_updated_at?: string
  error_message?: string
  visual_embedding_status?: EmbeddingStatus
  visual_embedding_version?: string
  visual_embedding_updated_at?: string
  visual_error_message?: string
  active_embedding_pipeline?: RetrievalPipeline
  active_embedding_status?: EmbeddingStatus
  active_embedding_model?: string
  active_embedding_version?: string
  active_embedding_updated_at?: string
  active_embedding_error_message?: string
  created_at?: string
  updated_at?: string
}

export interface Dish {
  id: number
  name: string
  description?: string
  ingredients?: string  // 配菜描述，用于营养成分分析
  food_groups?: string[]
  cooking_method?: string | null
  vegetable_types?: string[]
  image_url?: string
  price: number
  category: DishCategory
  weight?: number
  calories?: number
  protein?: number
  fat?: number
  cholesterol?: number
  carbohydrate?: number
  added_sugar?: number
  sodium?: number
  fiber?: number
  calcium?: number
  iron?: number
  zinc?: number
  vitamin_a?: number
  vitamin_c?: number
  vitamin_d?: number
  is_active: boolean
  meal_slots: string[]
  resident_meal_slots: string[]
  sample_image_count?: number
  sample_embedding_pipeline?: RetrievalPipeline
  sample_embedding_status?: DishSampleEmbeddingStatus
  sample_embedding_ready_count?: number
  sample_embedding_pending_count?: number
  sample_embedding_processing_count?: number
  sample_embedding_failed_count?: number
  sample_images?: DishSampleImage[]
  created_at?: string
  updated_at?: string
}

// ─── Dish confusion analysis ─────────────────────────────────────────────────
export type DishConfusionRiskLevel = 'high' | 'medium'

export interface DishConfusionPairSide {
  dish_id: number
  dish_name: string
  category?: DishCategory
  exists?: boolean
  is_active?: boolean
  sample_count: number
  sample_image_id?: number
  sample_filename?: string
  sample_image_url?: string
}

export interface DishConfusionPair {
  risk_level: DishConfusionRiskLevel
  max_similarity: number
  similar_sample_pair_count: number
  left: DishConfusionPairSide
  right: DishConfusionPairSide
}

export interface DishConfusionReport {
  pipeline: RetrievalPipeline
  index_ready: boolean
  method: 'global_embedding_cosine'
  generated_at: string
  thresholds: { high: number; medium: number }
  summary: {
    total_active_dish_count: number
    indexed_dish_count: number
    indexed_sample_count: number
    invalid_sample_count: number
    analyzed_pair_count: number
    high_risk_pair_count: number
    medium_risk_pair_count: number
    safe_pair_count: number
    returned_pair_count: number
    truncated_pair_count: number
    not_analyzed_dish_count: number
    stale_indexed_dish_count: number
  }
  indexed_dishes: Array<{
    dish_id: number
    dish_name: string
    sample_count: number
  }>
  pairs: DishConfusionPair[]
  not_analyzed_dishes: Array<{
    dish_id: number
    dish_name: string
    category?: DishCategory
    sample_image_count: number
    sample_embedding_status: DishSampleEmbeddingStatus
  }>
  recommendations: string[]
}

// ─── Menus ────────────────────────────────────────────────────────────────────
export type MealSlotKey = string
export interface MealSlot {
  key: string
  label: string
  start: string
  end: string
}
export type MealDishIds = Record<string, number[]>

export interface DailyMenu {
  id?: number
  menu_date: string
  meal_dish_ids: MealDishIds
  dishes?: Dish[]
  is_default: boolean
  updated_at?: string
}

// ─── Images & Recognition ─────────────────────────────────────────────────────
export type ImageStatus = 'pending' | 'queued' | 'processing' | 'retry_wait' | 'identified' | 'matched' | 'invalid' | 'error'

export interface CapturedImage {
  id: number
  capture_date: string
  channel_id: string
  captured_at: string
  image_path: string
  image_url?: string
  status: ImageStatus
  source_video?: string
  diff_score?: number
  is_candidate: boolean
  recognition_attempt_count?: number
  recognition_task_id?: string | null
  recognition_task_log_id?: number | null
  recognition_started_at?: string | null
  recognition_finished_at?: string | null
  recognition_lease_expires_at?: string | null
  recognition_error_code?: string | null
  recognition_error_message?: string | null
  recognitions?: DishRecognition[]
  recognition_price_total?: number | null
  match_summary?: {
    is_matched: boolean
    match_count: number
    statuses: MatchStatus[]
    latest_status?: MatchStatus | null
    latest_match_id?: number | null
  }
}

export interface ImageRegionProposal {
  index: number
  bbox: { x1: number; y1: number; x2: number; y2: number }
  score: number
  label?: string
  source?: string
}

export interface DishRecognition {
  id: number
  image_id: number
  capture_date?: string | null
  captured_at?: string | null
  dish_id?: number
  dish_name_raw: string
  dish_price?: number | null
  confidence: number
  is_low_confidence: boolean
  is_manual: boolean
  position?: string
  bbox?: { x1: number; y1: number; x2: number; y2: number } | null
  notes?: string
  model_version?: string
}

export type RegionRecognitionStatus = 'recognized' | 'low_confidence' | 'unrecognized'
export type RegionReviewStatus = 'pending' | 'bound' | 'ignored'

export interface CapturedImageRegion {
  id: number
  image_id: number
  captured_at?: string | null
  region_index: number
  bbox: { x1: number; y1: number; x2: number; y2: number }
  bbox_source: string
  detector_source?: string
  detector_confidence?: number | null
  image_url?: string
  recognition_status: RegionRecognitionStatus
  suggested_dish_id?: number | null
  suggested_dish_name?: string | null
  suggested_confidence?: number | null
  review_status: RegionReviewStatus
  dish_sample_image_id?: number | null
  model_version?: string
  image?: CapturedImage
  suggested_dish?: Pick<Dish, 'id' | 'name' | 'category' | 'sample_image_count'>
  created_at?: string
  updated_at?: string
}

// ─── Consumption & Matching ───────────────────────────────────────────────────
export type MatchStatus = 'matched' | 'time_matched_only' | 'unmatched_image' | 'unmatched_record' | 'confirmed'

export interface ConsumptionRecord {
  id: number
  student_id?: number
  student_no?: string
  card_code?: string
  student_name?: string
  transaction_time: string
  rec_time?: string | null
  amount: number
  transaction_id: string
  channel_id?: string
  import_batch?: string
  source_system?: string
  source_record_id?: string
  source_synced_at?: string
  created_at?: string
}

export type TimeCalibrationResolutionMethod = 'same_minute' | 'nearest' | 'manual_fallback'

export interface ConsumptionTimeCalibration {
  source_system: string
  offset_seconds: number
  adjustment_seconds: number
  resolution_method: TimeCalibrationResolutionMethod
  sample_distance_seconds?: number | null
  source_time?: string | null
  local_time?: string | null
  rtt_ms?: number | null
  sample_created_at?: string | null
  aligned_transaction_time: string
}

export interface ConsumptionRecordDetail {
  record: ConsumptionRecord
  time_calibration: ConsumptionTimeCalibration
}

export interface MatchResult {
  id: number
  consumption_record_id?: number
  image_id?: number
  captured_at?: string | null
  student_id?: number
  status: MatchStatus
  time_diff_seconds?: number
  raw_time_diff_seconds?: number | null
  applied_time_offset_seconds?: number | null
  match_round?: number | null
  match_window_seconds?: number | null
  price_diff?: number
  image_price_total?: number
  is_manual: boolean
  match_date?: string
  consumption_record?: ConsumptionRecord
  image?: CapturedImage
  student?: Student
}

// ─── Students ─────────────────────────────────────────────────────────────────
export interface StudentLatestReportSummary {
  report_id: number
  overall_score?: number | null
  alert_count: number
  period_start?: string
  period_end?: string
  summary?: string
  created_at?: string
}

export interface Student {
  id: number
  student_no: string
  name: string
  gender?: string | null
  birth_date?: string | null
  age?: number | null
  class_id: string | number
  class_name?: string
  grade_id?: string
  grade_name?: string
  card_no?: string
  is_active: boolean
  latest_report?: StudentLatestReportSummary | null
}

// ─── Reports ──────────────────────────────────────────────────────────────────
export type ReportType =
  | 'personal_weekly'
  | 'personal_monthly'
  | 'class_weekly'
  | 'class_monthly'
  | 'grade_weekly'
  | 'campus_weekly'
  | 'campus_monthly'
  | 'grade_monthly'
  | 'school_monthly'

export interface NutrientData {
  calories: number | null
  protein: number | null
  fat: number | null
  cholesterol: number | null
  carbohydrate: number | null
  added_sugar: number | null
  sodium: number | null
  fiber: number | null
  calcium: number | null
  iron: number | null
  zinc: number | null
  vitamin_a: number | null
  vitamin_c: number | null
  vitamin_d: number | null
}

export type NutrientSampleCounts = Partial<Record<keyof NutrientData, number>>

export interface ReportAlert {
  type: 'deficiency' | 'excess' | 'no_meal' | 'diversity'
  nutrient?: string
  ratio?: number
  message: string
}

export interface ReportAdviceSnapshot {
  version: number
  report_type: 'personal_weekly' | 'class_weekly' | 'grade_weekly'
  items: {
    rule_id: string
    rule_ids?: string[]
    category: 'diet' | 'sports' | 'family' | 'coordination'
    icon: string
    title: string
    text: string
  }[]
}

export interface ReportEvidence {
  advice_snapshot?: ReportAdviceSnapshot
  report_version?: number
  references?: { id: string; title: string; kind: string; publisher: string; version: string; use: string; url: string }[]
  reference_table?: { age_group: string; sex: string; calories: number; protein: number; calcium: number; iron: number; zinc: number; vitamin_a: number; vitamin_c: number; fiber: number }[]
  reference_checked_at?: string
  limitations?: string
  daily_series?: { date: string; nutrients: Partial<NutrientData>; sample_counts: Partial<Record<keyof NutrientData, number>> }[]
  meal_projection?: {
    method: 'meal_share_ratio' | 'student_equal_mean'
    weights: Record<string, number>
    weight_ranges: Record<string, number[]>
    assumption: string
    avg_nutrients: NutrientData
    nutrient_sample_counts: NutrientSampleCounts
    nutrient_meal_counts?: NutrientSampleCounts
    eligible_days: number
    excluded_days: number
    meal_count: number
    average_daily_share: number | null
  }
}

export interface MealStatistics {
  meal_count: number
  breakfast_count: number
  recorded_days?: number
  unknown_count?: number
  completion_version?: number
  observed_count?: number
  estimated_count?: number
  nutrition_estimated_count?: number
  slots?: { key: string; label: string }[]
  records?: { date: string; slot: string; source?: 'observed' | 'estimated'; confidence?: number; sources?: string[] }[]
  likely_skipped?: { date: string; slot: string; source: 'likely_skipped'; confidence: number }[]
}

export type ReportFormat = 'detailed' | 'brief'

export interface ReportBodyAssessment {
  version: number
  height: number | null
  weight: number | null
  measurement_date: string | null
  bmi: number | null
  category: 'unknown' | 'thinness' | 'reference' | 'overweight' | 'obesity'
  label: string
  reason: string
  profile: { age_months?: number | null; screening_age?: number | null; age_source?: string; gender?: string | null }
  thresholds?: { thinness_max: number; overweight_min: number; obesity_min: number }
  references: { title: string; url: string }[]
}

export interface ReportSports {
  version: number
  practice_count: number
  previous_practice_count: number
  practice_delta: number
  project_count: number
  previous_project_count: number
  test_count: number
  has_records: boolean
  previous_has_records: boolean
  top_projects: { sport_type: number; name: string; count: number; previous_count: number; delta: number; share: number }[]
  active_days?: number
  previous_active_days?: number
  active_days_delta?: number | null
  duration_record_count?: number
  previous_duration_record_count?: number
  recorded_minutes?: number | null
  previous_recorded_minutes?: number | null
  minutes_delta?: number | null
  sufficiency?: 'unknown'
  sufficiency_reason?: string
  activity_reference?: { title: string; url: string; text: string } | null
  measurements?: Partial<Record<'height' | 'weight', { value: number; date: string }>>
}

export interface PersonalReportContent extends ReportEvidence {
  student_id: number
  student_name: string
  body_assessment?: ReportBodyAssessment
  sports?: ReportSports
  student_profile?: { age: number | null; age_source: 'birth_date' | 'age' | 'grade' | 'unknown'; gender: string | null; age_group: string | null; grade_name: string | null }
  nutrition_assessment?: { version: number; score: number | null; level: 'A' | 'B' | 'C' | 'D' | null; label: string; tone: string; passed_count: number; assessed_count: number; reference_count: number; reason: string }
  class_name?: string
  period_start: string
  period_end: string
  analysis_basis: 'period_daily_average'
  avg_nutrients: NutrientData
  recommended_nutrients: NutrientData
  nutrient_sample_counts?: NutrientSampleCounts
  alerts: ReportAlert[]
  overall_score: number | null
  suggestions: string[]
  meal_statistics?: MealStatistics
  coverage?: { period_days: number; recorded_days: number; nutrition_days: number; historical_quality_days: number }
  nutrition_records?: { date: string; slot: string }[]
  energy_summary?: { sample_count: number; percentages: Record<string, number> | null }
  presentation_html?: string
  brief_presentation_html?: string
}

export interface ReportExportPeriod {
  period_start: string
  period_end: string
}

export interface ReportGenerationTask extends ReportExportPeriod {
  id: number
  refresh_report_id?: number
  student_name?: string
  status: 'pending' | 'running' | 'success' | 'partial' | 'failed'
  report_type: string
  overwrite: boolean
  total_count: number
  processed_count: number
  success_count: number
  skipped_count: number
  error_count: number
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export interface ReportExportTask extends ReportExportPeriod {
  report_format?: ReportFormat
  report_type?: 'personal_weekly' | 'personal_monthly'
  id: number
  status: 'pending' | 'running' | 'success' | 'partial' | 'failed'
  class_name: string
  total_count: number
  processed_count: number
  success_count: number
  missing_count: number
  error_count: number
  error_message?: string
  expires_at?: string
  expired: boolean
  download_ready: boolean
}

export interface NutrientDistribution {
  min?: number | null
  max?: number | null
  low: number
  ok: number
  high: number
  no_data: number
  measured_count: number
  low_rate: number
  ok_rate: number
  high_rate: number
  coverage_rate: number
}

export interface GroupReportFocus {
  nutrient: keyof NutrientData
  label: string
  dominant_status: 'low' | 'high'
  attention_rate: number
  low_rate: number
  high_rate: number
  measured_count: number
}

export interface GroupMealIndicators {
  avg_nutrients: { calories: number | null; fiber: number | null }
  energy_percentages: { carbohydrate: number; fat: number; protein: number } | null
  macro_sample_count: number
  reference: { calories_lower: number | null; calories_upper: number | null; fiber_lower: number | null; fiber_upper?: number | null }
  assessed_students: number
  passed_students: number
  compliance_rate: number | null
  coverage: {
    recorded_meals: number
    estimated_meals: number
    expected_meals: number
    meal_coverage_rate: number | null
    matched_meals: number
    recognition_match_rate: number | null
  }
}

export interface GroupReportAnalysis extends GroupMealIndicators {
  version: number
  basis: 'lunch_dinner'
  daily_share: number
  coverage_note: string
  supply_note: string
  compliance_note: string
  daily_series: { date: string; calories: number | null; sample_count: number }[]
  fat_contributors: { image_count: number; items: { name: string; fat: number; share: number }[] }
}

export interface GroupReportContent extends ReportEvidence {
  presentation_html?: string
  senior_nutrition_model?: { version: number; student_count: number }
  health_summary?: {
    core: {
      key: keyof NutrientData
      assessed_count?: number
      passed_count?: number
      status_counts?: Partial<Record<'low' | 'slightly_low' | 'met' | 'slightly_high' | 'high', number>>
      above_ul_count?: number
    }[]
  }
  group_analysis?: GroupReportAnalysis
  scope_type: 'class' | 'grade' | 'campus'
  scope_id: number
  scope_name: string
  period_start: string
  period_end: string
  analysis_basis: 'student_period_average'
  student_count: number
  students_with_data: number
  data_coverage_rate: number
  avg_nutrients: NutrientData
  recommended_nutrients: NutrientData
  nutrient_sample_counts?: NutrientSampleCounts
  nutrient_distributions: Partial<Record<keyof NutrientData, Partial<NutrientDistribution>>>
  meal_count?: number
  estimated_meal_count?: number
  meal_distribution?: Record<string, number>
  meal_slots?: { key: string; label: string }[]
  cohorts?: { name: string; student_count: number; nutrients: Partial<NutrientData>; sample_counts: Partial<Record<keyof NutrientData, number>>; meal_count: number; meal_distribution: Record<string, number>; analysis?: GroupMealIndicators }[]
  average_score: number | null
  score_distribution: {
    excellent: number
    good: number
    attention: number
    improve: number
    no_data: number
  } | null
  focus_nutrients: GroupReportFocus[]
  suggestions: string[]
  class_id?: number
  class_avg_score?: number | null
}

export type ClassReportContent = GroupReportContent

export interface Report {
  id: number
  report_type: ReportType
  target_id: string
  period_start: string
  period_end: string
  summary?: string
  push_status: string
  pushed_at?: string
  created_at?: string
  content?: PersonalReportContent | GroupReportContent
}

// ─── Task Logs ────────────────────────────────────────────────────────────────
export interface TaskLog {
  id: number
  task_type: string
  task_date?: string
  status: 'pending' | 'running' | 'success' | 'failed' | 'partial'
  total_count: number
  success_count: number
  invalid_count: number
  low_confidence_count: number
  error_count: number
  error_message?: string
  meta?: Record<string, any>
  started_at?: string
  finished_at?: string
}

// ─── Video Sources ───────────────────────────────────────────────────────────
export type VideoSourceType = 'nvr' | 'hikvision_camera'
export type VideoSourceStatus = 'enabled' | 'disabled'

export interface VideoMealWindow {
  start: string
  end: string
}

export interface VideoSourceCameraConfig {
  channel_id: string
  name: string
  selected?: boolean
  host: string
  port: number
  username?: string
  password?: string
  password_configured?: boolean
  supports_snapshot?: boolean
  location_alias?: string
}

export interface VideoSourceSummary {
  id: number | null
  name: string
  source_type: VideoSourceType
  is_active: boolean
  status: VideoSourceStatus
  last_validation_status: 'unknown' | 'success' | 'failed' | string
  last_validation_error?: string | null
  last_validated_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  persisted: boolean
}

export interface VideoSourceDetail extends VideoSourceSummary {
  config: {
    host?: string
    port?: number
    username?: string
    password?: string
    password_configured?: boolean
    device_name?: string
    device_model?: string
    device_serial_number?: string
    channel_ids?: string[]
    selected_channel_ids?: string[]
    download_trigger_time?: string
    local_storage_path?: string
    retention_days?: number
    cameras?: VideoSourceCameraConfig[]
    channels?: VideoSourceCameraConfig[]
  }
}

export interface RoiRegion {
  x: number
  y: number
  w: number
  h: number
}

export interface VideoSourceChannel {
  channel_id: string
  name: string
  host?: string
  port?: number
  supports_snapshot?: boolean
  roi_region?: RoiRegion | null
  location_alias?: string
}

export interface VideoSourceChannelsResponse {
  source: VideoSourceSummary
  supports_snapshot: boolean
  channels: VideoSourceChannel[]
}

export interface VideoChannelBindingSuggestionChannel {
  source_id: number
  source_name: string
  source_type: VideoSourceType | string
  channel_id: string
  channel_name: string
  location_alias?: string
  hit_count: number
  sample_count: number
  hit_rate: number
  price_match_count: number
  price_match_rate: number
  avg_time_diff_seconds: number
  avg_price_diff: number
  score: number
}

export interface VideoChannelBindingSuggestionEvidence {
  consumption_record_id: number
  transaction_id: string
  transaction_time: string
  amount: number
  image_id: number
  channel_id: string
  captured_at: string
  time_diff_seconds: number
  price_diff: number
  image_price_total: number
}

export type VideoChannelBindingSuggestionStatus = 'suggested' | 'conflict' | 'low_confidence' | 'sample_insufficient'

export interface VideoChannelBindingSuggestion {
  id: string
  location: string
  record_count: number
  matched_record_count: number
  status: VideoChannelBindingSuggestionStatus
  reason: string
  confidence: number
  can_apply: boolean
  recommended_channel?: VideoChannelBindingSuggestionChannel | null
  top_channels: VideoChannelBindingSuggestionChannel[]
  evidence: VideoChannelBindingSuggestionEvidence[]
}

export interface VideoChannelBindingSuggestionsResponse {
  days: number
  min_samples: number
  window_start: string
  window_end: string
  generated_at: string
  channel_count: number
  items: VideoChannelBindingSuggestion[]
}

export interface VideoChannelSnapshot {
  image_base64: string
  content_type: string
  captured_at: string
  channel_id: string
}

export interface HikvisionPluginPreviewConfig {
  host: string
  port: number
  rtsp_port?: number
  username: string
  password: string
  channel_id: string
  source_type: VideoSourceType
  protocol: number
  stream_type: number
}

// ─── API Response ─────────────────────────────────────────────────────────────
export interface ApiResponse<T> {
  code: number
  data: T
  message: string
}

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

// ─── Dashboard ────────────────────────────────────────────────────────────────
export interface ChannelAnalysisBreakdown {
  channel_id: string
  channel_name: string
  total: number
  pending: number
  identified: number
  matched: number
  invalid: number
  error: number
}

export interface DailySummary {
  date: string
  start_date?: string
  end_date?: string
  total_images: number
  pending: number
  queued: number
  processing: number
  retry_wait: number
  identified: number
  matched: number
  invalid: number
  error: number
  low_confidence_recognitions: number
  image_analysis_task_count?: number
  image_analysis_processed_images?: number
  image_analysis_duration_seconds?: number
  image_analysis_avg_seconds?: number | null
  by_channel?: ChannelAnalysisBreakdown[]
}
