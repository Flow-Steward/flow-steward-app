import { createElement, lazy, Suspense, useState, type ComponentType } from "react";
import { createBrowserRouter, RouterProvider, Navigate, Outlet, Route, Routes, useLocation } from "react-router";

import { AppShell } from "@/components/layout/AppShell";
import { holdForLoader } from "@/components/shared/loader-clock";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { PagePlaceholder } from "@/components/shared/page-placeholder";
import { registeredPageComponents } from "@/app/extensions";
import { RequireAdmin, RequireAuth, RequireCapability, RequireSecretsPage, RequireSection, RequireSettingsPage, RequireWorkflowRegistry } from "@/lib/auth/guards";
import { RequireWorkflowBuilder } from "@/pages/workflows/shared/require-workflow-builder";
import { hasCapability } from "@/lib/auth/capabilities";
import { sessionPermissions } from "@/lib/auth/permissions";
import type { RegisteredPageRecord } from "@/lib/auth/AuthProvider";
import { useAuth } from "@/lib/auth/useAuth";
import { userAccessExtension } from "@/lib/auth/module-settings-metadata";
import { userPagePath } from "@/pages/settings/users/user-page-path";
import { useI18n } from "@/lib/i18n/useI18n";
import { BootstrapPage } from "@/pages/auth/bootstrap";
import { LoginPage } from "@/pages/auth/login";
import { PasswordLengthNotice } from "@/pages/auth/login/password-length-notice";
import { PublicAuthMotionLayout } from "@/pages/auth/public-auth-motion";
import { ResetPasswordPage } from "@/pages/auth/reset-password";
import { DashboardPage } from "@/pages/dashboard";
import { OperatorSectionsHomePage } from "@/pages/operator/home";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { trimRepeatedEdges } from "@/lib/utils/string-normalization";

function lazyNamed<T extends Record<string, unknown>, K extends keyof T>(
  loader: () => Promise<T>,
  exportName: K,
) {
  return lazy(async () => ({ default: (await holdForLoader(loader()))[exportName] as ComponentType }));
}

