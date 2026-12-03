"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  ExternalLink,
  Info,
  RefreshCw,
  ShieldAlert,
  X,
} from "lucide-react";
import { NotificationItem, auditApi } from "@/lib/api";
import { TabKey } from "@/components/Navbar";

interface NotificationCenterProps {
  userId?: string;
  refreshSignal?: number;
  onNavigateTab: (tab: TabKey) => void;
}

const SEVERITY_STYLES: Record<
  NotificationItem["severity"],
  { container: string; title: string; icon: React.ReactNode }
> = {
  success: {
    container: "bg-accent-emerald/10 border-accent-emerald/30",
    title: "text-accent-emerald",
    icon: <CheckCircle2 className="w-4 h-4 text-accent-emerald flex-shrink-0" />,
  },
  warning: {
    container: "bg-accent-amber/10 border-accent-amber/30",
    title: "text-accent-amber",
    icon: <ShieldAlert className="w-4 h-4 text-accent-amber flex-shrink-0" />,
  },
  error: {
    container: "bg-accent-rose/10 border-accent-rose/30",
    title: "text-accent-rose",
    icon: <AlertTriangle className="w-4 h-4 text-accent-rose flex-shrink-0" />,
  },
  info: {
    container: "bg-accent-primary/10 border-accent-primary/30",
    title: "text-accent-secondary",
    icon: <Info className="w-4 h-4 text-accent-secondary flex-shrink-0" />,
  },
};

export const NotificationCenter: React.FC<NotificationCenterProps> = ({
  userId = "usr_demo_01",
  refreshSignal = 0,
  onNavigateTab,
}) => {
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [dismissedIds, setDismissedIds] = useState<Record<string, boolean>>({});
  const [isLoading, setIsLoading] = useState(false);

  const loadNotifications = useCallback(async () => {
    setIsLoading(true);
    try {
      const items = await auditApi.listNotifications(userId);
      setNotifications(items);
    } catch {
      // Quietly degrade when backend API is offline during static preview
    } finally {
      setIsLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    loadNotifications();
  }, [loadNotifications, refreshSignal]);

  const visible = notifications.filter((n) => !dismissedIds[n.id]);
  if (visible.length === 0) {
    return null;
  }

  return (
    <div className="bg-app-card rounded-xl border border-border-default p-4 shadow-dark-sm space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center space-x-2 text-xs font-bold text-content-primary">
          <Bell className="w-4 h-4 text-accent-secondary" />
          <span>Workflow Notifications ({visible.length})</span>
        </div>
        <button
          onClick={loadNotifications}
          disabled={isLoading}
          className="inline-flex items-center space-x-1 text-[11px] text-content-secondary hover:text-content-primary disabled:opacity-50"
        >
          <RefreshCw className={`w-3 h-3 ${isLoading ? "animate-spin" : ""}`} />
          <span>Refresh</span>
        </button>
      </div>

      <div className="space-y-2">
        {visible.slice(0, 4).map((item) => {
          const style = SEVERITY_STYLES[item.severity] || SEVERITY_STYLES.info;
          return (
            <div
              key={item.id}
              className={`p-3 rounded-lg border flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs ${style.container}`}
            >
              <div className="flex items-start space-x-2.5">
                <div className="mt-0.5">{style.icon}</div>
                <div className="space-y-0.5">
                  <p className={`font-bold ${style.title}`}>{item.title}</p>
                  <p className="text-content-secondary">{item.message}</p>
                </div>
              </div>

              <div className="flex items-center space-x-2 flex-shrink-0">
                {item.action_url && (
                  <a
                    href={item.action_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center space-x-1 px-2.5 py-1 rounded bg-app-card border border-border-subtle text-[11px] font-semibold text-content-primary hover:bg-app-panel"
                  >
                    <span>Open Portal</span>
                    <ExternalLink className="w-3 h-3" />
                  </a>
                )}
                <button
                  onClick={() => onNavigateTab(item.action_tab)}
                  className="px-2.5 py-1 rounded bg-app-card border border-border-subtle text-[11px] font-semibold text-content-primary hover:bg-app-panel"
                >
                  {item.action_tab === "audit" ? "View Audit" : "Inspect"}
                </button>
                <button
                  onClick={() =>
                    setDismissedIds((prev) => ({ ...prev, [item.id]: true }))
                  }
                  aria-label="Dismiss notification"
                  className="p-1 rounded text-content-muted hover:text-content-primary"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
