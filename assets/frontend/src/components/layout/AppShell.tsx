
import type { PropsWithChildren } from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useQuery } from "@tanstack/react-query";

import {
  Activity,
  Bot,
  Database,
  FileCode2,
  FolderKanban,
  FolderTree,
  LayoutDashboard,
  Network,
  Settings2,
  ShieldCheck,
  Trash2,
  Waypoints,
  Workflow,
  Wrench,
  KeyRound,
} from "lucide-react";
import { useLocation, useNavigate } from "react-router";

import { useAuth } from "@/lib/auth/useAuth";
import { hasCapability } from "@/lib/auth/capabilities";
import { sessionPermissions } from "@/lib/auth/permissions";
import { type CompanySection, sessionOpensSection } from "@/lib/auth/company-sections";
import { sessionProjectPermissions } from "@/lib/auth/project-permissions";
import { sessionBuildsWorkflowsInPlaces } from "@/lib/auth/workflow-authoring";
import { fetchJson } from "@/lib/http/client";
import { useI18n } from "@/lib/i18n/useI18n";
import { useEventStream } from "@/lib/realtime/useEventStream";
import {
  normalizeWorkspaceId,
  persistWorkspaceSelection,
  readStoredWorkspaceId,
  resolveWorkspaceSelection,
  WORKSPACE_SELECTED_EVENT,
  WORKSPACES_CHANGED_EVENT,
} from "@/lib/utils/workspace-selection";
import { breadcrumbsForPath } from "@/components/layout/app-shell-breadcrumbs";
import { AppShellHeader } from "@/components/layout/app-shell-header";
import { useNoticeFeeds } from "@/components/layout/use-notice-feeds";
import { usePersonalNotifications } from "@/components/layout/use-personal-notifications";
import { ShellLayout } from "@/components/layout/app-shell-layout";
import { MaintenanceBanner } from "@/components/layout/maintenance-banner";
import { CoreUpdateBanner } from "@/components/layout/core-update-banner";
import { AgentExpiryBanner } from "@/components/layout/agent-expiry-banner";
import { withoutAnyCompany } from "@/components/layout/account-access";
import { AccessRemovedBanner, NoCompanyAccess } from "@/components/layout/account-access-notices";
import {
  readSidebarRailState,
  toggleSidebarRailState,
  type SidebarRailState,
  writeSidebarRailState,
} from "@/components/layout/app-shell-rail-state";
import { AppShellSidebar } from "@/components/layout/app-shell-sidebar";
import {
  buildProjectSectionNavigation,
} from "@/components/layout/project-section-navigation";
import { fetchOperatorSections } from "@/pages/operator/api";
import { queryKeys } from "@/lib/query/keys";
import { AdvancedSearchDialog } from "@/components/search/advanced-search-dialog";
import {
  APPROVALS_REFRESH_EVENT,
  approvalJobId,
  approvalJobPath,
  dedupeEntries,
  defaultSearchRoute,
  normalizeAccountMemberships,
  normalizeNavigationEntries,
  normalizeThemeMode,
  normalizeWorkspaceOptions,
  persistThemeMode,
  readStoredThemeMode,
  requestAwaitingApprovalJobs,
  shellHumanizeLabel,
  shellNavigationLabel,
  shouldRefreshApprovalsFromEvent,
  type AwaitingApprovalJob,
  type GlobalSearchItem,
  type NavSection,
  type WorkspaceOption,
} from "@/components/layout/app-shell-helpers";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  EXTENSION_UPDATES_QUERY_KEY,
  EXTENSION_UPDATES_STALE_TIME_MS,
  fetchExtensionUpdates,
} from "@/pages/extensions/catalog-api";

