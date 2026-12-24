"use client";

import React, { useState } from "react";
import {
  FileText,
  ShieldCheck,
  CheckCircle,
  AlertTriangle,
  ArrowRight,
  Download,
  Eye,
  Lock,
  Sparkles,
  Mail,
  BookOpen,
  GraduationCap,
  Play,
  Copy,
  Check,
  KanbanSquare,
  Send,
} from "lucide-react";
import {
  ATSPreviewResponse,
  AssistedWorkflowStateResponse,
  MatchSummaryItem,
  applicationsApi,
  packagesApi,
  PreparedPackageResponse,
  researchApi,
} from "@/lib/api";
import { SourceCitationCards } from "@/components/SourceCitationCards";
import { ApplicationPreviewModal } from "@/components/ApplicationPreviewModal";
import { ApplicationStatusBoard } from "@/components/ApplicationStatusBoard";

interface ApplicationPackageCard {
  id: string;
  workflowId?: string;
  jobTitle: string;
  company: string;
  destinationDomain: string;
  readinessScore: number;
  blockers: string[];
  warnings: string[];
  tailoredResumeVersion: string;
  coverLetterSnippet: string;
  status: "ready_for_review" | "user_confirmed" | "submitted" | "handoff_required";
  prepared?: PreparedPackageResponse;
  candidateProfile?: Record<string, any>;
  jobListing?: Record<string, any>;
}

const DEMO_VERIFIED_CANDIDATE = {
  user_id: "usr_demo_01",
  full_name: "Alex Rivera",
  email: "alex.rivera@example.com",
  phone: "+1-415-555-0142",
  primary_location: "San Francisco, CA",
  total_years_experience: 6,
  work_authorization: "US Citizen",
  is_profile_confirmed: true,
  skills: [
    { name: "Python", category: "technical", verification_state: "verified_fact" },
    { name: "FastAPI", category: "technical", verification_state: "verified_fact" },
    { name: "PostgreSQL", category: "technical", verification_state: "verified_fact" },
  ],
  experience: [
    {
      company: "DataFlow Corp",
      title: "Senior Backend Engineer",
      location: "San Francisco, CA",
      start_date: "2021-01",
      end_date: "Present",
      is_current: true,
      highlights: [
        "Built asynchronous Python and FastAPI ingestion services backed by PostgreSQL.",
      ],
      skills_used: ["Python", "FastAPI", "PostgreSQL"],
      evidence: {
        source_type: "resume_text",
        source_identifier: "resume_page_1",
        raw_snippet: "Senior Backend Engineer at DataFlow Corp",
      },
    },
  ],
};

const SAMPLE_PACKAGES: ApplicationPackageCard[] = [
  {
    id: "pkg_01",
    jobTitle: "Senior Backend Engineer (Python / Distributed Systems)",
    company: "CloudScale Data Technologies",
    destinationDomain: "jobs.lever.co/cloudscale",
    readinessScore: 100,
    blockers: [],
    warnings: ["Ensure contact phone includes international country code"],
    tailoredResumeVersion: "v1.2 (Targeted: High-throughput ingestion & PostgreSQL)",
    coverLetterSnippet:
      "Dear CloudScale Hiring Team, I am writing to express my strong interest in the Senior Backend Engineer position. With 5+ years building asynchronous Python microservices and scaling PostgreSQL workloads, I look forward to contributing immediately...",
    status: "ready_for_review",
    candidateProfile: DEMO_VERIFIED_CANDIDATE,
    jobListing: {
      id: "job_cloudscale_01",
      source_name: "lever",
      source_url: "https://jobs.lever.co/cloudscale/senior-backend",
      destination_url: "https://jobs.lever.co/cloudscale/senior-backend",
      title: "Senior Backend Engineer (Python / Distributed Systems)",
      organization: "CloudScale Data Technologies",
      location: "San Francisco, CA",
      work_mode: "hybrid",
      seniority: "senior",
      skills_required: ["Python", "FastAPI", "PostgreSQL"],
      skills_preferred: ["Kafka"],
      description_text:
        "Build asynchronous Python and FastAPI microservices backed by PostgreSQL.",
      content_hash: "sample_hash_pkg_01",
      is_active: true,
    },
  },
  {
    id: "pkg_02",
    jobTitle: "Lead AI Application Architect",
    company: "Synthetix Labs",
    destinationDomain: "boards.greenhouse.io/synthetix",
    readinessScore: 85,
    blockers: ["Work authorization proof requires user upload in preferences"],
    warnings: ["Container orchestration experience should be highlighted in intro"],
    tailoredResumeVersion: "v1.1 (Targeted: Architecture leadership & LLM systems)",
    coverLetterSnippet:
      "To the Synthetix Labs Engineering Team, My background in distributed orchestration and LangGraph state machines aligns cleanly with your core platform objectives...",
    status: "ready_for_review",
    candidateProfile: {
      ...DEMO_VERIFIED_CANDIDATE,
      work_authorization: null,
    },
    jobListing: {
      id: "job_synthetix_02",
      source_name: "greenhouse",
      source_url: "https://boards.greenhouse.io/synthetix/jobs/902",
      destination_url: "https://boards.greenhouse.io/synthetix/jobs/902",
      title: "Lead AI Application Architect",
      organization: "Synthetix Labs",
      location: "Remote",
      work_mode: "remote",
      seniority: "lead",
      skills_required: ["Python", "LangGraph"],
      skills_preferred: ["Kubernetes"],
      description_text: "Lead distributed orchestration and LangGraph agent architecture.",
      content_hash: "sample_hash_pkg_02",
      is_active: true,
    },
  },
];

