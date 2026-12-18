"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Briefcase,
  CheckCircle,
  ChevronDown,
  ChevronRight,
  Clock,
  FileCheck2,
  RefreshCw,
  Shield,
  ShieldAlert,
  Terminal,
} from "lucide-react";
import {
  AgentRunRecord,
  ApplicationRecord,
  AuditEventRecord,
  SecuritySummaryResponse,
  applicationsApi,
  auditApi,
} from "@/lib/api";

interface DisplayRun {
  id: string;
  agentRole: string;
  stage: string;
  status: "success" | "paused" | "blocked" | "handoff_required" | "error";
  timestamp: string;
  modelVersion: string;
  toolCallsCount: number;
  auditMessage: string;
  checkpointId: string;
  details: Record<string, any>;
}

const SAMPLE_RUNS: DisplayRun[] = [
  {
    id: "run_demo_01",
    agentRole: "Profile Analyst (Sample)",
    stage: "awaiting_profile_confirmation",
    status: "paused",
    timestamp: "Sample Telemetry",
    modelVersion: "deterministic_extractor:v1",
    toolCallsCount: 2,
    auditMessage:
      "Trigger a workflow or submit an application to populate live DB agent runs & audit events.",
    checkpointId: "ckpt_sample_01",
    details: {
      note: "Live DB runs from /api/v1/audit/runs appear automatically once workflows run.",
    },
  },
];

type AuditViewTab = "runs" | "events" | "applications";

interface AuditRunsViewProps {
  userId?: string;
  onOpenApplications?: () => void;
}

