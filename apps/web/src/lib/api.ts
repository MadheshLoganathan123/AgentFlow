/**
 * AgentFlow API client — typed wrappers for all Phase 5/6 backend endpoints.
 * Uses the Next.js public env var NEXT_PUBLIC_API_URL (default: http://localhost:8000).
 */

const BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

async function request<T>(
  path: string,
  options?: RequestInit
): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(options?.headers ?? {}) },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(`API ${options?.method ?? "GET"} ${path} → ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

// ─── Type contracts (mirror backend Pydantic models) ─────────────────────────

export interface ScoreBreakdown {
  skill_match_score: number;
  seniority_score: number;
  location_mode_score: number;
  salary_alignment_score: number | null;
  work_authorization_score: number;
  recency_score: number;
  industry_preference_score: number;
  composite_score: number;
}

export interface MatchExplanation {
  candidate_id: string;
  job_id: string;
  composite_score: number;
  score_breakdown: ScoreBreakdown;
  strengths: string[];
  gaps: string[];
  uncertainties: string[];
  matched_requirements: Array<{ skill: string; status: string }>;
  recommendation: "strong_match" | "potential_match" | "gap_heavy" | "not_recommended";
}

export interface JobListing {
  id?: string;
  title: string;
  organization: string;
  location: string;
  work_mode: string;
  seniority: string;
  salary_min?: number;
  salary_max?: number;
  salary_currency?: string;
  skills_required: string[];
  skills_preferred: string[];
  description_text: string;
  destination_url: string;
  source_name: string;
  content_hash: string;
  posted_at?: string;
  retrieved_at?: string;
  is_active: boolean;
}

export interface RankedMatch {
  job: JobListing;
  explanation: MatchExplanation;
}

export interface DiscoveryStatusResponse {
  workflow_id: string;
  user_id: string;
  current_stage: string;
  is_paused: boolean;
  pause_reason?: string;
  total_raw_jobs: number;
  total_normalized_jobs: number;
  total_ranked_matches: number;
  shortlist_approved: boolean;
  errors: string[];
}

export interface MatchSummaryItem {
  job_id?: string;
  title: string;
  organization: string;
  location: string;
  work_mode: string;
  seniority: string;
  source_name?: string;
  source_url?: string;
  destination_url?: string;
  description_text?: string;
  posted_at?: string;
  salary_min?: number;
  salary_max?: number;
  composite_score: number;
  recommendation: string;
  strengths: string[];
  gaps: string[];
}

export interface ShortlistConfirmedResponse {
  workflow_id: string;
  current_stage: string;
  is_paused: boolean;
  shortlist_approved: boolean;
  shortlisted_job_ids: string[];
  dismissed_job_ids: string[];
  audit_trail_length: number;
}

export interface SavedJobResponse {
  id: string;
  user_id: string;
  job_id: string;
  status: string;
  user_notes?: string;
  created_at?: string;
  updated_at?: string;
}

export interface DiscoveryProvidersResponse {
  llm_provider: string;
  llm_model: string;
  groq_configured: boolean;
  tavily_configured: boolean;
  active_job_sources: string[];
}

// ─── Discovery Workflow API ───────────────────────────────────────────────────

export const discoveryApi = {
  providers: () =>
    request<DiscoveryProvidersResponse>("/api/v1/discovery/providers"),

  start: (body: {
    workflow_id?: string;
    user_id: string;
    extracted_profile?: Record<string, unknown>;
    raw_job_payloads?: unknown[];
    discovery_query?: string;
    discovery_location?: string;
    discovery_work_mode?: string;
    discovery_seniority?: string;
    discovery_min_salary?: number;
    discovery_max_salary?: number;
    discovery_limit?: number;
  }) =>
    request<DiscoveryStatusResponse>("/api/v1/discovery/start", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  status: (workflowId: string) =>
    request<DiscoveryStatusResponse>(`/api/v1/discovery/${workflowId}/status`),

  matches: (workflowId: string) =>
    request<MatchSummaryItem[]>(`/api/v1/discovery/${workflowId}/matches`),

  approveShortlist: (
    workflowId: string,
    body: {
      shortlisted_job_ids: string[];
      dismissed_job_ids: string[];
      user_feedback?: string;
    }
  ) =>
    request<ShortlistConfirmedResponse>(
      `/api/v1/discovery/${workflowId}/approve-shortlist`,
      { method: "POST", body: JSON.stringify(body) }
    ),

  shortlisted: (workflowId: string) =>
    request<MatchSummaryItem[]>(`/api/v1/discovery/${workflowId}/shortlisted`),
};

// ─── Jobs Search API ──────────────────────────────────────────────────────────

export const jobsApi = {
  search: (params: {
    query?: string;
    organization?: string;
    work_mode?: string;
    seniority?: string;
    min_salary?: number;
    max_salary?: number;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    return request<JobListing[]>(`/api/v1/jobs/search?${qs.toString()}`);
  },

  action: (
    jobId: string,
    body: { user_id: string; status: string; notes?: string }
  ) =>
    request<SavedJobResponse>(`/api/v1/jobs/${jobId}/action`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saved: (userId: string, status?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (status) qs.set("status", status);
    return request<SavedJobResponse[]>(`/api/v1/jobs/saved?${qs.toString()}`);
  },

  removeSaved: (jobId: string, userId: string) =>
    request<{ message: string }>(`/api/v1/jobs/${jobId}/saved?user_id=${userId}`, {
      method: "DELETE",
    }),
};

// ─── Documents & Tailoring API (Week 3, Phase 1) ────────────────────────────

export type DiffChangeType = "unchanged" | "added" | "removed" | "modified" | "reordered";

export interface ResumeSectionDiff {
  section_name: string;
  change_type: DiffChangeType;
  original_text?: string | null;
  tailored_text?: string | null;
  explanation: string;
  evidence_links?: Array<{ source_type: string; source_identifier: string; raw_snippet: string }>;
}

export interface ResumeDiffAnalysis {
  base_word_count: number;
  tailored_word_count: number;
  emphasized_skills: string[];
  deprioritized_skills: string[];
  section_diffs: ResumeSectionDiff[];
  unsupported_claims: string[];
  change_summary: string;
}

export interface TailoredResume {
  job_id: string;
  job_title: string;
  organization: string;
  candidate_name: string;
  professional_summary: string;
  emphasized_skills: string[];
  other_skills: string[];
  experience_entries: Array<{
    company: string;
    title: string;
    location?: string;
    start_date?: string;
    end_date?: string;
    is_current: boolean;
    highlights: string[];
    skills_used?: string[];
  }>;
  education_entries: Array<{
    institution: string;
    degree: string;
    field_of_study?: string;
    graduation_year?: number;
  }>;
  full_markdown_text: string;
  diff_analysis: ResumeDiffAnalysis;
  changed_sections: string[];
  evidence_links: Array<{ source_type: string; source_identifier: string; raw_snippet: string }>;
  unsupported_claim_warnings: string[];
  is_grounded: boolean;
}

export interface TailorResumeResponse {
  tailored_resume: TailoredResume;
  package_id?: string | null;
  package?: any;
  message: string;
}

// ─── Cover Letter & Application Answers Contracts (Week 3, Phase 2) ──────────

export interface CoverLetterParagraph {
  paragraph_type: string;
  text: string;
  evidence_links?: Array<{ source_type: string; source_identifier: string; raw_snippet: string }>;
  grounded_claims: string[];
  unsupported_claims: string[];
}

export interface CoverLetter {
  job_id: string;
  job_title: string;
  organization: string;
  candidate_name: string;
  salutation: string;
  paragraphs: CoverLetterParagraph[];
  full_text: string;
  evidence_links: Array<{ source_type: string; source_identifier: string; raw_snippet: string }>;
  unsupported_claim_warnings: string[];
  quality_score: number;
  is_grounded: boolean;
}

export interface ApplicationQuestionAnswer {
  question_id: string;
  question: string;
  answer: string;
  confidence_score: number;
  evidence_links: Array<{ source_type: string; source_identifier: string; raw_snippet: string }>;
  requires_user_input: boolean;
  missing_evidence_reason?: string | null;
  unsupported_claim_warnings: string[];
}

export interface ApplicationQuestionSet {
  job_id: string;
  answers: ApplicationQuestionAnswer[];
  total_questions: number;
  requires_user_input_count: number;
  unsupported_claims_count: number;
}

export interface PolicyViolation {
  check_type: string;
  severity: "info" | "warning" | "blocker";
  message: string;
  offending_field_or_text?: string | null;
  remediation_hint?: string | null;
}

export interface PolicyReviewResult {
  is_safe_to_proceed: boolean;
  overall_quality_score: number;
  violations: PolicyViolation[];
  requires_human_approval: boolean;
  approval_gate_reason?: string | null;
  redactions: Array<{ field_name: string; redaction_type: string; redacted_preview: string }>;
  audit_metadata: Record<string, any>;
}

export const documentsApi = {
  tailorResume: (body: {
    user_id: string;
    job_id?: string;
    candidate_profile?: any;
    job_listing?: any;
    save_to_package?: boolean;
  }) =>
    request<TailorResumeResponse>("/api/v1/documents/tailor-resume", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  compareResume: (body: { candidate_profile: any; job_listing: any }) =>
    request<ResumeDiffAnalysis>("/api/v1/documents/compare-resume", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  generateCoverLetter: (body: {
    user_id: string;
    job_id?: string;
    candidate_profile?: any;
    job_listing?: any;
    package_id?: string;
  }) =>
    request<CoverLetter>("/api/v1/documents/generate-cover-letter", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  draftAnswers: (body: {
    user_id: string;
    job_id?: string;
    candidate_profile?: any;
    job_listing?: any;
    custom_questions?: string[];
    package_id?: string;
  }) =>
    request<ApplicationQuestionSet>("/api/v1/documents/draft-answers", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  reviewPackage: (body: { user_id: string; package_id: string }) =>
    request<PolicyReviewResult>("/api/v1/documents/review-package", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getPackage: (packageId: string, userId: string) =>
    request<any>(`/api/v1/documents/packages/${packageId}?user_id=${userId}`),

  getPackageByJob: (jobId: string, userId: string) =>
    request<any>(`/api/v1/documents/packages/by-job/${jobId}?user_id=${userId}`),

  approvePackage: (packageId: string, userId: string, isApproved: boolean = true) =>
    request<{ id: string; user_id: string; is_user_approved: boolean; message: string }>(
      `/api/v1/documents/packages/${packageId}/approve`,
      {
        method: "POST",
        body: JSON.stringify({ user_id: userId, is_approved: isApproved }),
      }
    ),
};

// ─── Professional Email Drafting Contracts (Week 3, Phase 3) ─────────────────

export type EmailType =
  | "recruiter_outreach"
  | "referral_request"
  | "hiring_manager_note"
  | "thank_you"
  | "follow_up";

export type EmailTone = "professional" | "conversational" | "executive";

export interface EmailVariantItem {
  tone: EmailTone;
  subject: string;
  body: string;
  call_to_action: string;
}

export interface EmailDraft {
  id?: string;
  user_id?: string;
  job_id?: string;
  email_type: EmailType;
  recipient_name?: string | null;
  recipient_role?: string | null;
  subject: string;
  body: string;
  call_to_action: string;
  tone: string;
  recipient_assumptions: string[];
  personalization_evidence: Array<{ source_type: string; source_identifier: string; raw_snippet: string }>;
  missing_recipient_warnings: string[];
  variants: string[];
  structured_variants?: EmailVariantItem[];
  is_approved_by_user: boolean;
}

export const emailsApi = {
  generate: (body: {
    user_id: string;
    job_id?: string;
    email_type?: EmailType;
    recipient_name?: string;
    recipient_role?: string;
    tone?: EmailTone;
    extra_context?: string;
    candidate_profile?: any;
    job_listing?: any;
    save_to_drafts?: boolean;
  }) =>
    request<EmailDraft>("/api/v1/emails/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listDrafts: (userId: string, jobId?: string, emailType?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (jobId) qs.set("job_id", jobId);
    if (emailType) qs.set("email_type", emailType);
    return request<EmailDraft[]>(`/api/v1/emails/drafts?${qs.toString()}`);
  },

  getDraft: (draftId: string, userId: string) =>
    request<EmailDraft>(`/api/v1/emails/drafts/${draftId}?user_id=${userId}`),

  updateDraft: (
    draftId: string,
    body: {
      user_id: string;
      subject?: string;
      body?: string;
      call_to_action?: string;
      tone?: string;
      is_approved_by_user?: boolean;
    }
  ) =>
    request<EmailDraft>(`/api/v1/emails/drafts/${draftId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  deleteDraft: (draftId: string, userId: string) =>
    request<{ message: string; id: string }>(
      `/api/v1/emails/drafts/${draftId}?user_id=${userId}`,
      { method: "DELETE" }
    ),
};

// ─── Research & Source Citation API ─────────────────────────────────────────

export interface ResearchSource {
  id?: string;
  source_url: string;
  source_title: string;
  source_domain: string;
  retrieved_at: string;
  publication_date?: string | null;
  is_reputable: boolean;
  is_company_specific: boolean;
  content_excerpt: string;
  source_reliability_score: number;
  content_hash?: string | null;
  source_category: string;
  is_reported: boolean;
  report_reason?: string | null;
}

export interface ResearchSummary {
  company_name: string;
  target_role?: string | null;
  job_id?: string | null;
  sources: ResearchSource[];
  company_specific_sources: ResearchSource[];
  general_advice_sources: ResearchSource[];
  tech_stack_observations: string[];
  culture_and_values: string[];
  recent_news_or_milestones: string[];
  interview_topics_suggested: string[];
  allowlist_status: string;
  warnings: string[];
  retrieved_at: string;
}

export interface ValidateUrlResponse {
  url: string;
  is_allowlisted: boolean;
  domain: string;
  category?: string | null;
  message: string;
}

export const researchApi = {
  researchCompany: (body: {
    company_name: string;
    role_title?: string;
    job_id?: string;
    force_refresh?: boolean;
  }) =>
    request<ResearchSummary>("/api/v1/research/company", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listSources: (params?: {
    company_name?: string;
    job_id?: string;
    include_reported?: boolean;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params?.company_name) qs.set("company_name", params.company_name);
    if (params?.job_id) qs.set("job_id", params.job_id);
    if (params?.include_reported !== undefined) qs.set("include_reported", String(params.include_reported));
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.offset) qs.set("offset", String(params.offset));
    return request<ResearchSource[]>(`/api/v1/research/sources?${qs.toString()}`);
  },

  getSource: (sourceId: string) =>
    request<ResearchSource>(`/api/v1/research/sources/${sourceId}`),

  reportSource: (sourceId: string, reason: string) =>
    request<ResearchSource>(`/api/v1/research/sources/${sourceId}/report`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  deleteSource: (sourceId: string) =>
    request<{ message: string; id: string }>(`/api/v1/research/sources/${sourceId}`, {
      method: "DELETE",
    }),

  validateUrl: (url: string) =>
    request<ValidateUrlResponse>("/api/v1/research/validate-url", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
};

// ─── Interview Preparation & Mock Interview API ─────────────────────────────

export interface InterviewQuestion {
  id: string;
  category: "behavioral" | "system_design" | "technical" | "company_specific" | string;
  question: string;
  recommended_framing: "STAR" | "CAR" | "technical_breakdown" | string;
  rubric_points: string[];
}

export interface QuestionSet {
  id?: string;
  role_title: string;
  seniority: string;
  estimated_time_minutes: number;
  questions: InterviewQuestion[];
  evaluation_rubric_summary: string;
}

export interface RubricDimensionScore {
  dimension: "Clarity" | "Relevance" | "Depth" | "Evidence" | string;
  score: number;
  rationale: string;
}

export interface PracticeFeedback {
  id?: string;
  plan_id?: string | null;
  question_id: string;
  answer_text: string;
  dimension_scores: RubricDimensionScore[];
  strengths: string[];
  gaps: string[];
  rubric_score: number;
  coaching_tips: string[];
  next_actions: string[];
  disclaimer: string;
}

export interface InterviewPlan {
  id?: string;
  user_id?: string | null;
  job_id?: string | null;
  role_title: string;
  company_name: string;
  seniority: string;
  company_research_summary: string;
  focus_areas: string[];
  study_timeline: string[];
  sources: ResearchSource[];
  question_sets: QuestionSet[];
  questions: InterviewQuestion[];
  feedback_history: PracticeFeedback[];
}

export interface MockInterviewSessionItem {
  id: string;
  plan_id: string;
  user_id: string;
  question_text: string;
  category: string;
  recommended_framing: string;
  rubric_points: string[];
  user_answer?: string | null;
  rubric_score?: number | null;
  feedback?: PracticeFeedback | null;
}

export const interviewsApi = {
  generatePlan: (body: {
    user_id: string;
    company_name: string;
    role_title: string;
    seniority?: string;
    job_id?: string;
    skills_required?: string[];
    save_to_db?: boolean;
  }) =>
    request<InterviewPlan>("/api/v1/interviews/plan", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listPlans: (userId: string, jobId?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (jobId) qs.set("job_id", jobId);
    return request<InterviewPlan[]>(`/api/v1/interviews/plans?${qs.toString()}`);
  },

  getPlan: (planId: string, userId: string) =>
    request<InterviewPlan>(`/api/v1/interviews/plans/${planId}?user_id=${userId}`),

  deletePlan: (planId: string, userId: string) =>
    request<{ message: string; id: string }>(
      `/api/v1/interviews/plans/${planId}?user_id=${userId}`,
      { method: "DELETE" }
    ),

  evaluateMockAnswer: (body: {
    user_id: string;
    plan_id?: string;
    question_id: string;
    question_text: string;
    category?: string;
    recommended_framing?: string;
    rubric_points?: string[];
    answer_text: string;
    save_to_db?: boolean;
  }) =>
    request<PracticeFeedback>("/api/v1/interviews/mock/evaluate", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listMockHistory: (userId: string, planId?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (planId) qs.set("plan_id", planId);
    return request<MockInterviewSessionItem[]>(
      `/api/v1/interviews/mock/history?${qs.toString()}`
    );
  },
};

// ─── Application Package Workflow API (Week 3 Phase 6) ──────────────────────

export interface PreparedPackageResponse {
  workflow_id: string;
  package_id?: string | null;
  user_id: string;
  job_id: string;
  is_paused: boolean;
  current_stage: string;
  pause_reason?: string | null;
  tailored_resume?: any;
  cover_letter?: any;
  question_answers?: any;
  email_drafts: any[];
  interview_plan?: InterviewPlan | null;
  policy_review?: any;
  is_user_approved: boolean;
  audit_trail: Array<{ stage: string; message: string; [k: string]: any }>;
  errors: string[];
}

export interface PackageSummaryItem {
  id: string;
  user_id: string;
  job_id: string;
  tailored_resume: any;
  cover_letter?: any;
  form_answers: Record<string, string>;
  unsupported_claim_warnings: string[];
  is_user_approved: boolean;
  approved_at?: string | null;
}

export const packagesApi = {
  preparePackage: (body: {
    user_id: string;
    job_id?: string;
    candidate_profile?: any;
    job_listing?: any;
    save_to_db?: boolean;
  }) =>
    request<PreparedPackageResponse>("/api/v1/packages/prepare", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listPackages: (userId: string) =>
    request<PackageSummaryItem[]>(`/api/v1/packages?user_id=${userId}`),

  getPackage: (packageId: string, userId: string) =>
    request<PackageSummaryItem>(`/api/v1/packages/${packageId}?user_id=${userId}`),

  updatePackage: (
    packageId: string,
    body: {
      user_id: string;
      tailored_resume?: any;
      cover_letter?: any;
      form_answers?: Record<string, string>;
    }
  ) =>
    request<PackageSummaryItem>(`/api/v1/packages/${packageId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  approvePackage: (
    packageId: string,
    body: {
      user_id: string;
      workflow_id?: string | null;
      approved?: boolean;
      user_feedback?: string;
    }
  ) =>
    request<PackageSummaryItem>(`/api/v1/packages/${packageId}/approve`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  deletePackage: (packageId: string, userId: string) =>
    request<{ message: string; id: string }>(
      `/api/v1/packages/${packageId}?user_id=${userId}`,
      { method: "DELETE" }
    ),

  exportPersistedZip: async (packageId: string, userId: string): Promise<Blob> => {
    const res = await fetch(
      `${BASE}/api/v1/packages/${encodeURIComponent(packageId)}/export?user_id=${encodeURIComponent(userId)}`
    );
    if (!res.ok) throw new Error(`Export failed with HTTP ${res.status}`);
    return res.blob();
  },

  exportBundleZip: async (body: {
    user_id: string;
    package_id?: string;
    job_id?: string;
    job_title: string;
    company: string;
    tailored_resume: Record<string, any>;
    cover_letter?: Record<string, any> | null;
    form_answers?: Record<string, any>;
    email_drafts?: Array<Record<string, any>>;
    unsupported_claim_warnings?: string[];
    is_user_approved?: boolean;
  }): Promise<Blob> => {
    const res = await fetch(`${BASE}/api/v1/packages/export-bundle`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`Bundle export failed with HTTP ${res.status}`);
    return res.blob();
  },

  exportDocument: async (body: {
    user_id: string;
    doc_type: "resume" | "cover_letter";
    format: "pdf" | "docx";
    job_title: string;
    company: string;
    candidate_profile?: Record<string, any>;
    tailored_resume: Record<string, any>;
    cover_letter?: Record<string, any> | null;
  }): Promise<Blob> => {
    const res = await fetch(`${BASE}/api/v1/packages/export-document`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`Document export failed with HTTP ${res.status}`);
    return res.blob();
  },

  atsPreview: (body: {
    user_id: string;
    job_title: string;
    company: string;
    candidate_profile?: Record<string, any>;
    tailored_resume: Record<string, any>;
  }) =>
    request<ATSPreviewResponse>("/api/v1/packages/ats-preview", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

export interface ATSPreviewResponse {
  ats_safe_single_column: boolean;
  pdf_engine: string;
  pdf_parseable: boolean;
  docx_parseable: boolean;
  pdf_size_bytes: number;
  docx_size_bytes: number;
  pdf_word_count: number;
  docx_word_count: number;
  detected_sections: string[];
  warnings: string[];
  pdf_extracted_preview: string;
  docx_extracted_preview: string;
}

// ─── Assisted Application & Readiness API (Week 4 Phase 1+) ─────────────────

export interface AdapterDescriptor {
  adapter_name: string;
  adapter_type: "assisted_demo" | "external_handoff";
  supported_domains: string[];
  supports_auto_fill: boolean;
  requires_explicit_confirmation: boolean;
  never_bypass_captcha: boolean;
  description: string;
}

export interface ReadinessBlocker {
  field_or_rule: string;
  message: string;
  severity: "blocker" | "warning";
}

export interface ApplicationReadiness {
  is_ready_for_submission: boolean;
  destination_domain: string;
  blockers: ReadinessBlocker[];
  warnings: string[];
  confirmation_summary: string;
  required_user_actions: string[];
}

export interface ApplicationFieldMapping {
  field_name: string;
  label: string;
  value?: string | null;
  source: string;
  required: boolean;
  is_missing: boolean;
}

export interface ApplicationAttachment {
  attachment_type: string;
  filename: string;
  content_format: string;
  size_bytes: number;
  is_verified: boolean;
}

export interface ApplicationPreview {
  job_id: string;
  job_title: string;
  organization: string;
  package_id?: string | null;
  destination_domain: string;
  destination_url: string;
  adapter_name: string;
  support_status: "supported" | "handoff_required" | "blocked";
  is_supported_adapter: boolean;
  idempotency_key: string;
  fields: ApplicationFieldMapping[];
  answers: Record<string, string>;
  attachments: ApplicationAttachment[];
  warnings: string[];
  blockers: ReadinessBlocker[];
  readiness: ApplicationReadiness;
  confirmation_prompt: string;
  handoff_instructions?: string | null;
}

export type ApplicationLifecycleStatus =
  | "draft"
  | "ready_for_review"
  | "user_confirmed"
  | "submitted"
  | "handoff_required"
  | "failed"
  | "withdrawn";

export interface ApplicationRecord {
  id: string;
  user_id: string;
  job_id: string;
  package_id?: string | null;
  status: ApplicationLifecycleStatus;
  destination_domain: string;
  destination_url: string;
  idempotency_key: string;
  user_confirmed_at?: string | null;
  submitted_at?: string | null;
  submitted_payload: Record<string, any>;
  failure_reason?: string | null;
  handoff_url?: string | null;
  handoff_instructions?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ApplicationEventRecord {
  id: string;
  application_id: string;
  event_type: string;
  from_status?: string | null;
  to_status?: string | null;
  details: Record<string, any>;
  created_at?: string | null;
}

export interface PrepareApplicationResponse {
  application: ApplicationRecord;
  created: boolean;
  preview: ApplicationPreview;
}

export interface ApplicationResult {
  id?: string | null;
  application_id: string;
  status: ApplicationLifecycleStatus;
  destination: string;
  idempotency_key: string;
  submitted_fields: Record<string, any>;
  submitted_artifacts: string[];
  timestamp: string;
  failure_reason?: string | null;
  handoff_url?: string | null;
  handoff_instructions?: string | null;
}

export interface ApplicationSubmissionResponse {
  application: ApplicationRecord;
  result: ApplicationResult;
  duplicate_prevented: boolean;
}

export interface RetryApplicationResponse {
  application: ApplicationRecord;
  preview: ApplicationPreview;
  message: string;
}

export interface AssistedWorkflowStateResponse {
  workflow_id: string;
  user_id: string;
  application_id?: string | null;
  current_stage: string;
  is_paused: boolean;
  pause_reason?: string | null;
  idempotency_key?: string | null;
  destination_domain?: string | null;
  retry_count: number;
  application?: ApplicationRecord | null;
  preview?: ApplicationPreview | null;
  readiness?: ApplicationReadiness | null;
  application_result?: ApplicationResult | null;
  audit_trail: Array<{ stage: string; message: string; [k: string]: any }>;
  agent_runs: Array<Record<string, any>>;
  errors: string[];
  duplicate_prevented: boolean;
}

export const applicationsApi = {
  listAdapters: () => request<AdapterDescriptor[]>("/api/v1/applications/adapters"),

  checkReadiness: (body: {
    user_id: string;
    job_id?: string;
    package_id?: string;
    candidate_profile?: Record<string, any>;
    job_listing?: Record<string, any>;
    tailored_resume?: Record<string, any>;
    cover_letter?: Record<string, any>;
    form_answers?: Record<string, string>;
    is_package_approved?: boolean;
    runtime_flags?: Record<string, any>;
  }) =>
    request<ApplicationReadiness>("/api/v1/applications/readiness-check", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  previewApplication: (body: {
    user_id: string;
    job_id?: string;
    package_id?: string;
    candidate_profile?: Record<string, any>;
    job_listing?: Record<string, any>;
    tailored_resume?: Record<string, any>;
    cover_letter?: Record<string, any>;
    form_answers?: Record<string, string>;
    is_package_approved?: boolean;
    preferred_adapter?: string;
    runtime_flags?: Record<string, any>;
  }) =>
    request<ApplicationPreview>("/api/v1/applications/preview", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  prepare: (body: {
    user_id: string;
    job_id?: string;
    package_id?: string;
    candidate_profile?: Record<string, any>;
    job_listing?: Record<string, any>;
    tailored_resume?: Record<string, any>;
    cover_letter?: Record<string, any>;
    form_answers?: Record<string, string>;
    is_package_approved?: boolean;
    preferred_adapter?: string;
    runtime_flags?: Record<string, any>;
    allow_duplicate_for_job?: boolean;
  }) =>
    request<PrepareApplicationResponse>("/api/v1/applications/prepare", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  list: (userId: string, status?: ApplicationLifecycleStatus, jobId?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (status) qs.set("status", status);
    if (jobId) qs.set("job_id", jobId);
    return request<ApplicationRecord[]>(`/api/v1/applications?${qs.toString()}`);
  },

  get: (applicationId: string, userId: string) =>
    request<ApplicationRecord>(
      `/api/v1/applications/${applicationId}?user_id=${encodeURIComponent(userId)}`
    ),

  getEvents: (applicationId: string, userId: string) =>
    request<ApplicationEventRecord[]>(
      `/api/v1/applications/${applicationId}/events?user_id=${encodeURIComponent(userId)}`
    ),

  confirm: (
    applicationId: string,
    body: {
      user_id: string;
      confirmed_job_id: string;
      confirmed_destination_domain: string;
      confirmation_note?: string;
      submitted_payload?: Record<string, any>;
    }
  ) =>
    request<ApplicationRecord>(`/api/v1/applications/${applicationId}/confirm`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  submit: (
    applicationId: string,
    body: {
      user_id: string;
      idempotency_key: string;
      preferred_adapter?: string;
      runtime_flags?: Record<string, any>;
    }
  ) =>
    request<ApplicationSubmissionResponse>(`/api/v1/applications/${applicationId}/submit`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  retry: (
    applicationId: string,
    body: {
      user_id: string;
      reason?: string;
      form_answers?: Record<string, string>;
      is_package_approved?: boolean;
      runtime_flags?: Record<string, any>;
    }
  ) =>
    request<RetryApplicationResponse>(`/api/v1/applications/${applicationId}/retry`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  withdraw: (
    applicationId: string,
    body: {
      user_id: string;
      reason?: string;
    }
  ) =>
    request<ApplicationRecord>(`/api/v1/applications/${applicationId}/withdraw`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  startWorkflow: (body: {
    user_id: string;
    job_id?: string;
    package_id?: string;
    candidate_profile?: Record<string, any>;
    job_listing?: Record<string, any>;
    tailored_resume?: Record<string, any>;
    cover_letter?: Record<string, any>;
    form_answers?: Record<string, string>;
    is_package_approved?: boolean;
    preferred_adapter?: string;
    runtime_flags?: Record<string, any>;
    allow_duplicate_for_job?: boolean;
  }) =>
    request<AssistedWorkflowStateResponse>("/api/v1/applications/workflow/start", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getWorkflow: (workflowId: string, userId: string) =>
    request<AssistedWorkflowStateResponse>(
      `/api/v1/applications/workflow/${workflowId}?user_id=${encodeURIComponent(userId)}`
    ),

  confirmWorkflow: (
    workflowId: string,
    body: {
      user_id: string;
      confirmed_job_id: string;
      confirmed_destination_domain: string;
      confirmed?: boolean;
      confirmation_note?: string;
      runtime_flags?: Record<string, any>;
    }
  ) =>
    request<AssistedWorkflowStateResponse>(
      `/api/v1/applications/workflow/${workflowId}/confirm`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    ),

  retryWorkflow: (
    workflowId: string,
    body: {
      user_id: string;
      reason?: string;
      form_answers?: Record<string, string>;
      is_package_approved?: boolean;
      runtime_flags?: Record<string, any>;
    }
  ) =>
    request<AssistedWorkflowStateResponse>(
      `/api/v1/applications/workflow/${workflowId}/retry`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    ),
};

// ─── Audit Telemetry & User Notifications API (Week 4 Phase 6) ──────────────

export interface AgentRunRecord {
  id: string;
  workflow_id: string;
  agent_name: string;
  model_name: string;
  prompt_version: string;
  model_version: string;
  input_hash?: string | null;
  output_payload: Record<string, any>;
  tool_calls: Array<Record<string, any>>;
  tokens_used: number;
  duration_ms: number;
  status: string;
  created_at?: string | null;
}

export interface AuditEventRecord {
  id: string;
  user_id: string;
  workflow_id?: string | null;
  event_type: string;
  actor: string;
  details: Record<string, any>;
  created_at?: string | null;
}

export interface NotificationItem {
  id: string;
  severity: "success" | "info" | "warning" | "error";
  category: string;
  title: string;
  message: string;
  application_id?: string | null;
  job_id?: string | null;
  destination_domain?: string | null;
  action_url?: string | null;
  action_tab: "onboarding" | "matches" | "packages" | "interview" | "audit";
  created_at?: string | null;
}

export interface SecuritySummaryResponse {
  user_id: string;
  log_redaction_active: boolean;
  cross_user_header_guard_active: boolean;
  security_headers_active: boolean;
  rate_limit_enabled: boolean;
  general_rpm_limit: number;
  llm_rpm_limit: number;
  budget: {
    user_id: string;
    date_utc: string;
    requests_used: number;
    daily_request_limit: number;
    prompt_tokens_used: number;
    completion_tokens_used: number;
    total_tokens_used: number;
    daily_token_limit: number;
    remaining_tokens: number;
    remaining_requests: number;
  };
}

export const auditApi = {
  listRuns: (userId: string, workflowId?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (workflowId) qs.set("workflow_id", workflowId);
    return request<AgentRunRecord[]>(`/api/v1/audit/runs?${qs.toString()}`);
  },

  listEvents: (userId: string, eventType?: string) => {
    const qs = new URLSearchParams({ user_id: userId });
    if (eventType) qs.set("event_type", eventType);
    return request<AuditEventRecord[]>(`/api/v1/audit/events?${qs.toString()}`);
  },

  listNotifications: (userId: string) =>
    request<NotificationItem[]>(
      `/api/v1/audit/notifications?user_id=${encodeURIComponent(userId)}`
    ),

  securitySummary: (userId: string) =>
    request<SecuritySummaryResponse>(
      `/api/v1/audit/security-summary?user_id=${encodeURIComponent(userId)}`
    ),
};
