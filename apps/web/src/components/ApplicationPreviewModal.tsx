"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  FileCheck2,
  Globe,
  KeyRound,
  Lock,
  Paperclip,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  ApplicationPreview,
  ApplicationRecord,
  AssistedWorkflowStateResponse,
  applicationsApi,
} from "@/lib/api";

interface ApplicationPreviewModalProps {
  workflowState: AssistedWorkflowStateResponse;
  onClose: () => void;
  onStateUpdated: (updated: AssistedWorkflowStateResponse) => void;
  onOpenStatusBoard?: () => void;
}

export const ApplicationPreviewModal: React.FC<ApplicationPreviewModalProps> = ({
  workflowState,
  onClose,
  onStateUpdated,
  onOpenStatusBoard,
}) => {
  const [explicitConfirmed, setExplicitConfirmed] = useState(false);
  const [confirmationNote, setConfirmationNote] = useState("");
  const [simulateCaptchaHandoff, setSimulateCaptchaHandoff] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const preview: ApplicationPreview | null | undefined = workflowState.preview;
  const appRecord: ApplicationRecord | null | undefined = workflowState.application;
  const currentStage = appRecord?.status || workflowState.current_stage;

  const blockers = preview?.blockers ?? [];
  const warnings = preview?.warnings ?? [];
  const isReady = Boolean(preview?.readiness?.is_ready_for_submission) && blockers.length === 0;
  const isTerminal =
    currentStage === "submitted" ||
    currentStage === "handoff_required" ||
    currentStage === "withdrawn";

  const isHandoffAdapter = preview?.support_status === "handoff_required" || simulateCaptchaHandoff;

  const handleConfirmAndSubmit = async () => {
    if (!preview || !explicitConfirmed || !isReady || isTerminal) return;
    setIsSubmitting(true);
    setActionError(null);
    try {
      const updated = await applicationsApi.confirmWorkflow(workflowState.workflow_id, {
        user_id: workflowState.user_id,
        confirmed_job_id: preview.job_id,
        confirmed_destination_domain: preview.destination_domain,
        confirmed: true,
        confirmation_note: confirmationNote.trim() || undefined,
        runtime_flags: simulateCaptchaHandoff ? { captcha_detected: true } : undefined,
      });
      onStateUpdated(updated);
    } catch (err: any) {
      setActionError(err?.message || "Failed to confirm and submit application.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCancelAtGate = async () => {
    if (!preview || isTerminal) return;
    setIsSubmitting(true);
    setActionError(null);
    try {
      const updated = await applicationsApi.confirmWorkflow(workflowState.workflow_id, {
        user_id: workflowState.user_id,
        confirmed_job_id: preview.job_id,
        confirmed_destination_domain: preview.destination_domain,
        confirmed: false,
        confirmation_note: "Cancelled by user at confirmation preview",
      });
      onStateUpdated(updated);
    } catch (err: any) {
      setActionError(err?.message || "Failed to record cancellation.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSafeRetryPrep = async () => {
    setIsRetrying(true);
    setActionError(null);
    try {
      const updated = await applicationsApi.retryWorkflow(workflowState.workflow_id, {
        user_id: workflowState.user_id,
        reason: "User triggered safe preparation readiness re-check",
        is_package_approved: true,
      });
      setExplicitConfirmed(false);
      onStateUpdated(updated);
    } catch (err: any) {
      setActionError(err?.message || "Safe retry could not complete.");
    } finally {
      setIsRetrying(false);
    }
  };

  return (
    <div
      className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Application Submission Preview"
    >
      <div className="bg-app-card border border-border-default rounded-2xl max-w-4xl w-full max-h-[90vh] flex flex-col shadow-dark-lg text-xs">
        {/* Header */}
        <div className="flex justify-between items-start border-b border-border-subtle px-6 py-4 gap-4">
          <div className="space-y-1">
            <div className="flex items-center space-x-2">
              <span className="px-2 py-0.5 rounded bg-accent-primary/15 text-accent-secondary border border-accent-primary/25 text-[10px] font-bold uppercase tracking-wider">
                Single-Job Application Preview
              </span>
              <span className="text-[10px] font-mono text-content-muted">
                Workflow: {workflowState.workflow_id}
              </span>
            </div>
            <h4 className="font-bold text-base text-content-primary">
              {preview?.job_title || "Targeted Role"} — {preview?.organization || "Employer"}
            </h4>
            <p className="text-[11px] text-content-secondary flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center space-x-1">
                <Globe className="w-3.5 h-3.5 text-accent-secondary" />
                <span>Destination:</span>
                <strong className="font-mono text-accent-secondary">
                  {preview?.destination_domain || workflowState.destination_domain || "unknown"}
                </strong>
              </span>
              <span>•</span>
              <span>
                Adapter:{" "}
                <strong className="font-mono text-content-primary">
                  {preview?.adapter_name || "external_handoff_adapter"}
                </strong>
              </span>
            </p>
          </div>

          <button
            onClick={onClose}
            className="text-content-muted hover:text-content-primary p-1.5 rounded-lg hover:bg-app-panel transition"
            aria-label="Close application preview"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="p-6 overflow-y-auto space-y-5 flex-1">
          {/* Post-Submission or External Handoff Banner */}
          {currentStage === "submitted" && (
            <div className="p-4 rounded-xl bg-accent-emerald/10 border border-accent-emerald/30 space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center space-x-2 text-accent-emerald font-bold text-sm">
                  <CheckCircle2 className="w-4 h-4" />
                  <span>Application Submitted Safely</span>
                </div>
                {workflowState.duplicate_prevented && (
                  <span className="px-2 py-0.5 rounded bg-accent-emerald/20 text-accent-emerald text-[10px] font-semibold">
                    Duplicate Click Prevented (Idempotent)
                  </span>
                )}
              </div>
              <p className="text-content-secondary">
                Confirmed submission recorded for{" "}
                <span className="font-mono text-content-primary">{preview?.destination_domain}</span>.
                Idempotency key:{" "}
                <span className="font-mono text-content-primary">
                  {workflowState.idempotency_key}
                </span>
              </p>
              {onOpenStatusBoard && (
                <button
                  onClick={() => {
                    onClose();
                    onOpenStatusBoard();
                  }}
                  className="mt-1 px-3 py-1.5 rounded-lg bg-accent-emerald text-white font-semibold text-xs hover:bg-emerald-600 transition"
                >
                  View on Application Status Board
                </button>
              )}
            </div>
          )}

          {currentStage === "handoff_required" && (
            <div className="p-4 rounded-xl bg-accent-amber/10 border border-accent-amber/30 space-y-2.5">
              <div className="flex items-center space-x-2 text-accent-amber font-bold text-sm">
                <ShieldAlert className="w-4 h-4" />
                <span>Manual External Handoff Required (No CAPTCHA / Login Bypass)</span>
              </div>
              <p className="text-content-secondary leading-relaxed">
                {appRecord?.handoff_instructions ||
                  workflowState.application_result?.handoff_instructions ||
                  preview?.handoff_instructions}
              </p>
              <div className="flex flex-wrap items-center gap-2 pt-1">
                {(appRecord?.handoff_url ||
                  workflowState.application_result?.handoff_url ||
                  preview?.destination_url) && (
                  <a
                    href={
                      appRecord?.handoff_url ||
                      workflowState.application_result?.handoff_url ||
                      preview?.destination_url
                    }
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg bg-accent-amber text-black font-bold hover:opacity-90 transition"
                  >
                    <span>Open External Application Portal</span>
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
                {onOpenStatusBoard && (
                  <button
                    onClick={() => {
                      onClose();
                      onOpenStatusBoard();
                    }}
                    className="px-3 py-1.5 rounded-lg bg-app-cardSecondary text-content-primary border border-border-subtle font-medium hover:bg-app-panel transition"
                  >
                    Track on Status Board
                  </button>
                )}
              </div>
            </div>
          )}

          {actionError && (
            <div className="p-3 rounded-lg bg-accent-rose/10 border border-accent-rose/30 text-accent-rose">
              {actionError}
            </div>
          )}

          {/* Readiness Blockers (Default branch = no submission until resolved) */}
          {blockers.length > 0 && (
            <div className="p-4 rounded-xl bg-accent-rose/10 border border-accent-rose/30 space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center space-x-2 text-accent-rose font-bold">
                  <AlertTriangle className="w-4 h-4" />
                  <span>Submission Blocked ({blockers.length} Unresolved Blocker(s))</span>
                </div>
                <button
                  onClick={handleSafeRetryPrep}
                  disabled={isRetrying}
                  className="inline-flex items-center space-x-1 px-2.5 py-1 rounded bg-app-card border border-accent-rose/30 text-content-primary hover:bg-app-panel disabled:opacity-50"
                >
                  <RefreshCw className={`w-3 h-3 ${isRetrying ? "animate-spin" : ""}`} />
                  <span>{isRetrying ? "Checking..." : "Re-run Safe Prep Check"}</span>
                </button>
              </div>
              <ul className="space-y-1 text-content-secondary list-disc list-inside">
                {blockers.map((b, i) => (
                  <li key={i}>
                    <span className="font-mono text-[11px] text-accent-rose">
                      [{b.field_or_rule}]
                    </span>{" "}
                    {b.message}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Warnings */}
          {warnings.length > 0 && (
            <div className="p-3.5 rounded-xl bg-accent-amber/10 border border-accent-amber/25 space-y-1.5">
              <p className="font-bold text-accent-amber flex items-center space-x-1.5">
                <AlertTriangle className="w-3.5 h-3.5" />
                <span>Review Warnings ({warnings.length})</span>
              </p>
              <ul className="space-y-1 text-content-secondary list-disc list-inside">
                {warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Destination & Idempotency Telemetry */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="p-3.5 rounded-xl bg-app-cardSecondary border border-border-subtle space-y-1">
              <p className="text-[10px] uppercase font-bold text-content-muted">
                Destination Application URL
              </p>
              <p className="font-mono text-[11px] text-accent-secondary break-all">
                {preview?.destination_url}
              </p>
            </div>
            <div className="p-3.5 rounded-xl bg-app-cardSecondary border border-border-subtle space-y-1">
              <p className="text-[10px] uppercase font-bold text-content-muted flex items-center space-x-1">
                <KeyRound className="w-3 h-3" />
                <span>Duplicate-Prevention Idempotency Key</span>
              </p>
              <p className="font-mono text-[11px] text-content-primary break-all">
                {preview?.idempotency_key || workflowState.idempotency_key}
              </p>
            </div>
          </div>

          {/* Mapped Form Fields */}
          <div className="space-y-2">
            <p className="font-bold text-content-primary flex items-center space-x-1.5">
              <FileCheck2 className="w-4 h-4 text-accent-primary" />
              <span>Final Submission Fields ({preview?.fields?.length || 0})</span>
            </p>
            <div className="border border-border-subtle rounded-xl overflow-hidden divide-y divide-border-subtle">
              {(preview?.fields ?? []).map((f) => (
                <div
                  key={f.field_name}
                  className="px-4 py-2.5 bg-app-bg/60 flex flex-col sm:flex-row sm:items-center justify-between gap-1"
                >
                  <div>
                    <span className="font-medium text-content-primary">{f.label}</span>
                    <span className="ml-2 text-[10px] uppercase px-1.5 py-0.5 rounded bg-app-cardSecondary text-content-muted">
                      {f.source}
                    </span>
                  </div>
                  <div className="font-mono text-[11px] text-content-secondary max-w-md truncate">
                    {f.is_missing ? (
                      <span className="text-accent-rose font-semibold">Missing Required Value</span>
                    ) : (
                      f.value || "—"
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Prepared Answers & Attachments */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-2">
              <p className="font-bold text-content-primary">
                Application Answers ({Object.keys(preview?.answers || {}).length})
              </p>
              <div className="p-3 rounded-xl bg-app-cardSecondary border border-border-subtle space-y-2">
                {Object.keys(preview?.answers || {}).length === 0 ? (
                  <p className="text-content-muted">No custom form questions for this role.</p>
                ) : (
                  Object.entries(preview?.answers || {}).map(([q, a]) => (
                    <div key={q} className="space-y-0.5">
                      <p className="font-medium text-content-primary">{q}</p>
                      <p className="text-content-secondary">{a}</p>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="space-y-2">
              <p className="font-bold text-content-primary flex items-center space-x-1.5">
                <Paperclip className="w-3.5 h-3.5 text-accent-purple" />
                <span>Verified Attachments ({preview?.attachments?.length || 0})</span>
              </p>
              <div className="p-3 rounded-xl bg-app-cardSecondary border border-border-subtle space-y-2">
                {(preview?.attachments ?? []).map((att) => (
                  <div
                    key={att.filename}
                    className="flex items-center justify-between text-[11px]"
                  >
                    <span className="font-mono text-content-primary">{att.filename}</span>
                    <span className="text-content-muted">
                      {att.content_format} • {att.size_bytes} B{" "}
                      {att.is_verified ? "✓" : "⚠"}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* Explicit Per-Job Confirmation Control */}
          {!isTerminal && (
            <div className="p-4 rounded-xl bg-app-cardSecondary border border-accent-primary/30 space-y-3">
              <div className="flex items-start space-x-2.5">
                <input
                  id="confirm-single-job-checkbox"
                  type="checkbox"
                  checked={explicitConfirmed}
                  disabled={!isReady}
                  onChange={(e) => setExplicitConfirmed(e.target.checked)}
                  className="mt-0.5 rounded border-border-default bg-app-bg text-accent-emerald focus:ring-accent-emerald"
                />
                <label
                  htmlFor="confirm-single-job-checkbox"
                  className="text-content-primary leading-relaxed cursor-pointer"
                >
                  <strong>Explicit Per-Job Confirmation:</strong> I have reviewed the final
                  payload, answers, and attachments, and authorize submitting strictly this one
                  application for <strong>{preview?.job_title}</strong> at{" "}
                  <strong>{preview?.organization}</strong> to destination{" "}
                  <span className="font-mono text-accent-secondary">
                    {preview?.destination_domain}
                  </span>
                  .
                </label>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <input
                  type="text"
                  value={confirmationNote}
                  onChange={(e) => setConfirmationNote(e.target.value)}
                  placeholder="Optional audit note (e.g. Verified salary & notice period)"
                  className="w-full px-3 py-2 rounded-lg bg-app-bg border border-border-subtle text-content-primary placeholder:text-content-muted focus:outline-none focus:border-accent-primary"
                />
                <label className="flex items-center space-x-2 text-[11px] text-content-secondary px-3 py-2 rounded-lg bg-app-bg border border-border-subtle cursor-pointer">
                  <input
                    type="checkbox"
                    checked={simulateCaptchaHandoff}
                    onChange={(e) => setSimulateCaptchaHandoff(e.target.checked)}
                    className="rounded border-border-default"
                  />
                  <span>Simulate portal CAPTCHA gate (tests safe manual handoff)</span>
                </label>
              </div>
            </div>
          )}
        </div>

        {/* Footer Controls */}
        <div className="flex flex-wrap justify-between items-center gap-3 border-t border-border-subtle px-6 py-4 bg-app-cardSecondary/40">
          <div className="flex items-center space-x-1.5 text-[11px] text-content-muted">
            <ShieldCheck className="w-4 h-4 text-accent-emerald" />
            <span>AgentFlow never submits automatically or bypasses CAPTCHAs.</span>
          </div>

          <div className="flex items-center space-x-2">
            {!isTerminal && (
              <>
                <button
                  onClick={handleCancelAtGate}
                  disabled={isSubmitting}
                  className="px-3 py-2 rounded-lg bg-app-card hover:bg-app-panel text-content-secondary border border-border-subtle font-medium transition disabled:opacity-50"
                >
                  Cancel Gate
                </button>
                <button
                  onClick={handleConfirmAndSubmit}
                  disabled={!explicitConfirmed || !isReady || isSubmitting}
                  className="px-4 py-2 rounded-lg bg-accent-emerald hover:bg-emerald-600 disabled:opacity-40 disabled:cursor-not-allowed text-white font-bold flex items-center space-x-1.5 shadow-dark-sm transition"
                >
                  <Lock className="w-3.5 h-3.5" />
                  <span>
                    {isSubmitting
                      ? "Processing..."
                      : isHandoffAdapter
                        ? "Review and prepare external handoff"
                        : "Review and submit application"}
                  </span>
                </button>
              </>
            )}
            <button
              onClick={onClose}
              className="px-4 py-2 rounded-lg bg-app-cardSecondary hover:bg-app-panel text-content-primary border border-border-subtle font-medium"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