const ExtensionsHubPage = lazyNamed(() => import("@/pages/extensions"), "ExtensionsHubPage");
const JobsDetailPage = lazyNamed(() => import("@/pages/jobs/detail"), "JobsDetailPage");
const JobsListPage = lazyNamed(() => import("@/pages/jobs/list"), "JobsListPage");
const MonitoringPage = lazyNamed(() => import("@/pages/monitoring"), "MonitoringPage");
const ProjectsDetailPage = lazyNamed(() => import("@/pages/projects/detail"), "ProjectsDetailPage");
const ProjectsListPage = lazyNamed(() => import("@/pages/projects/list"), "ProjectsListPage");
const OperatorSectionPage = lazyNamed(() => import("@/pages/operator/section-page"), "OperatorSectionPage");
const OperatorJobPage = lazyNamed(() => import("@/pages/operator/job-page"), "OperatorJobPage");
const RegistryAgentsPage = lazyNamed(() => import("@/pages/registry/agents"), "RegistryAgentsPage");
const RegistryAgentsDetailPage = lazyNamed(
  () => import("@/pages/registry/agents/detail"),
  "RegistryAgentsDetailPage",
);
const RegistryChangelogPage = lazyNamed(
  () => import("@/pages/registry/changelog"),
  "RegistryChangelogPage",
);
const RegistryDataContractsPage = lazyNamed(
  () => import("@/pages/registry/data-contracts"),
  "RegistryDataContractsPage",
);
const RegistryDataContractsDetailPage = lazyNamed(
  () => import("@/pages/registry/data-contracts/detail"),
  "RegistryDataContractsDetailPage",
);
const RegistryDataConnectionsPage = lazyNamed(
  () => import("@/pages/registry/data-connections"),
  "RegistryDataConnectionsPage",
);
const RegistryDatasetsPage = lazyNamed(
  () => import("@/pages/registry/datasets"),
  "RegistryDatasetsPage",
);
const RegistryDatasetsDetailPage = lazyNamed(
  () => import("@/pages/registry/datasets/detail"),
  "RegistryDatasetsDetailPage",
);
const RegistryFieldsPage = lazyNamed(() => import("@/pages/registry/fields"), "RegistryFieldsPage");
const RegistryFieldsDetailPage = lazyNamed(
  () => import("@/pages/registry/fields/detail"),
  "RegistryFieldsDetailPage",
);
const RegistryGuardrailsPage = lazyNamed(
  () => import("@/pages/registry/guardrails"),
  "RegistryGuardrailsPage",
);
const RegistryGuardrailsDetailPage = lazyNamed(
  () => import("@/pages/registry/guardrails/detail"),
  "RegistryGuardrailsDetailPage",
);
const RegistryMcpDetailPage = lazyNamed(
  () => import("@/pages/registry/mcp/detail"),
  "RegistryMcpDetailPage",
);
const RegistryMcpPage = lazyNamed(() => import("@/pages/registry/mcp"), "RegistryMcpPage");
const RegistrySecretsPage = lazyNamed(() => import("@/pages/registry/secrets"), "RegistrySecretsPage");
const RegistryPublishedBlocksPage = lazyNamed(
  () => import("@/pages/registry/published-blocks"),
  "RegistryPublishedBlocksPage",
);
const RegistryPublishedBlocksDetailPage = lazyNamed(
  () => import("@/pages/registry/published-blocks/detail"),
  "RegistryPublishedBlocksDetailPage",
);
const RegistrySkillsPage = lazyNamed(() => import("@/pages/registry/skills"), "RegistrySkillsPage");
const RegistrySkillsDetailPage = lazyNamed(
  () => import("@/pages/registry/skills/detail"),
  "RegistrySkillsDetailPage",
);
const RegistryToolsPage = lazyNamed(() => import("@/pages/registry/tools"), "RegistryToolsPage");
const RegistryToolsDetailPage = lazyNamed(
  () => import("@/pages/registry/tools/detail"),
  "RegistryToolsDetailPage",
);
const RegistryWorkspacesPage = lazyNamed(
  () => import("@/pages/registry/workspaces"),
  "RegistryWorkspacesPage",
);
const RegistryWorkspacesDetailPage = lazyNamed(
  () => import("@/pages/registry/workspaces/detail"),
  "RegistryWorkspacesDetailPage",
);
const OAuthConsentPage = lazyNamed(() => import("@/pages/oauth/consent"), "OAuthConsentPage");
const InvitationPage = lazyNamed(() => import("@/pages/invitations"), "InvitationPage");
const SettingsAccountPage = lazyNamed(() => import("@/pages/settings/account"), "SettingsAccountPage");
const SettingsHubPage = lazyNamed(() => import("@/pages/settings/hub"), "SettingsHubPage");
const SettingsSecurityPage = lazyNamed(() => import("@/pages/settings/security"), "SettingsSecurityPage");
const SettingsUsersPage = lazyNamed(() => import("@/pages/settings/users"), "SettingsUsersPage");
const SettingsUserPage = lazyNamed(() => import("@/pages/settings/users/user-page"), "SettingsUserPage");
const TrashPage = lazyNamed(() => import("@/pages/trash"), "TrashPage");
const WorkflowsImportPage = lazyNamed(() => import("@/pages/workflows/import"), "WorkflowsImportPage");
const WorkflowsListPage = lazyNamed(() => import("@/pages/workflows/list"), "WorkflowsListPage");
const WorkflowsOverviewPage = lazyNamed(
  () => import("@/pages/workflows/overview"),
  "WorkflowsOverviewPage",
);
const WorkflowsProjectsPage = lazyNamed(
  () => import("@/pages/workflows/projects"),
  "WorkflowsProjectsPage",
);

const WorkflowsBuilderPageLazy = lazy(async () => {
  const module = await holdForLoader(import("@/pages/workflows/builder"));
  return { default: module.WorkflowsBuilderPage };
});

// Host renderer for module pages declared without a compiled component (ADR 0082).
const HOST_RENDERED_SURFACE_KINDS = new Set(["resource_admin", "resource_report", "status_document", "choice_grid"]);
const RegisteredSettingsResourceAdminPageLazy = lazy(async () => {
  const module = await holdForLoader(import("@/pages/settings/hub"));
  return { default: module.RegisteredSettingsResourceAdminPage };
});

export function HomeGate() {
  const auth = useAuth();
  const { t } = useI18n();

  if (auth.status === "loading") {
    return <PageLoadingState label={t("react.routing.restoring_session", "Restoring your session")} standalone />;
  }

  if (auth.session?.bootstrap_required) {
    return <Navigate replace to="/bootstrap" />;
  }

  if (!auth.isAuthenticated) return <Navigate replace to="/login" />;
  // An admin lands on the Dashboard; operators and viewers on their sections (ADR 0075).
  const administers = hasCapability(sessionPermissions(auth.session), "administer_platform");
  return <Navigate replace to={administers ? "/dashboard" : "/sections"} />;
}

