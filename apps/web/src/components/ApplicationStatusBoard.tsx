"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  ExternalLink,
  FileCheck,
  History,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldAlert,
} from "lucide-react";
import {
  ApplicationEventRecord,
  ApplicationLifecycleStatus,
  ApplicationRecord,
  applicationsApi,
} from "@/lib/api";

interface ApplicationStatusBoardProps {
  userId?: string;
  refreshTrigger?: number;
}

const STATUS_META: Record<
  ApplicationLifecycleStatus,
  { label: string; badgeClass: string; icon: React.ReactNode }
> = {
  draft: {
    label: "Draft (Blocked)",
    badgeClass: "bg-slate-500/10 text-slate-300 border-slate-500/25",
    icon: <Clock className="w-3 h-3" />,
  },
  ready_for_review: {
    label: "Ready for Review",
    badgeClass: "bg-accent-primary/15 text-accent-secondary border-accent-primary/30",
    icon: <FileCheck className="w-3 h-3" />,
  },
  user_confirmed: {
    label: "User Confirmed",
    badgeClass: "bg-accent-purple/15 text-accent-purple border-accent-purple/30",
    icon: <CheckCircle2 className="w-3 h-3" />,
  },
  submitted: {
    label: "Submitted",
    badgeClass: "bg-accent-emerald/15 text-accent-emerald border-accent-emerald/30",
    icon: <Send className="w-3 h-3" />,
  },
  handoff_required: {
    label: "Handoff Required",
    badgeClass: "bg-accent-amber/15 text-accent-amber border-accent-amber/30",
    icon: <ShieldAlert className="w-3 h-3" />,
  },
  failed: {
    label: "Failed",
    badgeClass: "bg-accent-rose/15 text-accent-rose border-accent-rose/30",
    icon: <AlertCircle className="w-3 h-3" />,
  },
  withdrawn: {
    label: "Withdrawn",
    badgeClass: "bg-zinc-500/10 text-zinc-400 border-zinc-500/25 line-through",
    icon: <Ban className="w-3 h-3" />,
  },
};

const ALL_STATUSES: ApplicationLifecycleStatus[] = [
  "draft",
  "ready_for_review",
  "user_confirmed",
  "submitted",
  "handoff_required",
  "failed",
  "withdrawn",
];

