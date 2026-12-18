"use client";

import React, { useState, useCallback, useEffect, useRef } from "react";
import {
  Filter,
  Zap,
  MapPin,
  Building,
  Clock,
  CheckCircle,
  AlertCircle,
  Sparkles,
  Bookmark,
  ThumbsDown,
  ExternalLink,
  Briefcase,
  Loader2,
  ChevronDown,
  ChevronUp,
  TrendingUp,
  Shield,
  Star,
  X,
  ListChecks,
  RefreshCw,
  SlidersHorizontal,
  Globe,
  Cpu,
} from "lucide-react";
import {
  discoveryApi,
  DiscoveryProvidersResponse,
  MatchSummaryItem,
} from "@/lib/api";

// ─── Types ────────────────────────────────────────────────────────────────────

type WorkflowPhase =
  | "idle"
  | "launching"
  | "paused_at_gate"
  | "confirming"
  | "confirmed";

const RECOMMENDATION_META: Record<
  string,
  { label: string; color: string; bg: string; border: string; icon: React.FC<{ className?: string }> }
> = {
  strong_match: {
    label: "Strong Match",
    color: "text-accent-emerald",
    bg: "bg-accent-emerald/10",
    border: "border-accent-emerald/30",
    icon: Star,
  },
  potential_match: {
    label: "Potential Match",
    color: "text-accent-primary",
    bg: "bg-accent-primary/10",
    border: "border-accent-primary/30",
    icon: TrendingUp,
  },
  gap_heavy: {
    label: "Gap Heavy",
    color: "text-accent-amber",
    bg: "bg-accent-amber/10",
    border: "border-accent-amber/30",
    icon: AlertCircle,
  },
  not_recommended: {
    label: "Not Recommended",
    color: "text-content-muted",
    bg: "bg-app-cardSecondary",
    border: "border-border-subtle",
    icon: Shield,
  },
};

// ─── Score Bar Component ──────────────────────────────────────────────────────

const ScoreBar: React.FC<{ label: string; value: number; color: string }> = ({
  label,
  value,
  color,
}) => (
  <div className="space-y-1">
    <div className="flex justify-between text-[11px]">
      <span className="text-content-muted">{label}</span>
      <span className={`font-bold font-mono ${color}`}>{Math.round(value)}%</span>
    </div>
    <div className="h-1.5 bg-app-cardSecondary rounded-full overflow-hidden">
      <div
        className={`h-full rounded-full transition-all duration-700 ${color.replace("text-", "bg-")}`}
        style={{ width: `${Math.min(100, value)}%` }}
      />
    </div>
  </div>
);

// ─── Match Card Component ─────────────────────────────────────────────────────