function ProtectedLayout() {
  const { t } = useI18n();
  return (
    <RequireAuth>
      <AppShell>
        <Suspense fallback={<PageLoadingState label={t("react.routing.preparing_page", "Preparing this page")} />}>
          <Outlet />
        </Suspense>
      </AppShell>
    </RequireAuth>
  );
}

function ShellNotFound() {
  const location = useLocation();
  const { t } = useI18n();

  return (
    <PagePlaceholder
      eyebrow={t("react.routing.page_unavailable", "Page unavailable")}
      title={t("react.routing.page_not_available", "This page is not available.")}
      description={t("react.routing.screen_not_found", 'We could not find a screen for "{path}".', { path: location.pathname })}
      status={t("react.routing.unavailable", "Unavailable")}
    />
  );
}

function normalizeRoutePath(path: string) {
  const normalized = `/${trimRepeatedEdges(firstStringFromUnknownValue([path, ""]).trim(), "/")}`;
  return normalized === "/" ? "/" : normalized;
}

function registeredPageSurfaceKind(page: RegisteredPageRecord): string {
  const surface = page.control_surface;
  if (!surface || typeof surface !== "object" || Array.isArray(surface)) {
    return "";
  }
  return firstStringFromUnknownValue([surface.kind, ""]).trim();
}

function RegisteredPageRoute() {
  const auth = useAuth();
  const { t } = useI18n();
  const location = useLocation();
  const currentPath = normalizeRoutePath(location.pathname);
  const page = (auth.session?.registered_pages || []).find(
    (candidate) => normalizeRoutePath(candidate.path) === currentPath,
  );

  if (!page) {
    return <ShellNotFound />;
  }

  const componentKey = firstStringFromUnknownValue([page.component_key, ""]).trim();
  const Component = componentKey ? registeredPageComponents[componentKey] : undefined;
  if (!Component && HOST_RENDERED_SURFACE_KINDS.has(registeredPageSurfaceKind(page))) {
    return <RegisteredSettingsResourceAdminPageLazy key={currentPath} page={page} />;
  }
  if (!Component) {
    return (
      <PagePlaceholder
        eyebrow={t("react.routing.page_unavailable", "Page unavailable")}
        title={t("react.routing.page_not_available", "This page is not available.")}
        description={t("react.routing.registered_screen_missing", "The registered screen is not included in this frontend build.")}
        status={t("react.routing.unavailable", "Unavailable")}
      />
    );
  }

  return createElement(Component, { key: currentPath, page });
}

function SettingsDynamicRoute() {
  const auth = useAuth();
  const location = useLocation();
  const currentPath = normalizeRoutePath(location.pathname);
  const registeredPage = (auth.session?.registered_pages || []).find(
    (candidate) => normalizeRoutePath(candidate.path) === currentPath,
  );
  const settingsPage = (auth.session?.settings_pages || []).find(
    (candidate) => normalizeRoutePath(candidate.path) === currentPath,
  );
  // A module's page of a person's access is the access block of Core's user page:
  // its address (deep links, links of the module) forwards there.
  const accessPagePath = userAccessExtension(auth.session?.settings_pages ?? [])?.accessPagePath ?? "";
  if (accessPagePath && normalizeRoutePath(accessPagePath) === currentPath) {
    const item = new URLSearchParams(location.search).get("item")?.trim() ?? "";
    return <Navigate replace to={item ? userPagePath(item) : "/settings/users"} />;
  }
  // A compiled page wins; a host-rendered settings tab stays inside the hub.
  const registeredComponentKey = firstStringFromUnknownValue([registeredPage?.component_key, ""]).trim();
  if (registeredPage && (registeredComponentKey || !settingsPage?.settings_tab)) {
    return <RegisteredPageRoute />;
  }
  return settingsPage ? <SettingsHubPage /> : <ShellNotFound />;
}