export const ApplicationStatusBoard: React.FC<ApplicationStatusBoardProps> = ({
  userId = "usr_demo_01",
  refreshTrigger = 0,
}) => {
  const [applications, setApplications] = useState<ApplicationRecord[]>([]);
  const [statusFilter, setStatusFilter] = useState<ApplicationLifecycleStatus | "all">("all");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedAppId, setExpandedAppId] = useState<string | null>(null);
  const [eventsByApp, setEventsByApp] = useState<Record<string, ApplicationEventRecord[]>>({});
  const [loadingEventsId, setLoadingEventsId] = useState<string | null>(null);
  const [mutatingId, setMutatingId] = useState<string | null>(null);

  const fetchApplications = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const list = await applicationsApi.list(userId);
      setApplications(list);
    } catch (err: any) {
      setError(err?.message || "Could not load application records from API.");
    } finally {
      setIsLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    fetchApplications();
  }, [fetchApplications, refreshTrigger]);

  const toggleTimeline = async (appId: string) => {
    if (expandedAppId === appId) {
      setExpandedAppId(null);
      return;
    }
    setExpandedAppId(appId);
    setLoadingEventsId(appId);
    try {
      const evs = await applicationsApi.getEvents(appId, userId);
      setEventsByApp((prev) => ({ ...prev, [appId]: evs }));
    } catch (err: any) {
      setError(err?.message || "Failed to load application timeline.");
    } finally {
      setLoadingEventsId(null);
    }
  };

  const handleSafeRetry = async (appId: string) => {
    setMutatingId(appId);
    setError(null);
    try {
      await applicationsApi.retry(appId, {
        user_id: userId,
        reason: "Safe preparation retry from status board",
      });
      await fetchApplications();
      if (expandedAppId === appId) {
        const evs = await applicationsApi.getEvents(appId, userId);
        setEventsByApp((prev) => ({ ...prev, [appId]: evs }));
      }
    } catch (err: any) {
      setError(err?.message || "Safe retry failed.");
    } finally {
      setMutatingId(null);
    }
  };

  const handleWithdraw = async (appId: string) => {
    setMutatingId(appId);
    setError(null);
    try {
      await applicationsApi.withdraw(appId, {
        user_id: userId,
        reason: "Withdrawn from Application Status Board",
      });
      await fetchApplications();
      if (expandedAppId === appId) {
        const evs = await applicationsApi.getEvents(appId, userId);
        setEventsByApp((prev) => ({ ...prev, [appId]: evs }));
      }
    } catch (err: any) {
      setError(err?.message || "Could not withdraw application.");
    } finally {
      setMutatingId(null);
    }
  };

  const filtered =
    statusFilter === "all"
      ? applications
      : applications.filter((a) => a.status === statusFilter);

  const counts = ALL_STATUSES.reduce<Record<ApplicationLifecycleStatus, number>>(
    (acc, s) => {
      acc[s] = applications.filter((a) => a.status === s).length;
      return acc;
    },
    {
      draft: 0,
      ready_for_review: 0,
      user_confirmed: 0,
      submitted: 0,
      handoff_required: 0,
      failed: 0,
      withdrawn: 0,
    }
  );

  return (
    <div className="space-y-5">
      {/* Header + Refresh */}
      <div className="p-4 bg-app-card rounded-xl border border-border-default shadow-dark-sm flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-content-primary">
            Assisted Application Status Board & Lifecycle History
          </h3>
          <p className="text-xs text-content-secondary">
            Track every application across its lifecycle (`draft` → `ready_for_review` →{" "}
            `user_confirmed` → `submitted` / `handoff_required` / `failed` / `withdrawn`).
          </p>
        </div>

        <button
          onClick={fetchApplications}
          disabled={isLoading}
          className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel border border-border-subtle text-xs font-medium text-content-primary transition disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
          <span>{isLoading ? "Refreshing..." : "Refresh Board"}</span>
        </button>
      </div>

      {/* Lifecycle Summary Filter Strip */}
      <div className="flex flex-wrap gap-2">
        <button
          onClick={() => setStatusFilter("all")}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
            statusFilter === "all"
              ? "bg-accent-primary text-white border-accent-primary"
              : "bg-app-card text-content-secondary border-border-default hover:text-content-primary"
          }`}
        >
          All ({applications.length})
        </button>
        {ALL_STATUSES.map((st) => {
          const meta = STATUS_META[st];
          const active = statusFilter === st;
          return (
            <button
              key={st}
              onClick={() => setStatusFilter(st)}
              className={`inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                active
                  ? "bg-accent-primary text-white border-accent-primary"
                  : "bg-app-card text-content-secondary border-border-default hover:text-content-primary"
              }`}
            >
              {meta.icon}
              <span>
                {meta.label} ({counts[st]})
              </span>
            </button>
          );
        })}
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-accent-rose/10 border border-accent-rose/25 text-xs text-accent-rose">
          {error}
        </div>
      )}

      {/* Application Rows */}
      {filtered.length === 0 ? (
        <div className="p-10 bg-app-card rounded-xl border border-dashed border-border-default text-center text-xs text-content-muted space-y-2">
          <p className="font-semibold text-content-primary text-sm">
            No applications match the current filter
          </p>
          <p>
            Prepare an application package and open the Application Preview to review and confirm
            one role at a time.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((app) => {
            const meta = STATUS_META[app.status] || STATUS_META.draft;
            const isExpanded = expandedAppId === app.id;
            const events = eventsByApp[app.id] || [];
            const canRetry = app.status === "failed" || app.status === "handoff_required";
            const canWithdraw = app.status !== "withdrawn";

            return (
              <div
                key={app.id}
                className="bg-app-card rounded-xl border border-border-default p-4 shadow-dark-sm space-y-3"
              >
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${meta.badgeClass}`}
                      >
                        {meta.icon}
                        <span>{meta.label}</span>
                      </span>
                      <span className="font-mono text-[11px] text-accent-secondary">
                        {app.destination_domain}
                      </span>
                      <span className="text-[10px] font-mono text-content-muted">
                        Job: {app.job_id}
                      </span>
                    </div>

                    <p className="text-[11px] text-content-muted font-mono break-all">
                      ID: {app.id} • Key: {app.idempotency_key}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {app.status === "handoff_required" && app.handoff_url && (
                      <a
                        href={app.handoff_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center space-x-1 px-2.5 py-1.5 rounded-lg bg-accent-amber text-black text-xs font-bold hover:opacity-90 transition"
                      >
                        <span>Open Handoff Link</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    )}

                    {canRetry && (
                      <button
                        onClick={() => handleSafeRetry(app.id)}
                        disabled={mutatingId === app.id}
                        className="inline-flex items-center space-x-1 px-2.5 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel border border-border-subtle text-xs font-medium text-content-primary disabled:opacity-50"
                      >
                        <RotateCcw className="w-3 h-3" />
                        <span>Safe Prep Retry</span>
                      </button>
                    )}

                    {canWithdraw && (
                      <button
                        onClick={() => handleWithdraw(app.id)}
                        disabled={mutatingId === app.id}
                        className="inline-flex items-center space-x-1 px-2.5 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-accent-rose/15 border border-border-subtle text-xs font-medium text-content-secondary hover:text-accent-rose disabled:opacity-50"
                      >
                        <Ban className="w-3 h-3" />
                        <span>Withdraw</span>
                      </button>
                    )}

                    <button
                      onClick={() => toggleTimeline(app.id)}
                      className="inline-flex items-center space-x-1 px-2.5 py-1.5 rounded-lg bg-app-cardSecondary hover:bg-app-panel border border-border-subtle text-xs font-medium text-content-primary"
                    >
                      <History className="w-3 h-3" />
                      <span>Timeline</span>
                      {isExpanded ? (
                        <ChevronDown className="w-3 h-3" />
                      ) : (
                        <ChevronRight className="w-3 h-3" />
                      )}
                    </button>
                  </div>
                </div>

                {/* Handoff or Failure details */}
                {app.handoff_instructions && app.status === "handoff_required" && (
                  <div className="p-3 rounded-lg bg-accent-amber/10 border border-accent-amber/25 text-xs text-content-secondary">
                    <strong className="text-accent-amber">Manual Handoff Steps: </strong>
                    {app.handoff_instructions}
                  </div>
                )}

                {app.failure_reason && app.status === "failed" && (
                  <div className="p-3 rounded-lg bg-accent-rose/10 border border-accent-rose/25 text-xs text-accent-rose">
                    <strong>Failure Reason: </strong>
                    {app.failure_reason}
                  </div>
                )}

                {/* Chronological Event Timeline */}
                {isExpanded && (
                  <div className="pt-2 border-t border-border-subtle space-y-2 text-xs">
                    <p className="font-semibold text-content-primary">
                      Audit Event Timeline
                    </p>
                    {loadingEventsId === app.id ? (
                      <p className="text-content-muted">Loading events...</p>
                    ) : events.length === 0 ? (
                      <p className="text-content-muted">No recorded lifecycle events yet.</p>
                    ) : (
                      <div className="space-y-1.5">
                        {events.map((ev) => (
                          <div
                            key={ev.id}
                            className="p-2.5 rounded-lg bg-app-bg border border-border-subtle flex flex-col sm:flex-row sm:items-center justify-between gap-1"
                          >
                            <div className="flex items-center space-x-2">
                              <span className="font-mono text-accent-secondary font-semibold">
                                {ev.event_type}
                              </span>
                              <span className="text-content-muted">
                                ({ev.from_status || "init"} → {ev.to_status || "—"})
                              </span>
                            </div>
                            <span className="text-[11px] font-mono text-content-muted">
                              {ev.created_at
                                ? new Date(ev.created_at).toLocaleString()
                                : ""}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