export function AppShell({ children }: Readonly<PropsWithChildren>) {
  const auth = useAuth();
  // Anyone signed in may read the workspace list (/api/workspaces); the server lists
  // only the workspaces the person reaches, so the switcher always has a real name.
  const canListWorkspaces = Boolean(auth.session?.user);
  const { t } = useI18n();
  const location = useLocation();
  const navigate = useNavigate();
  const [loggingOut, setLoggingOut] = useState(false);
  const [searchPanelOpen, setSearchPanelOpen] = useState(false);
  const [approvalJobs, setApprovalJobs] = useState<AwaitingApprovalJob[]>([]);
  const [approvalLoading, setApprovalLoading] = useState(false);
  const [approvalLoaded, setApprovalLoaded] = useState(false);
  const [approvalError, setApprovalError] = useState("");
  const [approvalsOpen, setApprovalsOpen] = useState(false);
  const [changingAccount, setChangingAccount] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const closeMobileNav = useCallback(() => setMobileNavOpen(false), []);
  // Choosing a page in the mobile drawer takes you there and closes the drawer.
  const [mobileNavPath, setMobileNavPath] = useState(location.pathname);
  if (mobileNavPath !== location.pathname) {
    setMobileNavPath(location.pathname);
    setMobileNavOpen(false);
  }
  const [railState, setRailState] = useState<SidebarRailState>(() =>
    readSidebarRailState(
      globalThis.window === undefined ? null : globalThis.localStorage,
      globalThis.window === undefined ? 1024 : globalThis.innerWidth,
    ),
  );
  const [themeMode, setThemeMode] = useState<"dark" | "light">(() => {
    if (globalThis.window === undefined) {
      return "dark";
    }
    const root = document.documentElement;
    const stored = readStoredThemeMode();
    if (stored) {
      return stored;
    }
    const attr = firstStringFromUnknownValue([root.dataset.theme, ""])
      .trim()
      .toLowerCase();
    if (attr === "light" || attr === "dark") {
      return attr;
    }
    return root.classList.contains("platform-light") ? "light" : "dark";
  });
  const [workspaceOptions, setWorkspaceOptions] = useState<WorkspaceOption[]>([]);
  const [workspaceLoading, setWorkspaceLoading] = useState(false);
  const [workspaceError, setWorkspaceError] = useState("");
  // Whether the workspace list answered once (or failed): until then the stored
  // selection may be stale, and the menu waits rather than showing another workspace.
  const [workspacesSettled, setWorkspacesSettled] = useState(false);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState(() => readStoredWorkspaceId());
  const approvalsRealtimeRefreshTimer = useRef<ReturnType<typeof globalThis.setTimeout> | null>(null);
  const searchPanelOpenRef = useRef(false);
  const searchReturnFocusRef = useRef<HTMLElement | null>(null);
  const workspaceLoadSequence = useRef(0);
  const toggleRail = useCallback(() => {
    setRailState((current) => {
      const next = toggleSidebarRailState(current);
      writeSidebarRailState(globalThis.localStorage, next);
      return next;
    });
  }, []);
  const expandRail = useCallback(() => {
    writeSidebarRailState(globalThis.localStorage, "expanded");
    setRailState("expanded");
  }, []);

  const openGlobalSearchSurface = useCallback(() => {
    if (!searchPanelOpenRef.current) {
      searchReturnFocusRef.current = document.activeElement as HTMLElement | null;
    }
    searchPanelOpenRef.current = true;
    setApprovalsOpen(false);
    setSearchPanelOpen(true);
  }, []);

  const closeGlobalSearchSurface = useCallback(() => {
    searchPanelOpenRef.current = false;
    setSearchPanelOpen(false);
    // Closing restores focus to the Header trigger the dialog was opened from.
    const returnTarget = searchReturnFocusRef.current;
    searchReturnFocusRef.current = null;
    globalThis.requestAnimationFrame(() => returnTarget?.focus());
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        !(event.metaKey || event.ctrlKey) ||
        event.key.toLowerCase() !== "k"
      ) {
        return;
      }
      event.preventDefault();
      openGlobalSearchSurface();
    };
    globalThis.addEventListener("keydown", onKeyDown);
    return () => globalThis.removeEventListener("keydown", onKeyDown);
  }, [openGlobalSearchSurface]);

  const loadWorkspaces = useCallback(async () => {
    const requestSequence = workspaceLoadSequence.current + 1;
    workspaceLoadSequence.current = requestSequence;
    if (!canListWorkspaces) {
      setWorkspaceOptions([]);
      setWorkspaceError("");
      setWorkspaceLoading(false);
      setWorkspacesSettled(true);
      return;
    }
    setWorkspaceLoading(true);
    try {
      const payload = await fetchJson<unknown>("/api/workspaces");
      if (workspaceLoadSequence.current !== requestSequence) return;
      const rows = normalizeWorkspaceOptions(payload, t);
      setWorkspaceOptions(rows);
      setSelectedWorkspaceId((current) =>
        resolveWorkspaceSelection(current, rows),
      );
      setWorkspaceError("");
    } catch {
      if (workspaceLoadSequence.current !== requestSequence) return;
      setWorkspaceError(t("react.projects.unable_to_load_workspaces", "Unable to load workspaces."));
    } finally {
      if (workspaceLoadSequence.current === requestSequence) {
        setWorkspaceLoading(false);
        setWorkspacesSettled(true);
      }
    }
  }, [canListWorkspaces, t]);
  useEffect(() => {
    ignoreAsyncResult(loadWorkspaces());
  }, [loadWorkspaces]);
  useEffect(() => {
    persistWorkspaceSelection(selectedWorkspaceId);
  }, [selectedWorkspaceId]);
  useEffect(() => {
    const reloadWorkspaceOptions = () => {
      ignoreAsyncResult(loadWorkspaces());
    };
    const onWorkspaceSelected = (event: Event) => {
      const detail = (event as CustomEvent<{ workspaceId?: string }>).detail || {};
      const nextWorkspaceId = normalizeWorkspaceId(detail.workspaceId);
      setSelectedWorkspaceId((current) => (current === nextWorkspaceId ? current : nextWorkspaceId));
    };
    globalThis.addEventListener(WORKSPACES_CHANGED_EVENT, reloadWorkspaceOptions);
    globalThis.addEventListener(WORKSPACE_SELECTED_EVENT, onWorkspaceSelected as EventListener);
    return () => {
      globalThis.removeEventListener(WORKSPACES_CHANGED_EVENT, reloadWorkspaceOptions);
      globalThis.removeEventListener(WORKSPACE_SELECTED_EVENT, onWorkspaceSelected as EventListener);
    };
  }, [loadWorkspaces]);
  useEffect(() => {
    const root = document.documentElement;
    root.dataset.platformTheme = themeMode;
    root.dataset.theme = themeMode;
    root.classList.toggle("dark", themeMode === "dark");
    root.classList.toggle("platform-light", themeMode === "light");
    root.style.colorScheme = themeMode;
    persistThemeMode(themeMode);
  }, [themeMode]);
  useEffect(() => {
    const root = document.documentElement;
    const observer = new MutationObserver(() => {
      const attrTheme = normalizeThemeMode(root.dataset.theme);
      if (attrTheme && attrTheme !== themeMode) {
        setThemeMode(attrTheme);
      }
    });
    observer.observe(root, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    return () => {
      observer.disconnect();
    };
  }, [themeMode]);

  // ADR 0076: menus follow the permissions the server computed for the person.
  const permissions = useMemo(() => sessionPermissions(auth.session), [auth.session]);
  const isAdmin = hasCapability(permissions, "administer_platform");
  // WordPress's count bubble on Plugins. Only administrators see Extensions in
  // the navigation, so only they ask; a failed check simply shows no count.
  const extensionUpdatesQuery = useQuery({
    queryKey: EXTENSION_UPDATES_QUERY_KEY,
    queryFn: () => fetchExtensionUpdates(),
    enabled: isAdmin,
    retry: false,
    staleTime: EXTENSION_UPDATES_STALE_TIME_MS,
  });
  const extensionUpdateCount = extensionUpdatesQuery.data?.count ?? 0;
  // ADR 0066 amendment: the registry is configuration, the admin's. Operators and
  // viewers work in the sections of workflows the admin published (ADR 0075).
  const hasRegistryAccess = isAdmin || !auth.session?.user;
  const sectionsView = Boolean(auth.session?.user) && !isAdmin;
  const sectionNavigationQuery = useQuery({
    // The menu follows the workspace switcher: the projects of that workspace only.
    queryKey: [...queryKeys.operatorSections, selectedWorkspaceId],
    queryFn: () => fetchOperatorSections(selectedWorkspaceId),
    enabled: sectionsView && workspacesSettled,
    staleTime: 60_000,
  });
  const currentAccountId = firstStringFromUnknownValue([auth.session?.user?.account_id, auth.session?.account_memberships?.[0]?.account_id, ""]).trim();
  const notices = useNoticeFeeds(changingAccount ? null : auth.session);
  const personalNotifications = usePersonalNotifications(changingAccount ? null : auth.session);
  const accountOptions = useMemo(
    () =>
      normalizeAccountMemberships(auth.session?.user?.account_memberships)
        // ADR 0085: an account where the person has no role grants nothing, so it is
        // not offered; the current account stays listed whatever its role.
        .filter((membership) => membership.isActive && (!membership.withoutRole || membership.accountId === currentAccountId))
        .map((membership) => ({ id: membership.accountId, displayName: membership.accountName, role: membership.role || undefined, roleLabel: membership.roleLabel, isOwner: membership.isOwner })),
    [auth.session?.user?.account_memberships, currentAccountId],
  );
  const canReadApprovals = Boolean(
    auth.session?.authenticated || auth.session?.user,
  );
  const refreshAwaitingApprovals = useCallback(async () => {
    if (!canReadApprovals) {
      setApprovalJobs([]);
      setApprovalLoaded(true);
      setApprovalError("");
      return;
    }
    setApprovalLoading(true);
    setApprovalError("");
    try {
      const jobs = await requestAwaitingApprovalJobs();
      setApprovalJobs(jobs.filter((job) => job.can_decide === true));
      setApprovalLoaded(true);
    } catch (error) {
      setApprovalError(
        error instanceof Error ? error.message : "Failed to load approvals.",
      );
      setApprovalLoaded(true);
    } finally {
      setApprovalLoading(false);
    }
  }, [canReadApprovals]);

  useEffect(() => {
    if (globalThis.window === undefined) {
      return undefined;
    }
    ignoreAsyncResult(refreshAwaitingApprovals());
    const refreshOnSignal = () => {
      ignoreAsyncResult(refreshAwaitingApprovals());
    };
    const interval = globalThis.setInterval(refreshOnSignal, 30_000);
    globalThis.addEventListener("focus", refreshOnSignal);
    globalThis.addEventListener(APPROVALS_REFRESH_EVENT, refreshOnSignal);
    return () => {
      globalThis.clearInterval(interval);
      globalThis.removeEventListener("focus", refreshOnSignal);
      globalThis.removeEventListener(APPROVALS_REFRESH_EVENT, refreshOnSignal);
    };
  }, [currentAccountId, refreshAwaitingApprovals]);

  useEffect(() => {
    if (!approvalsOpen) {
      return;
    }
    ignoreAsyncResult(refreshAwaitingApprovals());
  }, [approvalsOpen, refreshAwaitingApprovals]);

  const scheduleRealtimeApprovalsRefresh = useCallback(() => {
    if (globalThis.window === undefined) {
      return;
    }
    if (approvalsRealtimeRefreshTimer.current !== null) {
      return;
    }
    approvalsRealtimeRefreshTimer.current = globalThis.setTimeout(() => {
      approvalsRealtimeRefreshTimer.current = null;
      ignoreAsyncResult(refreshAwaitingApprovals());
    }, 150);
  }, [refreshAwaitingApprovals]);

  const handleApprovalStreamMessage = useCallback(
    (event: MessageEvent<string>) => {
      try {
        const payload = JSON.parse(event.data || "{}");
        if (shouldRefreshApprovalsFromEvent(payload)) {
          scheduleRealtimeApprovalsRefresh();
        }
      } catch {
        // Ignore malformed keepalive frames; polling remains the fallback.
      }
    },
    [scheduleRealtimeApprovalsRefresh],
  );

  useEventStream("/api/events/stream", {
    enabled:
      canReadApprovals &&
      approvalsOpen &&
      globalThis.window !== undefined &&
      globalThis.EventSource !== undefined,
    onMessage: handleApprovalStreamMessage,
  });

  useEffect(() => {
    return () => {
      if (approvalsRealtimeRefreshTimer.current !== null) {
        globalThis.clearTimeout(approvalsRealtimeRefreshTimer.current);
        approvalsRealtimeRefreshTimer.current = null;
      }
    };
  }, []);

  const injectedNavigation = auth.session?.shell_navigation || {};
  const injectedSystem = normalizeNavigationEntries(
    injectedNavigation.system || [],
  );
  const injectedSections = Object.entries(injectedNavigation)
    .filter(([section]) => !["", "system"].includes(firstStringFromUnknownValue([section, ""]).trim()))
    .map(([section, items]) => {
      const key = firstStringFromUnknownValue([section, ""]).trim();
      return {
        key,
        label: shellHumanizeLabel(key),
        items: dedupeEntries(normalizeNavigationEntries(items || [])),
      } satisfies NavSection;
    })
    .filter((section) => section.items.length > 0);

  const mainSection: NavSection = {
    key: "main",
    label: t("shell.nav.main", "Main"),
    items: [
      {
        key: "dashboard",
        to: "/dashboard",
        label: t("shell.nav.dashboard", "Dashboard"),
        icon: LayoutDashboard,
      },
      {
        key: "projects",
        to: "/projects",
        label: t("shell.nav.projects", "Projects"),
        icon: FolderKanban,
      },
      {
        key: "jobs",
        to: "/jobs",
        label: t("shell.nav.jobs", "Jobs"),
        icon: Network,
      },
    ],
  };

  const registrySection: NavSection | null = hasRegistryAccess
    ? {
        key: "registry",
        label: t("shell.nav.registry", "Registry"),
        items: [
          {
            key: "registry_agents",
            to: "/registry/agents",
            label: t("shell.nav.agents", "Agents"),
            icon: Bot,
          },
          {
            key: "registry_mcp",
            to: "/registry/mcp",
            label: "MCP",
            icon: Network,
          },
          {
            key: "registry_tools",
            to: "/registry/tools",
            label: t("shell.nav.tools", "Tools"),
            icon: Wrench,
          },
          {
            key: "registry_skills",
            to: "/registry/skills",
            label: t("shell.nav.skills", "Skills"),
            icon: Waypoints,
          },
          {
            key: "registry_workflows",
            to: "/registry/workflows",
            label: t("shell.nav.workflows", "Workflows"),
            icon: Workflow,
          },
          {
            key: "registry_guardrails",
            to: "/registry/guardrails",
            label: t("shell.nav.guardrails", "Guardrails"),
            icon: ShieldCheck,
          },
          {
            key: "registry_workspaces",
            to: "/registry/workspaces",
            label: t("shell.nav.workspaces", "Workspaces"),
            icon: FolderTree,
          },
          {
            key: "registry_datasets",
            to: "/registry/datasets",
            label: t("shell.nav.datasets", "Datasets"),
            icon: Database,
          },
          {
            key: "registry_data_connections",
            to: "/registry/data-connections",
            label: t("shell.nav.data_connections", "Data Connections"),
            icon: Network,
          },
          {
            key: "registry_secrets",
            to: "/registry/secrets",
            label: t("shell.nav.secrets", "Secrets"),
            icon: KeyRound,
          },
        ],
      }
    : null;

  const systemSection: NavSection | null = isAdmin
    ? {
        key: "system",
        label: t("shell.nav.system", "System"),
        items: dedupeEntries([
          {
            key: "monitoring",
            to: "/monitoring",
            label: t("shell.nav.monitoring", "Monitoring"),
            icon: Activity,
          },
          {
            key: "settings_home",
            to: "/settings",
            label: t("shell.nav.settings", "Settings"),
            icon: Settings2,
          },
          {
            key: "extensions",
            to: "/extensions",
            label: t("shell.nav.extensions", "Extensions"),
            icon: FileCode2,
            count: extensionUpdateCount,
            countLabel: t("react.extensions.updates_available_count", "{count} updates available", { count: extensionUpdateCount }),
          },
          {
            key: "trash",
            to: "/trash",
            label: t("shell.nav.trash", "Trash"),
            icon: Trash2,
          },
          ...injectedSystem,
        ]),
      }
    : null;

  const adminSidebarSections = [mainSection, registrySection, systemSection, ...injectedSections]
    .filter((section): section is NavSection => section !== null)
    .filter((section) => section.items.length > 0);
  // ADR 0076 §8c: a person who builds the workflows of their places through a role
  // of a place gets Jobs and the Workflows page of the registry; every other registry
  // section shows when their role opens it for the company.
  const buildsWorkflows = useMemo(
    () => sessionBuildsWorkflowsInPlaces(auth.session, selectedWorkspaceId),
    [auth.session, selectedWorkspaceId],
  );
  const placeJobsSection = useMemo<NavSection | null>(
    () =>
      buildsWorkflows
        ? {
            key: "main",
            label: t("shell.nav.main", "Main"),
            items: [{ key: "jobs", to: "/jobs", label: t("shell.nav.jobs", "Jobs"), icon: Network }],
          }
        : null,
    [buildsWorkflows, t],
  );
  const placeRegistrySection = useMemo<NavSection | null>(() => {
    const opens = (section: CompanySection) => sessionOpensSection(auth.session, section);
    const items = [
      ...(opens("agents") ? [{ key: "registry_agents", to: "/registry/agents", label: t("shell.nav.agents", "Agents"), icon: Bot }] : []),
      ...(opens("tools") ? [{ key: "registry_tools", to: "/registry/tools", label: t("shell.nav.tools", "Tools"), icon: Wrench }] : []),
      ...(opens("skills") ? [{ key: "registry_skills", to: "/registry/skills", label: t("shell.nav.skills", "Skills"), icon: Waypoints }] : []),
      ...(buildsWorkflows ? [{ key: "registry_workflows", to: "/registry/workflows", label: t("shell.nav.workflows", "Workflows"), icon: Workflow }] : []),
      ...(opens("guardrails") ? [{ key: "registry_guardrails", to: "/registry/guardrails", label: t("shell.nav.guardrails", "Guardrails"), icon: ShieldCheck }] : []),
      ...(opens("datasets") ? [{ key: "registry_datasets", to: "/registry/datasets", label: t("shell.nav.datasets", "Datasets"), icon: Database }] : []),
    ];
    return items.length ? { key: "registry", label: t("shell.nav.registry", "Registry"), items } : null;
  }, [auth.session, buildsWorkflows, t]);
  const placeSystemItems = useMemo(
    () => [
      ...(sessionOpensSection(auth.session, "extensions")
        ? [{ key: "extensions", to: "/extensions", label: t("shell.nav.extensions", "Extensions"), icon: FileCode2 }]
        : []),
      ...injectedSystem,
    ],
    [auth.session, injectedSystem, t],
  );
  // An operator also replaces secret values (a changed mailbox password); a person
  // with secrets.read alone reads the names of the stored secrets.
  const operatorSettingsSection = useMemo<NavSection | null>(
    () =>
      hasCapability(permissions, "manage_secret_values") || permissions.has("secrets.read")
        ? {
            key: "operator_settings",
            label: t("shell.nav.settings", "Settings"),
            items: [{ key: "secrets", to: "/secrets", label: t("shell.nav.secrets", "Secrets"), icon: KeyRound }],
          }
        : null,
    [permissions, t],
  );
  const sidebarSections = useMemo(
    () =>
      sectionsView
        ? [
            ...buildProjectSectionNavigation(sectionNavigationQuery.data ?? [], {
              singleLabel: t("react.operator.menu", "Sections"),
              // ADR 0076 §8c: the project page (its history, notifications and
              // secrets) where the person's role there reads the project or its routes.
              projectEntry: (projectId) => {
                const held = sessionProjectPermissions(auth.session, projectId);
                if (!held.has("projects.read") && !held.has("notify.read")) return null;
                return {
                  key: `project-page:${projectId}`,
                  to: `/projects/${encodeURIComponent(projectId)}`,
                  label: t("react.operator.project_page", "Project"),
                  icon: FolderKanban,
                };
              },
            }),
            ...(placeJobsSection ? [placeJobsSection] : []),
            ...(placeRegistrySection ? [placeRegistrySection] : []),
            ...(operatorSettingsSection ? [operatorSettingsSection] : []),
            ...(placeSystemItems.length ? [{
              key: "system",
              label: t("shell.nav.system", "System"),
              items: dedupeEntries(placeSystemItems),
            }] : []),
            ...injectedSections,
          ]
        : adminSidebarSections,
    [sectionsView, sectionNavigationQuery.data, t, placeJobsSection, placeRegistrySection, operatorSettingsSection, placeSystemItems, injectedSections, adminSidebarSections, auth.session],
  );
  const routeLabels = useMemo(
    () => {
      const sidebarRouteLabels = sidebarSections.flatMap((section) =>
          section.items.map((item) => [item.to, item.label] as const),
        );
      const settingsRouteLabels = (auth.session?.settings_pages ?? []).map(
        (page) =>
          [
            page.path,
            shellNavigationLabel(page.page_key, page.title, page.nav_label),
          ] as const,
      );
      const registeredRouteLabels = (auth.session?.registered_pages ?? []).map(
        (page) =>
          [
            page.path,
            shellNavigationLabel(page.page_key, page.title, page.label, page.nav_label),
          ] as const,
      );
      return new Map([
        ...sidebarRouteLabels,
        ...settingsRouteLabels,
        ...registeredRouteLabels,
      ]);
    },
    [auth.session?.registered_pages, auth.session?.settings_pages, sidebarSections],
  );
  const breadcrumbs = useMemo(
    () => breadcrumbsForPath(location.pathname, routeLabels, t),
    [location.pathname, routeLabels, t],
  );

  const pendingApprovals = approvalJobs.length;

  function openApprovalJob(job: AwaitingApprovalJob) {
    const jobId = approvalJobId(job);
    if (!jobId) return;
    setApprovalsOpen(false);
    ignoreAsyncResult(navigate(approvalJobPath(job, sectionsView ? sectionNavigationQuery.data : undefined)));
  }

  async function handleAccountChange(accountId: string) {
    // The server moves the session; the bootstrap and every account-scoped
    // cache are reloaded, and the person lands on the new account's home.
    setChangingAccount(true);
    setApprovalsOpen(false);
    try {
      await auth.switchAccount(accountId);
    } catch (error) {
      // Refused (no role there any more, say): reload the session so the menu shows
      // the accounts the person can switch into now.
      await auth.refresh();
      throw error;
    } finally {
      setChangingAccount(false);
    }
    ignoreAsyncResult(loadWorkspaces());
    ignoreAsyncResult(navigate("/", { replace: true }));
  }

  async function handleLogout() {
    setLoggingOut(true);
    try {
      await auth.logout();
      ignoreAsyncResult(navigate("/login", { replace: true }));
    } finally {
      setLoggingOut(false);
    }
  }

  function openSearchResult(item: GlobalSearchItem) {
    const deepLink = firstStringFromUnknownValue([item.deep_link, ""]).trim();
    const target = deepLink.startsWith("/")
      ? deepLink
      : defaultSearchRoute(item);
    searchPanelOpenRef.current = false;
    searchReturnFocusRef.current = null;
    setSearchPanelOpen(false);
    setApprovalsOpen(false);
    ignoreAsyncResult(navigate(target));
  }

  function handleWorkspaceSelectionChange(workspaceId: string) {
    const nextWorkspaceId = normalizeWorkspaceId(workspaceId);
    setSelectedWorkspaceId((current) => (current === nextWorkspaceId ? current : nextWorkspaceId));
  }

  // The active workspace applies as non-removable request context.
  const searchWorkspaceOptions = useMemo(
    () =>
      workspaceOptions.map((workspace) => ({
        value: workspace.id,
        label: workspace.displayName || workspace.workspaceKey || workspace.id,
      })),
    [workspaceOptions],
  );
  const userDisplayName =
    auth.session?.user?.display_name ||
    auth.session?.user?.username ||
    t("shell.header.unknown_user", "Unknown user");
  const header = (
    <AppShellHeader
      approvalError={approvalError}
      approvalJobs={approvalJobs}
      approvalLoaded={approvalLoaded}
      approvalLoading={approvalLoading}
      approvalsOpen={approvalsOpen}
      breadcrumbs={breadcrumbs}
      hasNoticeFeeds={notices.hasFeeds}
      notices={notices.items}
      noticeTotal={notices.total}
      noticeOverflowLinks={notices.overflowLinks}
      onOpenNotice={() => setApprovalsOpen(false)}
      personalNotifications={personalNotifications.items}
      personalUnread={personalNotifications.unread}
      onOpenPersonalNotification={(notification) => {
        if (notification.link) setApprovalsOpen(false);
        ignoreAsyncResult(personalNotifications.markRead(notification.id));
      }}
      onMarkAllPersonalRead={() => ignoreAsyncResult(personalNotifications.markAllRead())}
      onMarkPersonalRead={(notification) => ignoreAsyncResult(personalNotifications.markRead(notification.id))}
      onOpenApprovalJob={openApprovalJob}
      onOpenSearch={openGlobalSearchSurface}
      onRetryApprovals={() => ignoreAsyncResult(refreshAwaitingApprovals())}
      onToggleApprovals={() => setApprovalsOpen((current) => !current)}
      mobileNavOpen={mobileNavOpen}
      onOpenMobileNav={() => setMobileNavOpen(true)}
      onToggleRail={toggleRail}
      pendingApprovals={pendingApprovals}
      railExpanded={railState === "expanded"}
    />
  );
  const searchOverlay = searchPanelOpen ? (
    <AdvancedSearchDialog
      canSearchAccountWide={canListWorkspaces}
      onClose={closeGlobalSearchSurface}
      onOpenResult={openSearchResult}
      open={searchPanelOpen}
      selectedWorkspaceId={selectedWorkspaceId}
      workspaceOptions={searchWorkspaceOptions}
    />
  ) : null;
  const sidebar = (
    <AppShellSidebar
      accountOptions={accountOptions}
      accountAdminLabels={auth.session?.account_admin_labels}
      canManageUsers={hasCapability(permissions, "manage_users")}
      currentAccountId={currentAccountId}
      loggingOut={loggingOut}
      onAccountChange={(accountId) => ignoreAsyncResult(handleAccountChange(accountId))}
      onExpandRail={expandRail}
      onLogout={handleLogout}
      onRetryWorkspaces={() => ignoreAsyncResult(loadWorkspaces())}
      onThemeChange={setThemeMode}
      onToggleRail={toggleRail}
      onWorkspaceChange={handleWorkspaceSelectionChange}
      pathname={location.pathname}
      railState={railState}
      sections={sidebarSections}
      selectedWorkspaceId={selectedWorkspaceId}
      themeMode={themeMode}
      userDisplayName={userDisplayName}
      workspaceError={workspaceError}
      workspaceLoading={workspaceLoading}
      workspaceOptions={workspaceOptions}
    />
  );

  if (
    auth.session?.user
    && auth.session.installation_admin !== true
    && withoutAnyCompany(normalizeAccountMemberships(auth.session.user.account_memberships))
  ) {
    return (
      <div className="app-shell-root" data-shell-theme={themeMode}>
        <NoCompanyAccess loggingOut={loggingOut} onSignOut={handleLogout} />
      </div>
    );
  }

  return (
    <div className="app-shell-root" data-shell-theme={themeMode}>
      <ShellLayout
        header={header}
        maintenance={<><MaintenanceBanner /><CoreUpdateBanner installationAdmin={auth.session?.installation_admin === true} /><AgentExpiryBanner /><AccessRemovedBanner items={personalNotifications.items} onDismiss={personalNotifications.markRead} /></>}
        closeMobileNavLabel={t("react.shared.close_menu", "Close menu")}
        mobileNavOpen={mobileNavOpen}
        onCloseMobileNav={closeMobileNav}
        railState={railState}
        sidebar={sidebar}
      >
        {children}
      </ShellLayout>

      {searchOverlay}
    </div>
  );
}