export const AuditRunsView: React.FC<AuditRunsViewProps> = ({
  userId = "usr_demo_01",
  onOpenApplications,
}) => {
  const [subTab, setSubTab] = useState<AuditViewTab>("runs");
  const [liveRuns, setLiveRuns] = useState<AgentRunRecord[]>([]);
  const [liveEvents, setLiveEvents] = useState<AuditEventRecord[]>([]);
  const [applications, setApplications] = useState<ApplicationRecord[]>([]);
  const [securitySummary, setSecuritySummary] = useState<SecuritySummaryResponse | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const fetchTelemetry = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const [runsData, eventsData, appsData, secData] = await Promise.all([
        auditApi.listRuns(userId),
        auditApi.listEvents(userId),
        applicationsApi.list(userId),
        auditApi.securitySummary(userId).catch(() => null),
      ]);
      setLiveRuns(runsData);
      setLiveEvents(eventsData);
      setApplications(appsData);
      setSecuritySummary(secData);
      if (runsData.length > 0) {
        setExpandedId((prev) => prev ?? runsData[0].id);
      }
    } catch (err: any) {
      setLoadError(err?.message || "Backend audit endpoint unreachable; showing sample view.");
    } finally {
      setIsLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    fetchTelemetry();
  }, [fetchTelemetry]);

  const toggleExpand = (id: string) => {
    setExpandedId((prev) => (prev === id ? null : id));
  };

  const runsToDisplay: DisplayRun[] =
    liveRuns.length > 0
      ? liveRuns.map((r) => ({
          id: r.id,
          agentRole: r.agent_name,
          stage: r.workflow_id,
          status:
            r.status === "handoff_required"
              ? "handoff_required"
              : r.status === "blocked"
                ? "blocked"
                : r.status === "error"
                  ? "error"
                  : "success",
          timestamp: r.created_at ? new Date(r.created_at).toLocaleString() : "Recorded",
          modelVersion: `${r.model_name} (${r.model_version})`,
          toolCallsCount: r.tool_calls.length,
          auditMessage: `Prompt ${r.prompt_version} • ${r.duration_ms}ms • status=${r.status}`,
          checkpointId: r.workflow_id,
          details: {
            input_hash: r.input_hash,
            tool_calls: r.tool_calls,
            output_payload: r.output_payload,
            tokens_used: r.tokens_used,
          },
        }))
      : SAMPLE_RUNS;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="p-4 bg-app-card rounded-xl border border-border-default shadow-dark-sm flex flex-col lg:flex-row items-start lg:items-center justify-between gap-3">
        <div className="flex items-center space-x-3">
          <div className="p-2.5 rounded-lg bg-accent-primary/10 border border-accent-primary/20 text-accent-primary">
            <Activity className="w-5 h-5" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-content-primary">
              LangGraph Orchestrator Telemetry, Audit Logs & Application History
            </h3>
            <p className="text-xs text-content-secondary">
              Immutable trail of persisted `agent_runs`, user-scoped `audit_events`, and `/api/v1/applications` outcomes.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={fetchTelemetry}
            disabled={isLoading}
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel border border-border-subtle text-xs font-medium text-content-primary disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
            <span>{isLoading ? "Syncing..." : "Refresh Telemetry"}</span>
          </button>

          <span className="text-xs font-mono px-2.5 py-1.5 rounded-lg bg-app-cardSecondary border border-border-subtle text-accent-secondary">
            Live DB: {liveRuns.length} runs • {liveEvents.length} events • {applications.length} apps
          </span>
        </div>
      </div>

      {/* Security, Redaction & Groq Budget Guardrails Card */}
      {securitySummary && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="p-3.5 rounded-xl bg-app-card border border-border-default space-y-1">
            <div className="flex items-center space-x-1.5 text-[11px] font-semibold text-accent-emerald">
              <Shield className="w-3.5 h-3.5" />
              <span>Log & Audit Redaction</span>
            </div>
            <p className="text-xs text-content-primary font-semibold">
              {securitySummary.log_redaction_active ? "Active (PII / Tokens / Resumes)" : "Disabled"}
            </p>
          </div>
          <div className="p-3.5 rounded-xl bg-app-card border border-border-default space-y-1">
            <div className="flex items-center space-x-1.5 text-[11px] font-semibold text-accent-primary">
              <ShieldAlert className="w-3.5 h-3.5" />
              <span>Cross-User Header Guard</span>
            </div>
            <p className="text-xs text-content-primary font-semibold">
              {securitySummary.cross_user_header_guard_active ? "Enforced (403 Isolation)" : "Inactive"}
            </p>
          </div>
          <div className="p-3.5 rounded-xl bg-app-card border border-border-default space-y-1">
            <div className="flex items-center space-x-1.5 text-[11px] font-semibold text-accent-secondary">
              <Clock className="w-3.5 h-3.5" />
              <span>API & LLM Rate Limits</span>
            </div>
            <p className="text-xs text-content-primary font-semibold">
              {securitySummary.general_rpm_limit} RPM • {securitySummary.llm_rpm_limit} LLM RPM
            </p>
          </div>
          <div className="p-3.5 rounded-xl bg-app-card border border-border-default space-y-1">
            <div className="flex items-center space-x-1.5 text-[11px] font-semibold text-accent-purple">
              <Activity className="w-3.5 h-3.5" />
              <span>Daily Model Budget</span>
            </div>
            <p className="text-xs text-content-primary font-semibold">
              {securitySummary.budget.total_tokens_used.toLocaleString()} / {securitySummary.budget.daily_token_limit.toLocaleString()} tokens
            </p>
          </div>
        </div>
      )}

      {/* Sub-navigation */}
      <div className="flex flex-wrap gap-2">
        <button
          onClick={() => setSubTab("runs")}
          className={`inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold border transition ${
            subTab === "runs"
              ? "bg-accent-primary text-white border-accent-primary"
              : "bg-app-card text-content-secondary border-border-default hover:text-content-primary"
          }`}
        >
          <Terminal className="w-3.5 h-3.5" />
          <span>Agent Runs ({liveRuns.length})</span>
        </button>
        <button
          onClick={() => setSubTab("events")}
          className={`inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold border transition ${
            subTab === "events"
              ? "bg-accent-primary text-white border-accent-primary"
              : "bg-app-card text-content-secondary border-border-default hover:text-content-primary"
          }`}
        >
          <FileCheck2 className="w-3.5 h-3.5" />
          <span>Audit Events ({liveEvents.length})</span>
        </button>
        <button
          onClick={() => setSubTab("applications")}
          className={`inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold border transition ${
            subTab === "applications"
              ? "bg-accent-primary text-white border-accent-primary"
              : "bg-app-card text-content-secondary border-border-default hover:text-content-primary"
          }`}
        >
          <Briefcase className="w-3.5 h-3.5" />
          <span>Submitted & Handoff Applications ({applications.length})</span>
        </button>
      </div>

      {loadError && (
        <div className="p-3 rounded-lg bg-accent-amber/10 border border-accent-amber/25 text-xs text-accent-amber">
          {loadError}
        </div>
      )}

      {/* Tab 1: Agent Runs */}
      {subTab === "runs" && (
        <div className="space-y-3">
          {runsToDisplay.map((run) => {
            const isExpanded = expandedId === run.id;
            return (
              <div
                key={run.id}
                className="bg-app-card rounded-xl border border-border-default overflow-hidden shadow-dark-sm transition"
              >
                <div
                  onClick={() => toggleExpand(run.id)}
                  className="p-4 flex items-center justify-between cursor-pointer hover:bg-app-cardSecondary/60 transition"
                >
                  <div className="flex items-center space-x-3">
                    <div className="p-1.5 rounded-lg bg-app-cardSecondary border border-border-subtle text-content-muted">
                      {isExpanded ? (
                        <ChevronDown className="w-4 h-4" />
                      ) : (
                        <ChevronRight className="w-4 h-4" />
                      )}
                    </div>
                    <div>
                      <div className="flex items-center space-x-2">
                        <span className="text-xs font-bold text-content-primary">
                          {run.agentRole}
                        </span>
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-app-cardSecondary border border-border-subtle text-content-muted">
                          {run.stage}
                        </span>
                      </div>
                      <p className="text-xs text-content-secondary mt-0.5">{run.auditMessage}</p>
                    </div>
                  </div>

                  <div className="flex items-center space-x-3">
                    <span className="text-[11px] text-content-muted hidden sm:inline-flex items-center space-x-1">
                      <Clock className="w-3 h-3" />
                      <span>{run.timestamp}</span>
                    </span>

                    {run.status === "paused" || run.status === "handoff_required" ? (
                      <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-accent-amber/10 text-accent-amber border border-accent-amber/20 flex items-center space-x-1">
                        <ShieldAlert className="w-3 h-3" />
                        <span>{run.status === "handoff_required" ? "Handoff" : "Paused Gate"}</span>
                      </span>
                    ) : run.status === "blocked" || run.status === "error" ? (
                      <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-accent-rose/10 text-accent-rose border border-accent-rose/20 flex items-center space-x-1">
                        <Shield className="w-3 h-3" />
                        <span>{run.status}</span>
                      </span>
                    ) : (
                      <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-accent-emerald/10 text-accent-emerald border border-accent-emerald/20 flex items-center space-x-1">
                        <CheckCircle className="w-3 h-3" />
                        <span>Executed</span>
                      </span>
                    )}
                  </div>
                </div>

                {isExpanded && (
                  <div className="border-t border-border-subtle bg-app-cardSecondary/70 p-4 space-y-3 text-xs">
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
                      <div className="p-2 rounded bg-app-card border border-border-subtle">
                        <span className="text-content-muted">Model / Engine</span>
                        <p className="font-mono font-semibold text-content-primary truncate">
                          {run.modelVersion}
                        </p>
                      </div>
                      <div className="p-2 rounded bg-app-card border border-border-subtle">
                        <span className="text-content-muted">Workflow Thread</span>
                        <p className="font-mono font-semibold text-accent-secondary truncate">
                          {run.checkpointId}
                        </p>
                      </div>
                      <div className="p-2 rounded bg-app-card border border-border-subtle">
                        <span className="text-content-muted">Tool Invocations</span>
                        <p className="font-mono font-semibold text-content-primary">
                          {run.toolCallsCount}
                        </p>
                      </div>
                      <div className="p-2 rounded bg-app-card border border-border-subtle">
                        <span className="text-content-muted">Telemetry Run ID</span>
                        <p className="font-mono font-semibold text-content-primary truncate">
                          {run.id}
                        </p>
                      </div>
                    </div>

                    <div>
                      <span className="text-[10px] uppercase font-bold text-content-muted flex items-center space-x-1 mb-1">
                        <Terminal className="w-3 h-3" />
                        <span>Execution Metadata Payload</span>
                      </span>
                      <pre className="p-3 bg-app-bg text-content-secondary rounded-lg font-mono text-[11px] overflow-x-auto border border-border-subtle">
                        {JSON.stringify(run.details, null, 2)}
                      </pre>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Tab 2: Immutable Audit Events */}
      {subTab === "events" && (
        <div className="space-y-2.5 text-xs">
          {liveEvents.length === 0 ? (
            <div className="p-8 bg-app-card rounded-xl border border-dashed border-border-default text-center text-content-muted">
              No database audit events recorded yet for this account.
            </div>
          ) : (
            liveEvents.map((ev) => (
              <div
                key={ev.id}
                className="p-4 bg-app-card rounded-xl border border-border-default space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center space-x-2">
                    <span className="font-mono font-bold text-accent-secondary">
                      {ev.event_type}
                    </span>
                    <span className="px-2 py-0.5 rounded bg-app-cardSecondary border border-border-subtle text-[10px] uppercase text-content-muted">
                      actor: {ev.actor}
                    </span>
                    {ev.workflow_id && (
                      <span className="font-mono text-[11px] text-content-muted">
                        wf: {ev.workflow_id}
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-[11px] text-content-muted">
                    {ev.created_at ? new Date(ev.created_at).toLocaleString() : ""}
                  </span>
                </div>
                <pre className="p-2.5 bg-app-bg rounded-lg border border-border-subtle font-mono text-[11px] text-content-secondary overflow-x-auto">
                  {JSON.stringify(ev.details, null, 2)}
                </pre>
              </div>
            ))
          )}
        </div>
      )}

      {/* Tab 3: Application Outcomes Cross-Link */}
      {subTab === "applications" && (
        <div className="space-y-3 text-xs">
          {applications.length === 0 ? (
            <div className="p-8 bg-app-card rounded-xl border border-dashed border-border-default text-center text-content-muted">
              No assisted applications recorded yet. Open Application Packages to review & submit.
            </div>
          ) : (
            applications.map((app) => (
              <div
                key={app.id}
                className="p-4 bg-app-card rounded-xl border border-border-default flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="space-y-1">
                  <div className="flex items-center space-x-2">
                    <span className="font-bold text-content-primary uppercase text-[11px] px-2 py-0.5 rounded bg-app-cardSecondary border border-border-subtle">
                      {app.status}
                    </span>
                    <span className="font-mono text-accent-secondary">{app.destination_domain}</span>
                  </div>
                  <p className="font-mono text-[11px] text-content-muted">
                    Job: {app.job_id} • Key: {app.idempotency_key}
                  </p>
                </div>
                {onOpenApplications && (
                  <button
                    onClick={onOpenApplications}
                    className="px-3 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel border border-border-subtle font-medium text-content-primary"
                  >
                    Open in Status Board
                  </button>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
};
