export interface Envelope<T> {
  code: 'OK'
  message: 'success'
  data: T
  request_id: string
}

export interface ApiErrorBody {
  code: string
  message: string
  request_id: string
  data?: { retryable?: boolean; retry_after_seconds?: number | null; [key: string]: unknown } | null
}

export interface Session {
  id: string
  title: string
  created_at: string
  updated_at: string
  last_message_at: string | null
}

export interface Page<T> {
  items: T[]
  page: {
    next_cursor: string | null
    has_more: boolean
  }
}

export interface Citation {
  citation_id: string
  document_id: string
  document_version: string
  chunk_id: string
  title: string
  source: string
  score: number
  page: number | null
  excerpt: string | null
}

export interface Message {
  id: string
  session_id: string
  role: 'user' | 'assistant'
  status: 'accepted' | 'generating' | 'completed' | 'needs_review' | 'cancelled' | 'failed' | 'rejected'
  content: string
  reply_to_message_id: string | null
  run_id: string | null
  citations: Citation[]
  product_recommendations?: ProductRecommendation[]
  created_at: string
  updated_at: string
}

export interface ProductRecommendation {
  product_id: string
  model?: string
  name?: string
  price?: number
  highlights?: string[]
  recommended_for?: string[]
  image_key?: string
  catalog_source?: string
  colors?: string[]
  reason?: string | null
  score?: number | null
}

export interface Memory {
  id: string
  memory_type: 'user_fact' | 'preference' | 'task_summary'
  content: string
  status: 'active' | 'inactive'
  confidence: number
  source_message_id: string
  corrected_from_version: number | null
  version: number
  created_at: string
  updated_at: string
}

export interface KnowledgeFile {
  id: string
  filename: string
  title: string
  source: string
  size_bytes: number
  chunk_count: number
  uploaded_at: string
  original_filename?: string | null
  sha256?: string | null
  ingest_status?: 'indexed' | 'local' | 'error'
  document_version?: string | null
  last_indexed_at?: string | null
}

export interface UpdateKnowledgeFileRequest {
  title?: string
  original_filename?: string
}

export interface DeleteKnowledgeFileResult {
  id: string
  deleted_at: string
}

export interface AuthUser {
  id: string
  username: string
  nickname: string
  avatar_url: string
  role: 'user' | 'reviewer' | 'admin'
  created_at: string
}

export interface UsageSummary {
  status: 'ready' | 'updating' | 'empty'
  version: number
  conversation_overview: {
    session_count: number
    message_count: number
    active_days: number
    top_topics: Array<{ name: string; count: number }>
  }
  facts: Array<{ content: string; confidence: number; source_message_id: string }>
  preferences: Array<{ content: string; confidence: number; source_message_id: string }>
  product_activity: {
    recommended_models: Array<{ product_id: string | null; model_code: string; recommendation_count: number }>
    detail_view_count: number
    three_d_view_count: number
  }
  device_usage: { status: 'available' | 'unavailable'; reason: string | null }
  generated_at: string | null
  data_through_at: string | null
}

export interface ModelUsageRow {
  model: string | null
  calls: number
  incomplete_calls: number
  input_tokens: number | null
  output_tokens: number | null
  total_tokens: number | null
}

export interface ModelUsageDashboard extends Omit<ModelUsageRow, 'model'> {
  days: number
  since: string
  until: string
  models: ModelUsageRow[]
}

export interface UsageEvent {
  id: string
  event_type: 'product_detail_viewed' | 'product_3d_viewed' | 'product_recommended'
  product_id: string | null
  model_code: string | null
  occurred_at: string
}

export interface ReviewTask {
  id: string
  run_id: string
  session_id: string
  user_message_id: string
  user_content: string | null
  candidate_content: string
  reason_codes: string[]
  confidence: number
  status: 'pending' | 'approved' | 'rejected' | 'edited_and_published'
  version: number
  created_at: string
  decided_at: string | null
}

export type ReviewDecision =
  | { decision: 'approve'; expected_version: number; note?: string | null }
  | { decision: 'reject'; expected_version: number; note: string }
  | { decision: 'edit_and_publish'; expected_version: number; edited_content: string; note?: string | null }

export interface ReviewDecisionResult {
  review_id: string
  status: 'approved' | 'rejected' | 'edited_and_published'
  published_message_id: string | null
  decided_at: string
  version: number
}

export interface AuthSession {
  access_token: string
  token_type: 'Bearer'
  expires_at: string
  user: AuthUser
}

export type SmsPurpose = 'register' | 'password_reset'

export interface LegalDocument {
  document_type: 'user_agreement' | 'privacy_policy'
  version: string
  title: string
  content: string
  content_sha256: string
  effective_at: string
}

export type ChatRequest =
  | { mode: 'new'; session_id: string; content: string }
  | { mode: 'retry'; session_id: string; original_user_message_id: string }

export type StreamEvent = {
  event_type: 'meta' | 'status' | 'tool_start' | 'tool_end' | 'delta' | 'citation' | 'product_recommendation' | 'review_required' | 'done' | 'error'
  sequence: number
  request_id: string
  session_id: string
  run_id: string
  timestamp: string
  payload: Record<string, unknown>
}