type WorkspaceTab = "resume" | "cover" | "email" | "research" | "interview";
type ViewMode = "packages" | "status_board";

interface ApplicationPackagesViewProps {
  candidateProfile?: Record<string, any>;
  shortlistedMatches?: MatchSummaryItem[];
}

export const ApplicationPackagesView: React.FC<ApplicationPackagesViewProps> = ({
  candidateProfile,
  shortlistedMatches = [],
}) => {
  const [packages, setPackages] = useState<ApplicationPackageCard[]>(SAMPLE_PACKAGES);
  const [viewMode, setViewMode] = useState<ViewMode>("packages");
  const [previewPackage, setPreviewPackage] = useState<ApplicationPackageCard | null>(null);
  const [workspaceTab, setWorkspaceTab] = useState<WorkspaceTab>("resume");
  const [isPreparing, setIsPreparing] = useState(false);
  const [preparingShortlistId, setPreparingShortlistId] = useState<string | null>(null);
  const [exportingPkgId, setExportingPkgId] = useState<string | null>(null);
  const [exportingDocKey, setExportingDocKey] = useState<string | null>(null);
  const [atsPreview, setAtsPreview] = useState<ATSPreviewResponse | null>(null);
  const [isCheckingAts, setIsCheckingAts] = useState(false);
  const [launchingAppPkgId, setLaunchingAppPkgId] = useState<string | null>(null);
  const [activeWorkflowModal, setActiveWorkflowModal] =
    useState<AssistedWorkflowStateResponse | null>(null);
  const [statusRefreshTrigger, setStatusRefreshTrigger] = useState(0);
  const [prepareError, setPrepareError] = useState<string | null>(null);
  const [copiedEmail, setCopiedEmail] = useState(false);

  const prepareForTargetJob = async (targetJob: Record<string, any>, shortlistKey?: string) => {
    if (shortlistKey) {
      setPreparingShortlistId(shortlistKey);
    } else {
      setIsPreparing(true);
    }
    setPrepareError(null);
    const liveCandidate = candidateProfile
      ? { user_id: "usr_demo_01", ...candidateProfile }
      : DEMO_VERIFIED_CANDIDATE;

    try {
      const prepared = await packagesApi.preparePackage({
        user_id: "usr_demo_01",
        save_to_db: true,
        candidate_profile: liveCandidate,
        job_listing: targetJob,
      });

      const coverParagraphs = prepared.cover_letter?.paragraphs || [];
      const firstPara =
        coverParagraphs.length > 0
          ? coverParagraphs.map((p: any) => p.text).join(" ")
          : "Grounded cover letter generated.";

      let destinationDomain = "external";
      try {
        if (targetJob.destination_url || targetJob.source_url) {
          destinationDomain = new URL(
            String(targetJob.destination_url || targetJob.source_url)
          ).hostname;
        }
      } catch {
        destinationDomain = String(targetJob.source_name || "external");
      }

      const newCard: ApplicationPackageCard = {
        id: prepared.package_id || prepared.workflow_id,
        workflowId: prepared.workflow_id,
        jobTitle: String(targetJob.title || "Tailored Role"),
        company: String(targetJob.organization || "Target Company"),
        destinationDomain,
        readinessScore: prepared.policy_review?.passed ? 100 : 85,
        blockers: [],
        warnings: prepared.tailored_resume?.unsupported_claim_warnings || [],
        tailoredResumeVersion: `Workflow ${prepared.workflow_id} (${prepared.current_stage})`,
        coverLetterSnippet: firstPara,
        status: prepared.is_user_approved ? "user_confirmed" : "ready_for_review",
        prepared,
        candidateProfile: liveCandidate,
        jobListing: targetJob,
      };
      setPackages((prev) => [newCard, ...prev]);
      setPreviewPackage(newCard);
      setWorkspaceTab("resume");
    } catch (err: any) {
      setPrepareError(err?.message || "Failed to execute LangGraph preparation workflow.");
    } finally {
      setIsPreparing(false);
      setPreparingShortlistId(null);
    }
  };

  const handleRunLiveWorkflow = async () => {
    const liveJob = {
      id: "job_cloudscale_live",
      source_name: "lever",
      source_url: "https://jobs.lever.co/cloudscale/senior-backend-live",
      destination_url: "https://jobs.lever.co/cloudscale/senior-backend-live",
      title: "Senior Backend Engineer",
      organization: "CloudScale Data Technologies",
      location: "San Francisco, CA",
      work_mode: "hybrid",
      seniority: "senior",
      skills_required: ["Python", "FastAPI", "PostgreSQL", "Kafka"],
      skills_preferred: ["Kubernetes"],
      description_text:
        "CloudScale Data Technologies is hiring a Senior Backend Engineer to build Python/FastAPI and PostgreSQL ingestion pipelines.",
      content_hash: "live_demo_hash_01",
      is_active: true,
    };
    await prepareForTargetJob(liveJob);
  };

  const handlePrepareShortlistedMatch = async (match: MatchSummaryItem) => {
    const key = match.job_id || match.title;
    const targetJob = {
      id: match.job_id || `job_${Date.now()}`,
      source_name: match.source_name || "tavily",
      source_url: match.source_url || match.destination_url || "https://example.com/jobs",
      destination_url: match.destination_url || match.source_url || "https://example.com/jobs",
      title: match.title,
      organization: match.organization,
      location: match.location || "Remote",
      work_mode: match.work_mode || "remote",
      seniority: match.seniority || "mid",
      skills_required: [],
      skills_preferred: [],
      description_text:
        match.description_text || `${match.title} at ${match.organization} (${match.location})`,
      content_hash: `shortlist_${key}`,
      is_active: true,
    };
    await prepareForTargetJob(targetJob, key);
  };

  const handleExportZip = async (pkg: ApplicationPackageCard) => {
    setExportingPkgId(pkg.id);
    setPrepareError(null);
    try {
      const formAnswers: Record<string, string> = {};
      for (const ans of pkg.prepared?.question_answers?.answers || []) {
        if (ans?.question) {
          formAnswers[String(ans.question)] = String(ans.answer || "");
        }
      }
      const blob = await packagesApi.exportBundleZip({
        user_id: pkg.prepared?.user_id || "usr_demo_01",
        package_id: pkg.prepared?.package_id || pkg.id,
        job_id: pkg.prepared?.job_id || pkg.jobListing?.id || pkg.id,
        job_title: pkg.jobTitle,
        company: pkg.company,
        tailored_resume: pkg.prepared?.tailored_resume || {
          job_title: pkg.jobTitle,
          organization: pkg.company,
          full_markdown_text: `# ${pkg.jobTitle} — ${pkg.company}\n\n${pkg.tailoredResumeVersion}`,
        },
        cover_letter: pkg.prepared?.cover_letter || {
          full_text: pkg.coverLetterSnippet,
        },
        form_answers: formAnswers,
        email_drafts: pkg.prepared?.email_drafts || [],
        unsupported_claim_warnings: pkg.warnings,
        is_user_approved: pkg.status === "user_confirmed" || pkg.status === "submitted",
      });

      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const slug = `${pkg.company}_${pkg.jobTitle}`.toLowerCase().replace(/[^a-z0-9]+/g, "_");
      a.download = `agentflow_${slug.slice(0, 40)}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setPrepareError(err?.message || "Failed to export application package ZIP.");
    } finally {
      setExportingPkgId(null);
    }
  };

  const handleExportDocument = async (
    pkg: ApplicationPackageCard,
    docType: "resume" | "cover_letter",
    format: "pdf" | "docx"
  ) => {
    const busyKey = `${pkg.id}:${docType}:${format}`;
    setExportingDocKey(busyKey);
    setPrepareError(null);
    try {
      const blob = await packagesApi.exportDocument({
        user_id: pkg.prepared?.user_id || "usr_demo_01",
        doc_type: docType,
        format,
        job_title: pkg.jobTitle,
        company: pkg.company,
        candidate_profile: pkg.candidateProfile || DEMO_VERIFIED_CANDIDATE,
        tailored_resume: pkg.prepared?.tailored_resume || {
          job_title: pkg.jobTitle,
          organization: pkg.company,
          full_markdown_text: `# ${pkg.jobTitle} — ${pkg.company}\n\n${pkg.tailoredResumeVersion}`,
        },
        cover_letter: pkg.prepared?.cover_letter || {
          full_text: pkg.coverLetterSnippet,
        },
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const slug = `${pkg.company}_${docType}`.toLowerCase().replace(/[^a-z0-9]+/g, "_");
      a.download = `agentflow_${slug.slice(0, 40)}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setPrepareError(err?.message || `Failed to export ${docType} (${format.toUpperCase()}).`);
    } finally {
      setExportingDocKey(null);
    }
  };

  const handleRunAtsPreview = async (pkg: ApplicationPackageCard) => {
    setIsCheckingAts(true);
    setPrepareError(null);
    try {
      const res = await packagesApi.atsPreview({
        user_id: pkg.prepared?.user_id || "usr_demo_01",
        job_title: pkg.jobTitle,
        company: pkg.company,
        candidate_profile: pkg.candidateProfile || DEMO_VERIFIED_CANDIDATE,
        tailored_resume: pkg.prepared?.tailored_resume || {
          job_title: pkg.jobTitle,
          organization: pkg.company,
          full_markdown_text: `# ${pkg.jobTitle} — ${pkg.company}\n\n${pkg.tailoredResumeVersion}`,
        },
      });
      setAtsPreview(res);
    } catch (err: any) {
      setPrepareError(err?.message || "Failed to verify ATS PDF/DOCX extraction.");
    } finally {
      setIsCheckingAts(false);
    }
  };

  const handleOpenApplicationPreview = async (pkg: ApplicationPackageCard) => {
    setLaunchingAppPkgId(pkg.id);
    setPrepareError(null);
    try {
      const formAnswers: Record<string, string> = {};
      for (const ans of pkg.prepared?.question_answers?.answers || []) {
        if (ans?.question) {
          formAnswers[String(ans.question)] = String(ans.answer || "");
        }
      }

      const started = await applicationsApi.startWorkflow({
        user_id: pkg.prepared?.user_id || "usr_demo_01",
        job_id: pkg.prepared?.job_id || pkg.jobListing?.id,
        package_id: pkg.prepared?.package_id || undefined,
        candidate_profile: pkg.candidateProfile || DEMO_VERIFIED_CANDIDATE,
        job_listing: pkg.jobListing,
        tailored_resume: pkg.prepared?.tailored_resume || {
          title: pkg.tailoredResumeVersion,
          full_markdown_text: `# ${pkg.jobTitle}\n${pkg.tailoredResumeVersion}`,
          unsupported_claim_warnings: pkg.warnings,
        },
        cover_letter: pkg.prepared?.cover_letter || {
          full_text: pkg.coverLetterSnippet,
        },
        form_answers: formAnswers,
        is_package_approved: pkg.blockers.length === 0,
      });

      setActiveWorkflowModal(started);
      setStatusRefreshTrigger((n) => n + 1);
    } catch (err: any) {
      setPrepareError(
        err?.message || "Failed to initialize AssistedApplicationWorkflow preview."
      );
    } finally {
      setLaunchingAppPkgId(null);
    }
  };

  const handleWorkflowModalStateUpdated = (updated: AssistedWorkflowStateResponse) => {
    setActiveWorkflowModal(updated);
    setStatusRefreshTrigger((n) => n + 1);
    const nextStage = updated.application?.status || updated.current_stage;
    if (nextStage === "submitted" || nextStage === "handoff_required") {
      const targetJobId = updated.preview?.job_id;
      setPackages((prev) =>
        prev.map((item) =>
          item.jobListing?.id === targetJobId || item.prepared?.job_id === targetJobId
            ? { ...item, status: nextStage }
            : item
        )
      );
    }
  };

  const confirmPackage = async (pkg: ApplicationPackageCard) => {
    if (pkg.prepared?.package_id) {
      try {
        await packagesApi.approvePackage(pkg.prepared.package_id, {
          user_id: pkg.prepared.user_id,
          workflow_id: pkg.workflowId,
          approved: true,
        });
      } catch {
        // Fallback to local state update in demo mode
      }
    }
    setPackages((prev) =>
      prev.map((item) =>
        item.id === pkg.id ? { ...item, status: "user_confirmed" } : item
      )
    );
  };

  return (
    <div className="space-y-6">
      {/* Top Banner & Mode Switcher */}
      <div className="p-4 bg-app-card rounded-xl border border-border-default shadow-dark-sm flex flex-col lg:flex-row items-start lg:items-center justify-between gap-3">
        <div className="flex items-center space-x-3">
          <div className="p-2.5 rounded-lg bg-accent-purple/10 border border-accent-purple/20 text-accent-purple">
            <FileText className="w-5 h-5" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-content-primary">
              Application Readiness, Preview Gate & Status Board
            </h3>
            <p className="text-xs text-content-secondary">
              LangGraph-orchestrated tailored documents, per-job confirmation preview, safe handoff, and live application lifecycle tracking.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center p-1 rounded-lg bg-app-cardSecondary border border-border-subtle">
            <button
              onClick={() => setViewMode("packages")}
              className={`flex items-center space-x-1.5 px-3 py-1 rounded-md text-xs font-semibold transition ${
                viewMode === "packages"
                  ? "bg-accent-primary text-white"
                  : "text-content-secondary hover:text-content-primary"
              }`}
            >
              <FileText className="w-3.5 h-3.5" />
              <span>Tailored Packages</span>
            </button>
            <button
              onClick={() => setViewMode("status_board")}
              className={`flex items-center space-x-1.5 px-3 py-1 rounded-md text-xs font-semibold transition ${
                viewMode === "status_board"
                  ? "bg-accent-primary text-white"
                  : "text-content-secondary hover:text-content-primary"
              }`}
            >
              <KanbanSquare className="w-3.5 h-3.5" />
              <span>Status Board</span>
            </button>
          </div>

          <button
            onClick={handleRunLiveWorkflow}
            disabled={isPreparing}
            className="flex items-center space-x-1.5 px-3 py-1.5 rounded-lg bg-accent-primary hover:bg-accent-primary/90 text-white text-xs font-semibold transition disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            <span>{isPreparing ? "Running Workflow..." : "Prepare Package (LangGraph)"}</span>
          </button>

          <div className="flex items-center space-x-1.5 text-xs font-semibold px-3 py-1.5 rounded-full bg-accent-emerald/10 text-accent-emerald border border-accent-emerald/25">
            <ShieldCheck className="w-3.5 h-3.5" />
            <span>Human Gate Active</span>
          </div>
        </div>
      </div>

      {prepareError && (
        <div className="p-3 rounded-lg bg-accent-rose/10 border border-accent-rose/25 text-xs text-accent-rose">
          {prepareError}
        </div>
      )}

      {viewMode === "status_board" ? (
        <ApplicationStatusBoard
          userId="usr_demo_01"
          refreshTrigger={statusRefreshTrigger}
        />
      ) : (
        <div className="space-y-4">
          {shortlistedMatches.length > 0 && (
            <div className="bg-app-card rounded-xl border border-accent-primary/30 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center space-x-2">
                  <Sparkles className="w-4 h-4 text-accent-primary" />
                  <h4 className="text-xs font-bold text-content-primary uppercase tracking-wider">
                    Confirmed Shortlist ({shortlistedMatches.length} Role
                    {shortlistedMatches.length > 1 ? "s" : ""})
                  </h4>
                </div>
                <span className="text-[11px] text-content-secondary">
                  One-click tailored resume, cover letter, Q&amp;A &amp; outreach draft via Groq + LangGraph
                </span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {shortlistedMatches.map((m) => {
                  const key = m.job_id || m.title;
                  const isBusy = preparingShortlistId === key;
                  return (
                    <div
                      key={key}
                      className="p-3 rounded-lg bg-app-cardSecondary border border-border-subtle flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <p className="text-xs font-semibold text-content-primary truncate">
                          {m.title}
                        </p>
                        <p className="text-[11px] text-content-secondary truncate">
                          {m.organization} • {Math.round(m.composite_score * 100)}% fit
                        </p>
                      </div>
                      <button
                        onClick={() => handlePrepareShortlistedMatch(m)}
                        disabled={isBusy}
                        className="px-3 py-1.5 rounded-lg bg-accent-primary hover:bg-blue-600 disabled:opacity-50 text-white text-[11px] font-semibold whitespace-nowrap transition"
                      >
                        {isBusy ? "Preparing..." : "Prepare Package"}
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        {packages.map((pkg) => (
          <div
            key={pkg.id}
            className="bg-app-card rounded-xl border border-border-default p-5 shadow-dark-sm space-y-4 hover:border-border-active/40 transition"
          >
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-border-subtle pb-3">
              <div>
                <span className="text-[10px] uppercase font-bold text-content-muted">Target Role</span>
                <h4 className="text-base font-bold text-content-primary">{pkg.jobTitle}</h4>
                <p className="text-xs text-content-secondary mt-0.5">
                  {pkg.company} • Destination:{" "}
                  <span className="font-mono text-accent-secondary">{pkg.destinationDomain}</span>
                </p>
              </div>

              <div className="flex items-center space-x-2">
                <span className="text-xs font-mono px-2.5 py-1 rounded-lg bg-app-cardSecondary border border-border-subtle text-content-primary">
                  Readiness:{" "}
                  <strong className={pkg.readinessScore === 100 ? "text-accent-emerald" : "text-accent-amber"}>
                    {pkg.readinessScore}%
                  </strong>
                </span>
                {pkg.status === "user_confirmed" ? (
                  <span className="text-xs font-semibold px-2.5 py-1 rounded-lg bg-accent-emerald/10 text-accent-emerald border border-accent-emerald/20 flex items-center space-x-1">
                    <CheckCircle className="w-3 h-3" />
                    <span>Approved</span>
                  </span>
                ) : (
                  <span className="text-xs font-semibold px-2.5 py-1 rounded-lg bg-accent-amber/10 text-accent-amber border border-accent-amber/20 flex items-center space-x-1">
                    <Lock className="w-3 h-3" />
                    <span>Pending Gate</span>
                  </span>
                )}
              </div>
            </div>

            {/* Document versions */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
              <div className="p-3 bg-app-cardSecondary rounded-lg border border-border-subtle space-y-1">
                <p className="font-bold text-content-primary flex items-center">
                  <FileText className="w-3.5 h-3.5 text-accent-primary mr-1.5" />
                  Tailored Resume Version
                </p>
                <p className="text-content-secondary font-mono text-[11px]">{pkg.tailoredResumeVersion}</p>
                <p className="text-content-muted text-[11px]">
                  Strictly derived from verified candidate profile evidence.
                </p>
              </div>

              <div className="p-3 bg-app-cardSecondary rounded-lg border border-border-subtle space-y-1">
                <p className="font-bold text-content-primary flex items-center">
                  <Sparkles className="w-3.5 h-3.5 text-accent-purple mr-1.5" />
                  Grounded Cover Letter
                </p>
                <p className="text-content-secondary line-clamp-2 text-[11px] italic">
                  &ldquo;{pkg.coverLetterSnippet}&rdquo;
                </p>
              </div>
            </div>

            {/* Blockers or Warnings */}
            {pkg.blockers.length > 0 && (
              <div className="p-3 rounded-lg bg-accent-rose/10 border border-accent-rose/25 text-xs text-accent-rose flex items-start space-x-2">
                <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                <div>
                  <p className="font-bold">Submission Blocked:</p>
                  <p>{pkg.blockers.join(", ")}</p>
                </div>
              </div>
            )}

            {/* Actions & Confirmation Gate */}
            <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={() => {
                    setPreviewPackage(pkg);
                    setAtsPreview(null);
                    setWorkspaceTab("resume");
                  }}
                  className="px-3 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel text-content-primary text-xs font-medium border border-border-subtle flex items-center space-x-1.5 transition"
                >
                  <Eye className="w-3.5 h-3.5" />
                  <span>Open Interactive Workspace</span>
                </button>
                <button
                  onClick={() => handleExportDocument(pkg, "resume", "pdf")}
                  disabled={exportingDocKey === `${pkg.id}:resume:pdf`}
                  className="px-2.5 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel disabled:opacity-50 text-accent-secondary text-xs font-semibold border border-border-subtle flex items-center space-x-1 transition"
                  title="Download ATS-safe single-column PDF resume"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>{exportingDocKey === `${pkg.id}:resume:pdf` ? "PDF..." : "Resume PDF"}</span>
                </button>
                <button
                  onClick={() => handleExportDocument(pkg, "resume", "docx")}
                  disabled={exportingDocKey === `${pkg.id}:resume:docx`}
                  className="px-2.5 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel disabled:opacity-50 text-accent-emerald text-xs font-semibold border border-border-subtle flex items-center space-x-1 transition"
                  title="Download clean single-column Word (.docx) resume"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>{exportingDocKey === `${pkg.id}:resume:docx` ? "DOCX..." : "Resume DOCX"}</span>
                </button>
                <button
                  onClick={() => handleExportZip(pkg)}
                  disabled={exportingPkgId === pkg.id}
                  className="px-3 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel disabled:opacity-50 text-content-secondary hover:text-content-primary text-xs font-medium border border-border-subtle flex items-center space-x-1.5 transition"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>
                    {exportingPkgId === pkg.id ? "Exporting..." : "Export Package (.zip)"}
                  </span>
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {pkg.status === "submitted" || pkg.status === "handoff_required" ? (
                  <button
                    onClick={() => setViewMode("status_board")}
                    className="px-4 py-2 rounded-lg bg-accent-emerald/15 text-accent-emerald border border-accent-emerald/30 text-xs font-bold flex items-center space-x-1.5"
                  >
                    <CheckCircle className="w-3.5 h-3.5" />
                    <span>
                      {pkg.status === "handoff_required"
                        ? "Handoff Prepared (View Board)"
                        : "Submitted (View Board)"}
                    </span>
                  </button>
                ) : (
                  <div className="flex items-center space-x-2">
                    {pkg.status !== "user_confirmed" && (
                      <button
                        onClick={() => confirmPackage(pkg)}
                        disabled={pkg.blockers.length > 0}
                        className="px-3 py-2 rounded-lg bg-app-cardSecondary hover:bg-app-panel disabled:opacity-40 disabled:cursor-not-allowed text-content-primary text-xs font-semibold border border-border-subtle flex items-center space-x-1.5 transition"
                      >
                        <Lock className="w-3.5 h-3.5" />
                        <span>Approve Package</span>
                      </button>
                    )}

                    <button
                      onClick={() => handleOpenApplicationPreview(pkg)}
                      disabled={launchingAppPkgId === pkg.id}
                      className="px-4 py-2 rounded-lg bg-accent-emerald hover:bg-emerald-600 disabled:opacity-50 text-white text-xs font-bold flex items-center space-x-1.5 shadow-dark-sm transition"
                    >
                      <Send className="w-3.5 h-3.5" />
                      <span>
                        {launchingAppPkgId === pkg.id
                          ? "Running Readiness..."
                          : "Review and submit application"}
                      </span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        ))}
        </div>
      )}

      {/* Multi-Tab Interactive Package Workspace Modal */}
      {previewPackage && (
        <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-app-card border border-border-default rounded-2xl max-w-4xl w-full max-h-[88vh] flex flex-col shadow-dark-lg text-xs">
            {/* Modal Header */}
            <div className="flex justify-between items-center border-b border-border-subtle px-6 py-4">
              <div>
                <h4 className="font-bold text-sm text-content-primary">
                  Package Workspace: {previewPackage.jobTitle}
                </h4>
                <p className="text-[11px] text-content-muted">
                  {previewPackage.company} • https://{previewPackage.destinationDomain}
                </p>
              </div>
              <button
                onClick={() => setPreviewPackage(null)}
                className="text-content-muted hover:text-content-primary p-1.5 rounded-lg hover:bg-app-panel"
              >
                ✕
              </button>
            </div>

            {/* Workspace Sub-Navigation */}
            <div className="flex flex-wrap gap-1.5 px-6 py-3 border-b border-border-subtle bg-app-cardSecondary/40">
              {(
                [
                  { key: "resume", label: "Resume Diffs", icon: <FileText className="w-3.5 h-3.5" /> },
                  { key: "cover", label: "Cover Letter & Q&A", icon: <Sparkles className="w-3.5 h-3.5" /> },
                  { key: "email", label: "Email Drafts", icon: <Mail className="w-3.5 h-3.5" /> },
                  { key: "research", label: "Research Cards", icon: <BookOpen className="w-3.5 h-3.5" /> },
                  { key: "interview", label: "Interview Prep", icon: <GraduationCap className="w-3.5 h-3.5" /> },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.key}
                  onClick={() => setWorkspaceTab(tab.key)}
                  className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg font-medium transition ${
                    workspaceTab === tab.key
                      ? "bg-accent-primary text-white"
                      : "bg-app-bg text-content-secondary hover:text-content-primary border border-border-subtle"
                  }`}
                >
                  {tab.icon}
                  <span>{tab.label}</span>
                </button>
              ))}
            </div>

            {/* Workspace Content */}
            <div className="p-6 overflow-y-auto space-y-4 flex-1">
              {workspaceTab === "resume" && (
                <div className="space-y-4">
                  {/* ATS-Clean PDF / DOCX Export & Round-Trip Parser Check */}
                  <div className="p-3.5 rounded-lg bg-app-cardSecondary border border-border-default space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="font-semibold text-content-primary text-xs">
                          ATS-Clean Single-Column Exports (Typst / ReportLab + python-docx)
                        </p>
                        <p className="text-[11px] text-content-secondary">
                          Verify machine-readable PDF/DOCX extraction before uploading to employer portals.
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          onClick={() => handleExportDocument(previewPackage, "resume", "pdf")}
                          className="px-2.5 py-1.5 rounded bg-accent-primary/15 text-accent-secondary border border-accent-primary/30 text-[11px] font-semibold flex items-center space-x-1 hover:bg-accent-primary/25 transition"
                        >
                          <Download className="w-3 h-3" />
                          <span>Resume .pdf</span>
                        </button>
                        <button
                          onClick={() => handleExportDocument(previewPackage, "resume", "docx")}
                          className="px-2.5 py-1.5 rounded bg-accent-emerald/15 text-accent-emerald border border-accent-emerald/30 text-[11px] font-semibold flex items-center space-x-1 hover:bg-accent-emerald/25 transition"
                        >
                          <Download className="w-3 h-3" />
                          <span>Resume .docx</span>
                        </button>
                        <button
                          onClick={() => handleExportDocument(previewPackage, "cover_letter", "pdf")}
                          className="px-2.5 py-1.5 rounded bg-app-bg text-content-primary border border-border-subtle text-[11px] font-medium flex items-center space-x-1 hover:border-border-active transition"
                        >
                          <Download className="w-3 h-3" />
                          <span>Cover .pdf</span>
                        </button>
                        <button
                          onClick={() => handleRunAtsPreview(previewPackage)}
                          disabled={isCheckingAts}
                          className="px-2.5 py-1.5 rounded bg-accent-purple/15 text-accent-purple border border-accent-purple/30 text-[11px] font-semibold hover:bg-accent-purple/25 disabled:opacity-50 transition"
                        >
                          {isCheckingAts ? "Inspecting..." : "Inspect ATS Parser Output"}
                        </button>
                      </div>
                    </div>

                    {atsPreview && (
                      <div className="p-3 rounded-lg bg-app-bg border border-border-subtle space-y-2 text-[11px]">
                        <div className="flex flex-wrap items-center gap-3">
                          <span
                            className={`px-2 py-0.5 rounded font-semibold ${
                              atsPreview.ats_safe_single_column
                                ? "bg-accent-emerald/15 text-accent-emerald"
                                : "bg-accent-amber/15 text-accent-amber"
                            }`}
                          >
                            {atsPreview.ats_safe_single_column
                              ? "ATS Parseable (Single-Column)"
                              : "Check Warnings"}
                          </span>
                          <span className="text-content-muted">
                            Engine: <strong className="text-content-primary">{atsPreview.pdf_engine}</strong>
                          </span>
                          <span className="text-content-muted">
                            PDF: {atsPreview.pdf_word_count} words ({Math.round(atsPreview.pdf_size_bytes / 1024)} KB)
                          </span>
                          <span className="text-content-muted">
                            DOCX: {atsPreview.docx_word_count} words ({Math.round(atsPreview.docx_size_bytes / 1024)} KB)
                          </span>
                        </div>
                        <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap font-mono text-[10px] text-content-secondary bg-app-cardSecondary p-2.5 rounded border border-border-subtle">
                          {atsPreview.pdf_extracted_preview}
                        </pre>
                      </div>
                    )}
                  </div>

                  <p className="font-semibold text-content-primary">
                    Tailored Resume & Visible Change Analysis
                  </p>
                  {previewPackage.prepared?.tailored_resume?.diff_analysis ? (
                    <div className="space-y-2.5">
                      <div className="flex flex-wrap gap-1.5">
                        {(previewPackage.prepared.tailored_resume.diff_analysis.emphasized_skills || []).map(
                          (skill: string) => (
                            <span
                              key={skill}
                              className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 text-[11px]"
                            >
                              + {skill}
                            </span>
                          )
                        )}
                      </div>
                      {(previewPackage.prepared.tailored_resume.diff_analysis.section_diffs || []).map(
                        (diff: any, i: number) => (
                          <div
                            key={i}
                            className="p-3 rounded-lg bg-app-bg border border-border-subtle space-y-1"
                          >
                            <div className="flex justify-between text-[11px] font-semibold">
                              <span className="text-accent-secondary">{diff.section_name}</span>
                              <span className="uppercase text-content-muted">{diff.change_type}</span>
                            </div>
                            <p className="text-content-secondary">{diff.explanation || diff.rationale}</p>
                          </div>
                        )
                      )}
                    </div>
                  ) : (
                    <p className="p-3 bg-app-cardSecondary rounded-lg border border-border-subtle text-content-secondary">
                      {previewPackage.tailoredResumeVersion} — Run &ldquo;Prepare Package (LangGraph)&rdquo; to inspect live section diffs.
                    </p>
                  )}
                </div>
              )}

              {workspaceTab === "cover" && (
                <div className="space-y-3">
                  <p className="font-semibold text-content-primary">Grounded Cover Letter</p>
                  <p className="p-3.5 bg-app-cardSecondary rounded-lg border border-border-subtle text-content-secondary leading-relaxed">
                    {previewPackage.coverLetterSnippet}
                  </p>
                  {previewPackage.prepared?.question_answers?.answers && (
                    <div className="space-y-2 pt-2">
                      <p className="font-semibold text-content-primary">Application Questions</p>
                      {previewPackage.prepared.question_answers.answers.map((ans: any, i: number) => (
                        <div
                          key={i}
                          className="p-3 rounded-lg bg-app-bg border border-border-subtle space-y-1"
                        >
                          <p className="font-medium text-content-primary">{ans.question}</p>
                          <p className="text-content-secondary">{ans.answer}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {workspaceTab === "email" && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <p className="font-semibold text-content-primary">
                      Outreach Email Draft (Never Auto-Sent)
                    </p>
                    <span className="px-2 py-0.5 rounded bg-amber-500/10 text-amber-400 border border-amber-500/20 text-[10px] font-semibold">
                      Draft Only — Copy & Review Before Sending
                    </span>
                  </div>
                  {previewPackage.prepared?.email_drafts?.[0] ? (
                    <div className="p-4 rounded-lg bg-app-bg border border-border-subtle space-y-2">
                      <div className="flex justify-between items-center">
                        <span className="font-semibold text-content-primary">
                          Subject: {previewPackage.prepared.email_drafts[0].subject}
                        </span>
                        <button
                          onClick={() => {
                            navigator.clipboard?.writeText(
                              `${previewPackage.prepared?.email_drafts[0].subject}\n\n${previewPackage.prepared?.email_drafts[0].body}`
                            );
                            setCopiedEmail(true);
                            setTimeout(() => setCopiedEmail(false), 1500);
                          }}
                          className="flex items-center space-x-1 px-2.5 py-1 rounded bg-app-cardSecondary hover:bg-app-panel border border-border-subtle"
                        >
                          {copiedEmail ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                          <span>{copiedEmail ? "Copied" : "Copy"}</span>
                        </button>
                      </div>
                      <pre className="whitespace-pre-wrap font-sans text-content-secondary leading-relaxed">
                        {previewPackage.prepared.email_drafts[0].body}
                      </pre>
                    </div>
                  ) : (
                    <p className="text-content-muted">
                      Run &ldquo;Prepare Package (LangGraph)&rdquo; to generate personalized recruiter outreach drafts.
                    </p>
                  )}
                </div>
              )}

              {workspaceTab === "research" && (
                <div>
                  {previewPackage.prepared?.interview_plan?.sources ? (
                    <SourceCitationCards
                      sources={previewPackage.prepared.interview_plan.sources}
                      companyName={previewPackage.company}
                      onReportSource={async (sourceId, reason) => {
                        await researchApi.reportSource(sourceId, reason);
                      }}
                      onDeleteSource={async (sourceId) => {
                        await researchApi.deleteSource(sourceId);
                      }}
                    />
                  ) : (
                    <p className="text-content-muted">
                      Run &ldquo;Prepare Package (LangGraph)&rdquo; to populate allowlisted source citation cards.
                    </p>
                  )}
                </div>
              )}

              {workspaceTab === "interview" && (
                <div className="space-y-3">
                  <p className="font-semibold text-content-primary">
                    Role-Tailored Interview Questions
                  </p>
                  {previewPackage.prepared?.interview_plan?.questions ? (
                    <div className="space-y-2">
                      {previewPackage.prepared.interview_plan.questions.map((q: any) => (
                        <div
                          key={q.id}
                          className="p-3 rounded-lg bg-app-bg border border-border-subtle space-y-1"
                        >
                          <div className="flex justify-between text-[10px] uppercase font-semibold text-accent-secondary">
                            <span>{q.category}</span>
                            <span>{q.recommended_framing}</span>
                          </div>
                          <p className="text-content-primary">{q.question}</p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-content-muted">
                      Open the Interview Prep tab in the main navigation or run &ldquo;Prepare Package (LangGraph)&rdquo; to view questions.
                    </p>
                  )}
                </div>
              )}
            </div>

            {/* Modal Footer */}
            <div className="flex justify-between items-center border-t border-border-subtle px-6 py-4 bg-app-cardSecondary/30">
              <span className="text-[11px] text-content-muted">
                Safety Assurance: AgentFlow never submits automatically or solves CAPTCHAs.
              </span>
              <button
                onClick={() => setPreviewPackage(null)}
                className="px-4 py-2 bg-app-cardSecondary hover:bg-app-panel text-content-primary rounded-lg font-medium border border-border-subtle"
              >
                Close Workspace
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Week 4 Phase 5: Per-Job Application Preview & Explicit Confirmation Modal */}
      {activeWorkflowModal && (
        <ApplicationPreviewModal
          workflowState={activeWorkflowModal}
          onClose={() => setActiveWorkflowModal(null)}
          onStateUpdated={handleWorkflowModalStateUpdated}
          onOpenStatusBoard={() => setViewMode("status_board")}
        />
      )}
    </div>
  );
};