export function AppRouter() {
  const configuredBase = (import.meta.env.BASE_URL || "/app/").replace(/\/$/, "") || "/app";
  const pathname = globalThis.window === undefined ? "/app" : globalThis.location.pathname;
  const basename = pathname === "/app" || pathname.startsWith("/app/") ? configuredBase : "";

  const [router] = useState(() => createBrowserRouter(
    [{ path: "*", element: <AppRoutes /> }],
    { basename },
  ));
  return <RouterProvider router={router} />;
}

function AppRoutes() {
  const { t } = useI18n();
  return (
    <>
      <PasswordLengthNotice />
      <Routes>
        <Route index element={<HomeGate />} />
        <Route path="bootstrap" element={<BootstrapPage />} />
        <Route element={<PublicAuthMotionLayout />}>
          <Route path="login" element={<LoginPage />} />
          <Route path="login/company/:accountKey" element={<LoginPage />} />
          <Route path="forgot-password" element={<ResetPasswordPage />} />
          <Route path="reset-password" element={<ResetPasswordPage />} />
        </Route>
        {/* Standalone: the error variant renders before sign-in, the request
            variant guards itself with RequireAuth (ADR 0047). */}
        <Route
          path="oauth/consent"
          element={
            <Suspense fallback={<PageLoadingState label={t("react.routing.preparing_page", "Preparing this page")} standalone />}>
              <OAuthConsentPage />
            </Suspense>
          }
        />

        {/* ADR 0085: an invitation link, answered by the signed-in person; outside the
            app shell, since a person with a role nowhere yet may open it. */}
        <Route
          path="invitations/:token"
          element={
            <Suspense fallback={<PageLoadingState label={t("react.routing.preparing_page", "Preparing this page")} standalone />}>
              <InvitationPage />
            </Suspense>
          }
        />

        <Route
          path="registry/workflows/:workflowId/builder"
          element={
            <RequireWorkflowBuilder>
              <Suspense fallback={<PageLoadingState label={t("react.routing.preparing_builder", "Preparing the workflow builder")} standalone />}>
                <WorkflowsBuilderPageLazy />
              </Suspense>
            </RequireWorkflowBuilder>
          }
        />

        <Route element={<ProtectedLayout />}>
          <Route path="dashboard" element={<DashboardPage />} />
          <Route path="sections" element={<OperatorSectionsHomePage />} />
          {/* ADR 0066 amendment: an operator replaces secret values (a changed
              mailbox password) without the registry; binding stays the admin's. */}
          <Route path="secrets" element={<RequireSecretsPage><RegistrySecretsPage /></RequireSecretsPage>} />
          <Route path="extensions" element={<RequireSection section="extensions"><ExtensionsHubPage /></RequireSection>} />
          <Route path="extensions/:extensionId" element={<ExtensionsHubPage />} />
          <Route path="security" element={<RequireCapability capability="administer_platform"><SettingsSecurityPage /></RequireCapability>} />
          <Route path="security/projects/:projectId" element={<RequireCapability capability="administer_platform"><SettingsSecurityPage /></RequireCapability>} />
          <Route path="jobs">
            <Route index element={<JobsListPage />} />
            <Route path=":jobId" element={<JobsDetailPage />} />
          </Route>

          <Route path="projects">
            <Route index element={<ProjectsListPage />} />
            <Route path="new" element={<ShellNotFound />} />
            <Route path=":projectId" element={<ProjectsDetailPage />} />
            {/* ADR 0075: a published workflow in one project, where operators and viewers work. */}
            <Route path=":projectId/workflows/:workflowId/work" element={<OperatorSectionPage />} />
            {/* A job of the section, with the list it was opened from (the review queue). */}
            <Route path=":projectId/workflows/:workflowId/work/jobs/:jobId" element={<OperatorJobPage />} />
            {/* The Notifications tab is a read-only overview; subscriptions are edited here. */}
            <Route path=":projectId/kb" element={<ShellNotFound />} />
          </Route>

          <Route path="settings">
            {/* The hub is the frame for every settings tab: it owns the header and
                the tab row and picks the panel from the path, so switching tabs
                keeps the row in place instead of leaving the hub. */}
            <Route element={<RequireCapability capability="administer_platform"><SettingsHubPage /></RequireCapability>}>
              <Route index />
              <Route path="general" />
              <Route path="providers" />
              <Route path="service-accounts" />
              <Route path="security" />
              <Route path="email" />
              <Route path="retention" />
              <Route path="notifications" />
              <Route path="secret-storage" />
            </Route>
            <Route path="account" element={<SettingsAccountPage />} />
            <Route path="users" element={<RequireCapability capability="manage_users"><SettingsUsersPage /></RequireCapability>} />
            {/* One person: Edit user, with a module's access block "Edit user and access". */}
            <Route path="users/:userId" element={<RequireCapability capability="manage_users"><SettingsUserPage /></RequireCapability>} />
            {/* A module page declares its own permission; built-in tabs stay admin-only. */}
            <Route path=":settingsPageKey" element={<RequireSettingsPage><SettingsDynamicRoute /></RequireSettingsPage>} />
          </Route>

          <Route path="monitoring" element={<RequireCapability capability="administer_platform"><MonitoringPage /></RequireCapability>} />
          <Route path="trash" element={<RequireCapability capability="administer_platform"><TrashPage /></RequireCapability>} />

          <Route path="registry" element={<RequireCapability capability="read_registry"><Outlet /></RequireCapability>}>
            <Route index element={<Navigate replace to="agents" />} />
            <Route path="changelog" element={<RegistryChangelogPage />} />
            <Route path="mcp" element={<RegistryMcpPage />} />
            <Route path="mcp/:connectorId" element={<RegistryMcpDetailPage />} />
            <Route path="data-connections" element={<RegistryDataConnectionsPage />} />
            <Route path="secrets" element={<RegistrySecretsPage />} />
            <Route path="workspaces" element={<RegistryWorkspacesPage />} />
            <Route path="workspaces/:workspaceId" element={<RequireCapability capability="administer_platform"><RegistryWorkspacesDetailPage /></RequireCapability>} />
            <Route path="data-contracts" element={<RegistryDataContractsPage />} />
            <Route path="data-contracts/:contractId" element={<RegistryDataContractsDetailPage />} />
            <Route path="fields" element={<RegistryFieldsPage />} />
            <Route path="fields/:fieldKey" element={<RegistryFieldsDetailPage />} />
            <Route path="published-blocks" element={<RegistryPublishedBlocksPage />} />
            <Route path="published-blocks/:blockKey" element={<RegistryPublishedBlocksDetailPage />} />
          </Route>

          {/* ADR 0076 §8c: a role of a place may open these sections for the company. */}
          <Route path="registry/agents" element={<RequireSection section="agents"><Outlet /></RequireSection>}>
            <Route index element={<RegistryAgentsPage />} />
            <Route path=":agentId" element={<RegistryAgentsDetailPage />} />
          </Route>
          <Route path="registry/tools" element={<RequireSection section="tools"><Outlet /></RequireSection>}>
            <Route index element={<RegistryToolsPage />} />
            <Route path=":toolId" element={<RegistryToolsDetailPage />} />
          </Route>
          <Route path="registry/skills" element={<RequireSection section="skills"><Outlet /></RequireSection>}>
            <Route index element={<RegistrySkillsPage />} />
            <Route path=":skillId" element={<RegistrySkillsDetailPage />} />
          </Route>
          <Route path="registry/guardrails" element={<RequireSection section="guardrails"><Outlet /></RequireSection>}>
            <Route index element={<RegistryGuardrailsPage />} />
            <Route path=":guardrailId" element={<RegistryGuardrailsDetailPage />} />
          </Route>
          <Route path="registry/datasets" element={<RequireSection section="datasets"><Outlet /></RequireSection>}>
            <Route index element={<RegistryDatasetsPage />} />
            <Route path=":datasetId" element={<RegistryDatasetsDetailPage />} />
          </Route>

          <Route path="registry/workflows" element={<RequireWorkflowRegistry><Outlet /></RequireWorkflowRegistry>}>
            <Route index element={<WorkflowsListPage />} />
            <Route
              path="import"
              element={
                <RequireAdmin>
                  <WorkflowsImportPage />
                </RequireAdmin>
              }
            />
            <Route path=":workflowId" element={<WorkflowsOverviewPage />} />
            <Route path=":workflowId/projects" element={<WorkflowsProjectsPage />} />
          </Route>

          <Route path="*" element={<RegisteredPageRoute />} />
        </Route>

        <Route
          path="*"
          element={
            <main className="min-h-screen bg-slate-950 px-6 py-10 text-white">
              <div className="mx-auto flex max-w-6xl flex-col gap-6">
                <ShellNotFound />
              </div>
            </main>
          }
        />
      </Routes>
    </>
  );
}