const MatchCard: React.FC<{
  match: MatchSummaryItem;
  isShortlisted: boolean;
  isDismissed: boolean;
  onShortlist: () => void;
  onDismiss: () => void;
}> = ({ match, isShortlisted, isDismissed, onShortlist, onDismiss }) => {
  const [expanded, setExpanded] = useState(false);
  const meta = RECOMMENDATION_META[match.recommendation] ?? RECOMMENDATION_META.gap_heavy;
  const Icon = meta.icon;

  const scoreColor =
    match.composite_score >= 80
      ? "text-accent-emerald"
      : match.composite_score >= 65
      ? "text-accent-primary"
      : match.composite_score >= 45
      ? "text-accent-amber"
      : "text-content-muted";
  const postingUrl = [match.destination_url, match.source_url].find(
    (url) => url && /^https?:\/\//i.test(url)
  );

  if (isDismissed) return null;

  return (
    <div
      className={`bg-app-card rounded-xl border p-5 shadow-dark-sm space-y-4 transition-all duration-200 ${
        isShortlisted
          ? "border-accent-emerald/40 shadow-[0_0_0_1px_rgba(16,185,129,0.15)]"
          : "border-border-default hover:border-border-active/40"
      }`}
    >
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
        <div className="flex-1 min-w-0">
          {/* Match badge + recommendation pill */}
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <span
              className={`inline-flex items-center gap-1 text-xs font-bold px-2.5 py-0.5 rounded-full border ${meta.bg} ${meta.color} ${meta.border}`}
            >
              <Icon className="w-3 h-3" />
              {meta.label}
            </span>
            <span
              className={`text-sm font-black font-mono ${scoreColor}`}
            >
              {Math.round(match.composite_score)}%
            </span>
            {isShortlisted && (
              <span className="text-[10px] font-semibold text-accent-emerald bg-accent-emerald/10 border border-accent-emerald/30 px-2 py-0.5 rounded-full flex items-center gap-1">
                <Bookmark className="w-2.5 h-2.5" />
                Shortlisted
              </span>
            )}
          </div>

          <h3 className="text-base font-bold text-content-primary leading-tight truncate">
            {match.title}
          </h3>

          <div className="flex flex-wrap items-center gap-3 text-xs text-content-secondary mt-1.5">
            <span className="flex items-center gap-1">
              <Building className="w-3.5 h-3.5 text-content-muted" />
              {match.organization}
            </span>
            <span className="flex items-center gap-1">
              <MapPin className="w-3.5 h-3.5 text-content-muted" />
              {match.location}
            </span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-app-cardSecondary border border-border-subtle text-[11px] capitalize">
              {match.work_mode}
            </span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-app-cardSecondary border border-border-subtle text-[11px] capitalize">
              {match.seniority}
            </span>
          </div>
        </div>

        {/* Composite score ring */}
        <div className="flex-shrink-0 flex flex-col items-center justify-center w-16 h-16 rounded-full border-2 border-border-subtle bg-app-cardSecondary">
          <span className={`text-lg font-black font-mono leading-none ${scoreColor}`}>
            {Math.round(match.composite_score)}
          </span>
          <span className="text-[9px] text-content-muted uppercase tracking-wide">score</span>
        </div>
      </div>
      {(match.description_text || match.source_url) && (
        <div className="space-y-2 border-t border-border-subtle pt-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-[11px] text-content-muted">
            {match.source_url && (
              <span>
                Source:{" "}
                {match.source_url.replace(/^https?:\/\/(www\.)?/i, "").split("/")[0]}
              </span>
            )}
            {(match.salary_min || match.salary_max) && (
              <span>
                Salary:{" "}
                {[match.salary_min, match.salary_max]
                  .filter((amount): amount is number => amount !== undefined)
                  .map((amount) => `$${amount.toLocaleString()}`)
                  .join(" – ")}
              </span>
            )}
            {match.posted_at && <span>Source date: {match.posted_at.slice(0, 10)}</span>}
            {postingUrl && (
              <a
                href={postingUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-accent-primary hover:underline"
              >
                View original posting
                <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
          {match.description_text && (
            <p className="text-xs leading-relaxed text-content-secondary">
              {match.description_text.length > 900
                ? `${match.description_text.slice(0, 900).trimEnd()}…`
                : match.description_text}
            </p>
          )}
        </div>
      )}

      {/* Strengths + Gaps */}
      {(match.strengths.length > 0 || match.gaps.length > 0) && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-3 border-t border-border-subtle text-xs">
          {match.strengths.length > 0 && (
            <div>
              <p className="text-[10px] font-bold uppercase text-content-muted mb-1.5 flex items-center gap-1">
                <CheckCircle className="w-3 h-3 text-accent-emerald" />
                Strengths
              </p>
              <ul className="space-y-1">
                {match.strengths.slice(0, 3).map((s, i) => (
                  <li key={i} className="text-[11px] text-content-secondary flex items-start gap-1.5">
                    <span className="text-accent-emerald mt-0.5">✓</span>
                    {s}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {match.gaps.length > 0 && (
            <div>
              <p className="text-[10px] font-bold uppercase text-content-muted mb-1.5 flex items-center gap-1">
                <AlertCircle className="w-3 h-3 text-accent-amber" />
                Gaps
              </p>
              <ul className="space-y-1">
                {match.gaps.slice(0, 3).map((g, i) => (
                  <li key={i} className="text-[11px] text-content-secondary flex items-start gap-1.5">
                    <span className="text-accent-amber mt-0.5">△</span>
                    {g}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {/* Expandable score breakdown */}
      <button
        onClick={() => setExpanded((p) => !p)}
        className="w-full flex items-center justify-between text-[11px] text-content-muted hover:text-content-primary transition pt-1 border-t border-border-subtle"
      >
        <span className="flex items-center gap-1">
          <SlidersHorizontal className="w-3 h-3" />
          Score breakdown
        </span>
        {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
      </button>

      {expanded && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-2 pt-1 pb-1">
          <ScoreBar label="Skills Match" value={match.composite_score} color={scoreColor} />
          <ScoreBar
            label="Recommendation"
            value={
              match.recommendation === "strong_match"
                ? 95
                : match.recommendation === "potential_match"
                ? 72
                : match.recommendation === "gap_heavy"
                ? 48
                : 20
            }
            color={scoreColor}
          />
        </div>
      )}

      {/* Action buttons */}
      <div className="flex items-center justify-between pt-1">
        <span className="text-[10px] text-content-muted flex items-center gap-1">
          <Sparkles className="w-3 h-3 text-accent-purple" />
          AI-grounded match evaluation
        </span>
        <div className="flex items-center gap-2">
          <button
            onClick={onDismiss}
            className="p-2 rounded-lg bg-app-cardSecondary hover:bg-app-panel text-content-muted hover:text-accent-rose border border-border-subtle transition"
            title="Dismiss"
          >
            <ThumbsDown className="w-3.5 h-3.5" />
          </button>
          <button
            onClick={onShortlist}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition border ${
              isShortlisted
                ? "bg-accent-emerald/20 text-accent-emerald border-accent-emerald/40 hover:bg-accent-emerald/30"
                : "bg-accent-primary hover:bg-blue-600 text-white border-transparent shadow-dark-sm"
            }`}
          >
            <Bookmark className="w-3.5 h-3.5" />
            {isShortlisted ? "Shortlisted ✓" : "Shortlist"}
          </button>
        </div>
      </div>
    </div>
  );
};

// ─── Automated Discovery Header ───────────────────────────────────────────────

const AutoDiscoveryHeader: React.FC<{
  candidateProfile?: Record<string, unknown>;
  providers: DiscoveryProvidersResponse | null;
  onRerun: () => void;
  isLoading: boolean;
}> = ({ candidateProfile, providers, onRerun, isLoading }) => {
  const targetTitles = Array.isArray(candidateProfile?.target_job_titles)
    ? candidateProfile.target_job_titles.filter((t): t is string => typeof t === "string")
    : [];
  const primaryLocation =
    typeof candidateProfile?.primary_location === "string"
      ? candidateProfile.primary_location
      : null;
  const skillNames = Array.isArray(candidateProfile?.skills)
    ? candidateProfile.skills
        .slice(0, 5)
        .map((s: any) => (typeof s === "string" ? s : s?.name))
        .filter(Boolean)
    : [];

  return (
    <div className="bg-app-card rounded-xl border border-border-default p-4 shadow-dark-sm space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Zap className="w-4 h-4 text-accent-primary" />
          <h3 className="text-sm font-bold text-content-primary">
            Automated Live Web Job Discovery
          </h3>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 text-[11px] font-medium px-2.5 py-1 rounded-full border ${
              providers?.groq_configured
                ? "text-accent-emerald bg-accent-emerald/10 border-accent-emerald/30"
                : "text-content-muted bg-app-cardSecondary border-border-subtle"
            }`}
          >
            <Cpu className="w-3 h-3" />
            Groq {providers?.llm_model ? `(${providers.llm_model})` : "LLM"}
          </span>

          <span
            className={`inline-flex items-center gap-1.5 text-[11px] font-medium px-2.5 py-1 rounded-full border ${
              providers?.tavily_configured
                ? "text-accent-primary bg-accent-primary/10 border-accent-primary/30"
                : "text-content-muted bg-app-cardSecondary border-border-subtle"
            }`}
          >
            <Globe className="w-3 h-3" />
            Tavily Web Search
          </span>

          <button
            onClick={onRerun}
            disabled={isLoading || !candidateProfile}
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-accent-primary hover:bg-blue-600 disabled:opacity-50 text-white text-xs font-semibold transition shadow-dark-sm"
          >
            {isLoading ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <RefreshCw className="w-3.5 h-3.5" />
            )}
            {isLoading
              ? "Searching Web…"
              : candidateProfile
              ? "Re-run Auto-Discovery"
              : "Confirm Profile First"}
          </button>
        </div>
      </div>

      {candidateProfile ? (
        <div className="flex flex-wrap items-center gap-2 text-xs text-content-secondary pt-1 border-t border-border-subtle/60">
          <span className="text-content-muted">Matching automatically from confirmed profile:</span>
          {targetTitles.length > 0 && (
            <span className="px-2 py-0.5 rounded bg-app-cardSecondary border border-border-subtle text-content-primary font-medium">
              {targetTitles.slice(0, 2).join(" / ")}
            </span>
          )}
          {primaryLocation && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-app-cardSecondary border border-border-subtle text-content-primary">
              <MapPin className="w-3 h-3 text-accent-primary" />
              {primaryLocation}
            </span>
          )}
          {skillNames.map((sk) => (
            <span
              key={sk}
              className="px-2 py-0.5 rounded bg-accent-primary/10 border border-accent-primary/20 text-accent-primary text-[11px]"
            >
              {sk}
            </span>
          ))}
        </div>
      ) : (
        <p className="text-[11px] text-content-muted">
          Upload and click <span className="text-content-primary font-semibold">Confirm Extracted Facts &amp; Proceed to Job Discovery</span> in the Resume Onboarding tab to automatically discover open roles via Groq + Tavily.
        </p>
      )}
    </div>
  );
};

// ─── Shortlist Confirm Banner ─────────────────────────────────────────────────

const ShortlistConfirmBanner: React.FC<{
  shortlistedCount: number;
  dismissedCount: number;
  onConfirm: () => void;
  onReset: () => void;
  isConfirming: boolean;
  isConfirmed: boolean;
}> = ({
  shortlistedCount,
  dismissedCount,
  onConfirm,
  onReset,
  isConfirming,
  isConfirmed,
}) => {
  if (isConfirmed) {
    return (
      <div className="bg-accent-emerald/10 border border-accent-emerald/30 rounded-xl p-4 flex items-center gap-3">
        <CheckCircle className="w-5 h-5 text-accent-emerald flex-shrink-0" />
        <div>
          <p className="text-sm font-semibold text-accent-emerald">
            Shortlist Confirmed ✓
          </p>
          <p className="text-xs text-content-secondary mt-0.5">
            {shortlistedCount} job{shortlistedCount !== 1 ? "s" : ""} shortlisted and
            saved to your profile. The workflow has been marked complete.
          </p>
        </div>
        <button
          onClick={onReset}
          className="ml-auto p-1.5 rounded-lg hover:bg-app-panel text-content-muted hover:text-content-primary transition"
          title="Start new discovery"
        >
          <RefreshCw className="w-4 h-4" />
        </button>
      </div>
    );
  }

  return (
    <div className="bg-app-card border border-accent-primary/30 rounded-xl p-4 flex flex-col sm:flex-row items-center gap-4 shadow-dark-sm">
      <div className="flex items-center gap-3 flex-1">
        <ListChecks className="w-5 h-5 text-accent-primary flex-shrink-0" />
        <div>
          <p className="text-sm font-semibold text-content-primary">
            Review Ready — Confirm Your Shortlist
          </p>
          <p className="text-xs text-content-secondary mt-0.5">
            <span className="text-accent-emerald font-semibold">{shortlistedCount}</span> shortlisted ·{" "}
            <span className="text-accent-amber font-semibold">{dismissedCount}</span> dismissed
          </p>
        </div>
      </div>
      <div className="flex items-center gap-2">
        <button
          onClick={onReset}
          className="px-3 py-1.5 rounded-lg text-xs font-medium text-content-secondary border border-border-subtle hover:border-border-active transition"
        >
          Reset
        </button>
        <button
          onClick={onConfirm}
          disabled={isConfirming || shortlistedCount === 0}
          className="flex items-center gap-2 px-4 py-1.5 rounded-lg bg-accent-emerald hover:bg-emerald-500 disabled:opacity-60 text-white text-xs font-semibold transition shadow-dark-sm"
        >
          {isConfirming ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <CheckCircle className="w-3.5 h-3.5" />
          )}
          Confirm Shortlist
        </button>
      </div>
    </div>
  );
};

// ─── Main JobMatchesView ──────────────────────────────────────────────────────

export interface PersistedDiscoveryState {
  phase: WorkflowPhase;
  workflowId: string | null;
  matches: MatchSummaryItem[];
  shortlisted: Record<string, boolean>;
  dismissed: Record<string, boolean>;
}

export const JobMatchesView: React.FC<{
  candidateProfile?: Record<string, unknown>;
  autoDiscoverTrigger?: number;
  persistedState?: PersistedDiscoveryState;
  onPersistState?: (state: PersistedDiscoveryState) => void;
  onShortlistConfirmed?: (items: MatchSummaryItem[]) => void;
}> = ({
  candidateProfile,
  autoDiscoverTrigger = 0,
  persistedState,
  onPersistState,
  onShortlistConfirmed,
}) => {
  const [phase, setPhase] = useState<WorkflowPhase>(persistedState?.phase ?? "idle");
  const [workflowId, setWorkflowId] = useState<string | null>(persistedState?.workflowId ?? null);
  const [matches, setMatches] = useState<MatchSummaryItem[]>(persistedState?.matches ?? []);
  const [shortlisted, setShortlisted] = useState<Record<string, boolean>>(
    persistedState?.shortlisted ?? {}
  );
  const [dismissed, setDismissed] = useState<Record<string, boolean>>(
    persistedState?.dismissed ?? {}
  );
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [providers, setProviders] = useState<DiscoveryProvidersResponse | null>(null);

  // Client-side filter state (applied on top of backend matches)
  const [localFilter, setLocalFilter] = useState("");
  const lastTriggerRef = useRef<number>(
    persistedState && persistedState.matches.length > 0 ? autoDiscoverTrigger : 0
  );

  useEffect(() => {
    onPersistState?.({ phase, workflowId, matches, shortlisted, dismissed });
  }, [phase, workflowId, matches, shortlisted, dismissed, onPersistState]);

  useEffect(() => {
    let active = true;
    discoveryApi
      .providers()
      .then((res) => {
        if (active) setProviders(res);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const handleAutoDiscover = useCallback(async () => {
    if (!candidateProfile) return;
    const profileTitles = candidateProfile.target_job_titles;
    const profileQuery = Array.isArray(profileTitles)
      ? profileTitles.find((title): title is string => typeof title === "string")
      : undefined;
    const profileLocation =
      typeof candidateProfile.primary_location === "string"
        ? candidateProfile.primary_location
        : undefined;
    const workModes = candidateProfile.work_modes;
    const profileWorkMode = Array.isArray(workModes)
      ? workModes.find((wm): wm is string => typeof wm === "string")
      : undefined;

    setPhase("launching");
    setError(null);
    setMatches([]);
    setShortlisted({});
    setDismissed({});
    setStatusMsg("Synthesizing Groq search queries & querying Tavily web jobs…");

    try {
      const wfId = `wf_ui_${Date.now()}`;
      setWorkflowId(wfId);

      const statusRes = await discoveryApi.start({
        workflow_id: wfId,
        user_id: "usr_demo_01",
        extracted_profile: candidateProfile,
        discovery_query: profileQuery,
        discovery_location: profileLocation,
        discovery_work_mode: profileWorkMode,
        discovery_limit: 20,
      });

      setStatusMsg(`Scoring ${statusRes.total_normalized_jobs} discovered jobs…`);

      const matchList = await discoveryApi.matches(wfId);
      setMatches(matchList);
      setError(
        statusRes.errors.length > 0
          ? `Some job sources could not be searched: ${statusRes.errors.join("; ")}`
          : null
      );
      setPhase("paused_at_gate");
      setStatusMsg(
        `${matchList.length} ranked matches ready for review — select your shortlist`
      );
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(msg);
      setPhase("idle");
      setStatusMsg("");
    }
  }, [candidateProfile]);

  useEffect(() => {
    if (!candidateProfile) return;
    if (autoDiscoverTrigger > 0 && lastTriggerRef.current !== autoDiscoverTrigger) {
      lastTriggerRef.current = autoDiscoverTrigger;
      void handleAutoDiscover();
    } else if (
      autoDiscoverTrigger === 0 &&
      lastTriggerRef.current === 0 &&
      phase === "idle" &&
      matches.length === 0
    ) {
      lastTriggerRef.current = -1;
      void handleAutoDiscover();
    }
  }, [candidateProfile, autoDiscoverTrigger, phase, matches.length, handleAutoDiscover]);

  const toggleShortlist = useCallback((jobId: string) => {
    setShortlisted((p) => ({ ...p, [jobId]: !p[jobId] }));
  }, []);

  const toggleDismiss = useCallback((jobId: string) => {
    setDismissed((p) => ({ ...p, [jobId]: !p[jobId] }));
    // Auto-unshortlist if dismissed
    setShortlisted((p) => ({ ...p, [jobId]: false }));
  }, []);

  const handleConfirmShortlist = useCallback(async () => {
    if (!workflowId) return;
    setPhase("confirming");
    setError(null);

    const shortlistedIds = Object.entries(shortlisted)
      .filter(([, v]) => v)
      .map(([k]) => k);
    const dismissedIds = Object.entries(dismissed)
      .filter(([, v]) => v)
      .map(([k]) => k);

    try {
      await discoveryApi.approveShortlist(workflowId, {
        shortlisted_job_ids: shortlistedIds,
        dismissed_job_ids: dismissedIds,
        user_feedback: "Confirmed via AgentFlow dashboard",
      });
      setPhase("confirmed");
      setStatusMsg("Shortlist confirmed and saved to your profile.");
      const confirmedItems = matches.filter((m) => {
        const key = m.job_id ?? m.title;
        return shortlistedIds.includes(key);
      });
      onShortlistConfirmed?.(confirmedItems);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(msg);
      setPhase("paused_at_gate");
    }
  }, [workflowId, shortlisted, dismissed, matches, onShortlistConfirmed]);

  const handleReset = () => {
    setPhase("idle");
    setWorkflowId(null);
    setMatches([]);
    setShortlisted({});
    setDismissed({});
    setError(null);
    setStatusMsg("");
    setLocalFilter("");
  };

  const shortlistedCount = Object.values(shortlisted).filter(Boolean).length;
  const dismissedCount = Object.values(dismissed).filter(Boolean).length;

  const displayedMatches = matches.filter((m) => {
    if (!localFilter) return true;
    const q = localFilter.toLowerCase();
    return (
      m.title.toLowerCase().includes(q) ||
      m.organization.toLowerCase().includes(q) ||
      m.location.toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-5">
      {/* Automated discovery header */}
      <AutoDiscoveryHeader
        candidateProfile={candidateProfile}
        providers={providers}
        onRerun={handleAutoDiscover}
        isLoading={phase === "launching"}
      />

      {/* Error state */}
      {error && (
        <div className="bg-accent-rose/10 border border-accent-rose/30 rounded-xl p-3 flex items-start gap-2">
          <AlertCircle className="w-4 h-4 text-accent-rose flex-shrink-0 mt-0.5" />
          <div className="flex-1 text-xs text-content-secondary">
            <span className="font-semibold text-accent-rose">Error: </span>
            {error}
            <span className="text-content-muted ml-1">
              (Check the API and configured search providers, then retry.)
            </span>
          </div>
          <button onClick={() => setError(null)}>
            <X className="w-3.5 h-3.5 text-content-muted hover:text-content-primary" />
          </button>
        </div>
      )}

      {/* Status message */}
      {statusMsg && phase === "launching" && (
        <div className="flex items-center gap-2 text-xs text-content-secondary bg-app-card border border-border-subtle rounded-lg px-4 py-3">
          <Loader2 className="w-3.5 h-3.5 text-accent-primary animate-spin" />
          {statusMsg}
        </div>
      )}

      {/* Shortlist confirm banner */}
      {(phase === "paused_at_gate" || phase === "confirming" || phase === "confirmed") && (
        <ShortlistConfirmBanner
          shortlistedCount={shortlistedCount}
          dismissedCount={dismissedCount}
          onConfirm={handleConfirmShortlist}
          onReset={handleReset}
          isConfirming={phase === "confirming"}
          isConfirmed={phase === "confirmed"}
        />
      )}

      {/* Results header + local filter */}
      {matches.length > 0 && (
        <div className="flex flex-col sm:flex-row items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm">
            <span className="font-semibold text-content-primary">
              {matches.length} Ranked Matches
            </span>
            {shortlistedCount > 0 && (
              <span className="text-xs text-accent-emerald bg-accent-emerald/10 border border-accent-emerald/20 px-2 py-0.5 rounded-full">
                {shortlistedCount} shortlisted
              </span>
            )}
          </div>
          <div className="relative w-full sm:w-72">
            <Filter className="w-3.5 h-3.5 text-content-muted absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={localFilter}
              onChange={(e) => setLocalFilter(e.target.value)}
              placeholder="Filter results…"
              className="w-full text-xs pl-9 pr-3 py-2 bg-app-card border border-border-default rounded-lg text-content-primary placeholder:text-content-muted focus:outline-none focus:border-border-active"
            />
          </div>
        </div>
      )}

      {/* Match cards */}
      <div className="space-y-4">
        {displayedMatches.map((match) => {
          const id = match.job_id ?? match.title;
          return (
            <MatchCard
              key={id}
              match={match}
              isShortlisted={!!shortlisted[id]}
              isDismissed={!!dismissed[id]}
              onShortlist={() => toggleShortlist(id)}
              onDismiss={() => toggleDismiss(id)}
            />
          );
        })}

        {/* Empty state — before launch */}
        {phase === "idle" && matches.length === 0 && !error && (
          <div className="p-12 text-center bg-app-card rounded-xl border border-dashed border-border-default text-content-muted space-y-3">
            <Briefcase className="w-10 h-10 mx-auto text-content-muted/50" />
            <p className="text-sm font-semibold text-content-primary">
              No Matches Yet
            </p>
            <p className="text-xs max-w-sm mx-auto leading-relaxed">
              {candidateProfile
                ? "Click Re-run Auto-Discovery above to fetch and rank open postings with Groq + Tavily."
                : "Confirm your extracted resume profile in the Resume Onboarding tab to trigger automatic Groq + Tavily web job discovery."}
            </p>
            <div className="pt-2 flex items-center justify-center gap-2 text-[11px] text-content-muted">
              <Sparkles className="w-3.5 h-3.5 text-accent-purple" />
              <span>AI-grounded, evidence-backed match evaluation</span>
            </div>
          </div>
        )}

        {/* Empty after filter */}
        {phase !== "idle" && matches.length > 0 && displayedMatches.length === 0 && (
          <div className="p-8 text-center bg-app-card rounded-xl border border-border-default text-content-muted space-y-2">
            <p className="text-sm font-semibold text-content-primary">No results match your filter</p>
            <p className="text-xs">Try clearing the filter or running a new discovery.</p>
            <button
              onClick={() => setLocalFilter("")}
              className="mt-2 text-xs text-accent-primary hover:underline"
            >
              Clear filter
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
