import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { useAuth } from "@/lib/auth/useAuth";
import { RegisteredSettingsResourceAdminPage, SettingsHubPage } from "@/pages/settings/hub";
import { stringFromUnknownValue } from "@/lib/utils/unknown-values";
import { fallbackContext, I18nContext } from "@/lib/i18n/context";
import { interpolate } from "@/lib/i18n/interpolate";
import { sessionUser } from "@/test/role-permissions";

vi.mock("@/lib/http/client", () => ({
  fetchJson: vi.fn(),
}));

vi.mock("@/lib/auth/useAuth", () => ({
  useAuth: vi.fn(),
}));

vi.mock("@/pages/settings/service-accounts", () => ({
  SettingsServiceAccountsPage: () => <div>Service accounts surface</div>,
}));

vi.mock("@/pages/settings/general", () => ({
  SettingsGeneralPage: () => <div>General surface</div>,
}));

vi.mock("@/pages/settings/security", () => ({
  SettingsSecurityPage: () => <div>Security surface</div>,
}));

const mockedUseAuth = vi.mocked(useAuth);
const mockedFetchJson = vi.mocked(fetchJson);

describe("SettingsHubPage", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue({});
    mockedUseAuth.mockReturnValue({
      error: null,
      isAuthenticated: true,
      logout: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
      switchAccount: vi.fn(async () => undefined),
      session: {
        authenticated: true,
        auth_source: "local",
        bootstrap_required: false,
        external_auth_enabled: false,
        local_auth_enabled: true,
        roles: ["admin"],
        user: sessionUser("admin"),
        permissions: {
          can_read: true,
          can_mutate: true,
        },
        account_memberships: [],
        i18n: {
          locale: "en",
          fallback_locale: "en",
          supported_locales: [],
          messages: {},
        },
        feature_flags: {},
        environment: {
          edition: "community",
        },
        settings_pages: [
          {
            page_key: "service_accounts",
            title: "Service Accounts",
            path: "/settings/service-accounts",
            settings_tab: true,
            sort_order: 10,
          },
        ],
        registered_pages: [],
        shell_navigation: {},
      },
      status: "authenticated",
    });
  });

  it("localizes the loaded resource count in the registered settings surface", async () => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "record-1", name: "Fixture record" }, { id: "record-2", name: "Fixture record two" }] });
    const auth = mockedUseAuth();
    mockedUseAuth.mockReturnValue({ ...auth, session: { ...auth.session!, settings_pages: [{ page_key: "fixture", title: "Fixture", path: "/settings/fixture", settings_tab: true, sort_order: 1, control_surface: { kind: "resource_admin", resources: [{ key: "records", title: "Fixture records", list_path: "/api/private/fixture", item_path: "/api/private/fixture/{id}", collection_key: "items", id_field: "id", display_field: "name", fields: [{ key: "name", label: "Name", type: "text", required: true }] }] } }] } });
    const messages: Record<string, string> = { "react.settings.records_count": "Įrašų: {count}" };
    render(<I18nContext.Provider value={{ ...fallbackContext, locale: "lt", messages, t: (key, text = "", params) => interpolate(messages[key] || text, params) }}><MemoryRouter initialEntries={["/settings/fixture"]}><Routes><Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} /></Routes></MemoryRouter></I18nContext.Provider>);
    await waitFor(() => expect(screen.getByText("Įrašų: 2")).toBeInTheDocument());
    expect(screen.queryByText("2 records")).not.toBeInTheDocument();
  });

  it.each([undefined, "Owner empty label", ""])("localizes only an absent resource empty label, preserving explicit metadata %s", async (emptyLabel) => {
    mockedFetchJson.mockResolvedValue({ items: [] });
    const auth = mockedUseAuth();
    const resource = { key: "records", title: "Fixture records", list_path: "/api/private/fixture", item_path: "/api/private/fixture/{id}", collection_key: "items", id_field: "id", display_field: "name", fields: [{ key: "name", label: "Owner field", type: "text", required: true }], ...(emptyLabel === undefined ? {} : { empty_label: emptyLabel }) };
    mockedUseAuth.mockReturnValue({ ...auth, session: { ...auth.session!, settings_pages: [{ page_key: "fixture", title: "Fixture", path: "/settings/fixture", settings_tab: true, sort_order: 1, control_surface: { kind: "resource_admin", resources: [resource] } }] } });
    const messages: Record<string, string> = { "react.settings.no_records_configured": "Įrašų nesukonfigūruota." };
    render(<I18nContext.Provider value={{ ...fallbackContext, locale: "lt", messages, t: (key, text = "", params) => interpolate(messages[key] || text, params) }}><MemoryRouter initialEntries={["/settings/fixture"]}><Routes><Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} /></Routes></MemoryRouter></I18nContext.Provider>);
    await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith("/api/private/fixture"));
    await waitFor(() => expect(screen.getByRole("table", { name: "Fixture records" })).toHaveAttribute("aria-busy", "false"));
    if (emptyLabel === undefined) expect(screen.getByText("Įrašų nesukonfigūruota.")).toBeInTheDocument();
    else if (emptyLabel) expect(screen.getByText(emptyLabel)).toBeInTheDocument();
    else expect(screen.queryByText("Įrašų nesukonfigūruota.")).not.toBeInTheDocument();
    expect(screen.queryByText("No records are configured.")).not.toBeInTheDocument();
  });

  it("keeps registered service accounts visible in the settings hub", () => {
    render(
      <MemoryRouter initialEntries={["/settings"]}>
        <SettingsHubPage />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "Service Accounts" })).toBeInTheDocument();
    expect(screen.getByText("Service accounts surface")).toBeInTheDocument();
  });

  it("mounts only the active settings tab", () => {
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [
          {
            page_key: "general",
            title: "General",
            path: "/settings/general",
            settings_tab: true,
            sort_order: 5,
          },
          {
            page_key: "service_accounts",
            title: "Service Accounts",
            path: "/settings/service-accounts",
            settings_tab: true,
            sort_order: 10,
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings"]}>
        <SettingsHubPage />
      </MemoryRouter>,
    );

    expect(screen.getByText("General surface")).toBeInTheDocument();
    expect(screen.queryByText("Service accounts surface")).not.toBeInTheDocument();
  });

  it("keeps general and security visible when registry data is unavailable", () => {
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings"]}>
        <SettingsHubPage />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "General" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Security" })).toBeInTheDocument();
    expect(screen.getByText("General surface")).toBeInTheDocument();
  });

  it("activates a registered custom settings path through the shell slot", () => {
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [
          {
            page_key: "custom_module",
            title: "Custom Module",
            path: "/settings/custom-module",
            settings_tab: true,
            sort_order: 50,
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings/custom-module"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "Custom Module" })).toHaveAttribute(
      "data-tab",
      "custom_module",
    );
    expect(screen.getByRole("link", { name: "Open Custom Module" })).toHaveAttribute(
      "href",
      "/settings/custom-module",
    );
    expect(mockedFetchJson).not.toHaveBeenCalled();
  });

  it("renders a registered resource admin control surface from registry metadata", async () => {
    mockedFetchJson.mockImplementation(async (path) => {
      const requestPath = stringFromUnknownValue(path);
      if (requestPath === "/api/private/sources") {
        return {
          items: [
            {
              key: "workforce-directory",
              name: "Workforce Directory",
              kind: "external",
              enabled: true,
            },
          ],
        };
      }
      if (requestPath === "/api/private/policies") {
        return {
          items: [
            {
              id: "policy-uuid",
              source_key: "workforce-directory",
              match: "example.com",
              priority: 10,
              enabled: true,
            },
          ],
        };
      }
      return {};
    });
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [
          {
            page_key: "access_admin",
            title: "Access Admin",
            path: "/settings/access-admin",
            settings_tab: true,
            sort_order: 50,
            control_surface: {
              kind: "resource_admin",
              description: "Manage access records.",
              resources: [
                {
                  key: "sources",
                  title: "Directory Sources",
                  description: "Sources available for sign-in.",
                  list_path: "/api/private/sources",
                  item_path: "/api/private/sources/{key}",
                  collection_key: "items",
                  record_key: "item",
                  id_field: "key",
                  display_field: "name",
                  summary_fields: ["kind"],
                  fields: [
                    { key: "key", label: "Key", type: "text", required: true, create_only: true },
                    { key: "name", label: "Name", type: "text", required: true },
                    { key: "kind", label: "Kind", type: "select", options: ["external"], default: "external" },
                    { key: "enabled", label: "Enabled", type: "checkbox", default: true },
                  ],
                },
                {
                  key: "policies",
                  title: "Access Policies",
                  list_path: "/api/private/policies",
                  item_path: "/api/private/policies/{id}",
                  collection_key: "items",
                  record_key: "item",
                  id_field: "id",
                  display_field: "match",
                  summary_fields: ["source_key", "priority"],
                  fields: [
                    { key: "source_key", label: "Source key", type: "text", required: true },
                    { key: "match", label: "Match", type: "text", required: true },
                    { key: "priority", label: "Priority", type: "number", default: 0 },
                  ],
                },
              ],
            },
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings/access-admin"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText("Workforce Directory")).toBeInTheDocument());
    expect(screen.getByText("example.com")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Add" })).toHaveLength(2);
    expect(screen.queryByText(/dedicated React screen/i)).not.toBeInTheDocument();
    expect(mockedFetchJson).toHaveBeenCalledWith("/api/private/sources");
    expect(mockedFetchJson).toHaveBeenCalledWith("/api/private/policies");
  });

  it("lets administrators edit predefined records without offering Add or Delete", async () => {
    mockedFetchJson.mockImplementation(async (path, init) => {
      const requestPath = stringFromUnknownValue(path);
      if (!init && requestPath === "/api/private/sources") {
        return { items: [{ key: "source-a", name: "Source A" }] };
      }
      return { item: {} };
    });
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [
          {
            page_key: "resource_admin",
            title: "Resource Admin",
            path: "/settings/resource-admin",
            settings_tab: true,
            sort_order: 50,
            control_surface: {
              kind: "resource_admin",
              resources: [
                {
                  key: "sources",
                  title: "Sources",
                  list_path: "/api/private/sources",
                  item_path: "/api/private/sources/{key}",
                  id_field: "key",
                  display_field: "name",
                  allow_create: false,
                  allow_delete: false,
                  fields: [{ key: "name", label: "Name", type: "text", required: true }],
                },
              ],
            },
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings/resource-admin"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText("Source A")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });

  it("hides the edit action when a resource admin resource disallows edit", async () => {
    mockedFetchJson.mockImplementation(async (path, init) => {
      const requestPath = stringFromUnknownValue(path);
      if (!init && requestPath === "/api/private/sources") {
        return { items: [{ key: "source-a", name: "Source A" }] };
      }
      return { item: {} };
    });
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [
          {
            page_key: "resource_admin",
            title: "Resource Admin",
            path: "/settings/resource-admin",
            settings_tab: true,
            sort_order: 50,
            control_surface: {
              kind: "resource_admin",
              resources: [
                {
                  key: "sources",
                  title: "Sources",
                  list_path: "/api/private/sources",
                  item_path: "/api/private/sources/{key}",
                  id_field: "key",
                  display_field: "name",
                  allow_edit: false,
                  fields: [{ key: "name", label: "Name", type: "text", required: true }],
                },
              ],
            },
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings/resource-admin"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText("Source A")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("resets resource form state when switching module settings tabs with the same resource key", async () => {
    const auth = mockedUseAuth();
    const settingsPages = ["sources", "destinations"].map((key) => ({
      page_key: key, title: key, path: `/settings/${key}`, settings_tab: true,
      control_surface: {
        kind: "resource_admin",
        resources: [{
          key: "records",
          title: "Records",
          list_path: `/api/private/${key}`,
          id_field: "id",
          fields: [{ key: "name", label: "Name", type: "text" }],
        }],
      },
    }));
    mockedUseAuth.mockReturnValue({ ...auth, session: { ...auth.session!, settings_pages: settingsPages } });

    render(
      <MemoryRouter initialEntries={["/settings/sources"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: "Unsaved source" } });
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Unsaved source");
    fireEvent.click(screen.getByRole("link", { name: "destinations" }));

    await waitFor(() => expect(screen.getByRole("link", { name: "destinations" })).toHaveAttribute("aria-current", "page"));
    expect(screen.queryByRole("textbox", { name: "Name" })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Add" }));
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("");
  });

  it("submits create edit and delete actions for registered resource admin surfaces", async () => {
    mockedFetchJson.mockImplementation(async (path, init) => {
      const requestPath = stringFromUnknownValue(path);
      if (!init && requestPath === "/api/private/sources") {
        return {
          items: [{ key: "source-a", name: "Source A", kind: "external", enabled: true }],
        };
      }
      return { item: {} };
    });
    mockedUseAuth.mockReturnValueOnce({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [
          {
            page_key: "resource_admin",
            title: "Resource Admin",
            path: "/settings/resource-admin",
            settings_tab: true,
            sort_order: 50,
            control_surface: {
              kind: "resource_admin",
              resources: [
                {
                  key: "sources",
                  title: "Sources",
                  list_path: "/api/private/sources",
                  item_path: "/api/private/sources/{key}",
                  collection_key: "items",
                  record_key: "item",
                  id_field: "key",
                  display_field: "name",
                  fields: [
                    { key: "key", label: "Key", type: "text", required: true, create_only: true },
                    { key: "name", label: "Name", type: "text", required: true },
                    { key: "kind", label: "Kind", type: "select", options: ["external"], default: "external" },
                    { key: "enabled", label: "Enabled", type: "checkbox", default: true },
                  ],
                },
              ],
            },
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={["/settings/resource-admin"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText("Source A")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByLabelText(/^Key/)).toHaveAttribute("id", "settings-sources-key-new");
    expect(screen.getByLabelText(/^Key/)).toHaveAttribute("name", "key");
    expect(screen.getByLabelText("Kind")).toHaveAttribute("id", "settings-sources-kind-new");
    expect(screen.getByLabelText("Enabled")).toHaveAttribute("name", "enabled");
    fireEvent.change(screen.getByLabelText(/^Key/), { target: { value: "source-b" } });
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Source B" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/private/sources",
        expect.objectContaining({ method: "POST" }),
      );
    });

    const editAction = screen.getByRole("button", { name: "Edit" });
    fireEvent.click(editAction);
    expect(screen.getByRole("button", { name: "Edit" })).toBe(editAction);
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Source A Updated" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/private/sources/source-a",
        expect.objectContaining({ method: "PUT" }),
      );
    });

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(mockedFetchJson).not.toHaveBeenCalledWith(
      "/api/private/sources/source-a",
      expect.objectContaining({ method: "DELETE" }),
    );
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete record" }),
    );
    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/private/sources/source-a",
        expect.objectContaining({ method: "DELETE" }),
      );
    });
  });

  function renderJsonResource(omitBlankOnUpdate?: boolean) {
    const originalConfig = { nested: { enabled: true }, names: ["alpha", "beta"] };
    const immutableConfig = { schema: "fixed" };
    const state = {
      record: {
        id: "resource-a",
        name: "Resource A",
        config: originalConfig,
        immutable_config: immutableConfig,
      } as Record<string, unknown>,
      reads: 0,
      writes: [] as Record<string, unknown>[],
    };
    mockedFetchJson.mockImplementation(async (path, init) => {
      if (!init && path === "/api/private/json-resources") {
        state.reads += 1;
        return { items: [{ ...state.record }] } as never;
      }
      if (path === "/api/private/json-resources/resource-a" && init?.method === "PUT") {
        if (typeof init.body !== "string") {
          throw new Error("Expected a serialized resource body.");
        }
        const body = JSON.parse(init.body) as Record<string, unknown>;
        state.writes.push(body);
        state.record = { ...state.record, ...body };
        return { item: { ...state.record } } as never;
      }
      throw new Error(`Unexpected resource request: ${String(path)} ${init?.method || "GET"}`);
    });
    mockedUseAuth.mockReturnValue({
      ...mockedUseAuth(),
      session: {
        ...mockedUseAuth().session!,
        settings_pages: [{
          page_key: "json_resource_admin",
          title: "JSON Resources",
          path: "/settings/json-resources",
          settings_tab: true,
          sort_order: 50,
          control_surface: {
            kind: "resource_admin",
            resources: [{
              key: "json_resources",
              title: "JSON Resources",
              list_path: "/api/private/json-resources",
              item_path: "/api/private/json-resources/{id}",
              collection_key: "items",
              record_key: "item",
              id_field: "id",
              display_field: "name",
              fields: [
                { key: "name", label: "Name", type: "text", required: true },
                {
                  key: "config",
                  label: "Configuration",
                  type: "json",
                  ...(omitBlankOnUpdate === undefined ? {} : { omit_blank_on_update: omitBlankOnUpdate }),
                },
                { key: "immutable_config", label: "Immutable configuration", type: "json", create_only: true },
              ],
            }],
          },
        }],
      },
    });
    render(
      <MemoryRouter initialEntries={["/settings/json-resources"]}>
        <Routes>
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );
    return { state, originalConfig, immutableConfig };
  }

  async function editJsonResource() {
    await screen.findByText("Resource A");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    return screen.getByLabelText("Configuration");
  }

  async function saveAndReopenJsonResource(name: string) {
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Record updated.");
    await screen.findByText(name);
    await waitFor(() => expect(screen.getByRole("button", { name: "Edit" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    return screen.getByLabelText("Configuration");
  }

  it.each([undefined, false, true])(
    "preserves stored JSON when only a sibling field changes (omit_blank_on_update=%s)",
    async (omitBlankOnUpdate) => {
      const { state, originalConfig } = renderJsonResource(omitBlankOnUpdate);
      const config = await editJsonResource();
      if (omitBlankOnUpdate) {
        expect(config).toHaveValue("");
      }
      fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Renamed Resource" } });
      const reopened = await saveAndReopenJsonResource("Renamed Resource");

      expect(state.writes).toEqual([
        omitBlankOnUpdate
          ? { name: "Renamed Resource" }
          : { name: "Renamed Resource", config: originalConfig },
      ]);
      expect(state.reads).toBe(2);
      expect(state.record.config).toEqual(originalConfig);
      if (omitBlankOnUpdate) {
        expect(reopened).toHaveValue("");
      } else {
        expect(JSON.parse((reopened as HTMLTextAreaElement).value)).toEqual(originalConfig);
      }
    },
  );

  it.each([false, true])(
    "persists explicitly entered empty JSON and reads it back (omit_blank_on_update=%s)",
    async (omitBlankOnUpdate) => {
      const { state } = renderJsonResource(omitBlankOnUpdate);
      const config = await editJsonResource();
      fireEvent.change(config, { target: { value: "{}" } });
      const reopened = await saveAndReopenJsonResource("Resource A");

      expect(state.writes).toEqual([{ name: "Resource A", config: {} }]);
      expect(state.reads).toBe(2);
      expect(state.record.config).toEqual({});
      if (omitBlankOnUpdate) {
        expect(reopened).toHaveValue("");
      } else {
        expect(JSON.parse((reopened as HTMLTextAreaElement).value)).toEqual({});
      }
    },
  );

  it("excludes create-only JSON from update and retains it in the read-back record", async () => {
    const { state, immutableConfig } = renderJsonResource(false);
    const config = await editJsonResource();
    expect(screen.queryByLabelText("Immutable configuration")).not.toBeInTheDocument();
    fireEvent.change(config, { target: { value: '{"changed":true}' } });
    await saveAndReopenJsonResource("Resource A");

    expect(state.writes).toEqual([{ name: "Resource A", config: { changed: true } }]);
    expect(state.writes[0]).not.toHaveProperty("immutable_config");
    expect(state.reads).toBe(2);
    expect(state.record.immutable_config).toEqual(immutableConfig);
    expect(state.record.config).toEqual({ changed: true });
  });

  it("rejects invalid JSON without writing or losing the draft, then saves the corrected value", async () => {
    const { state, originalConfig } = renderJsonResource(false);
    const config = await editJsonResource();
    fireEvent.change(config, { target: { value: "{" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("alert")).not.toBeEmptyDOMElement());
    expect(state.writes).toEqual([]);
    expect(state.reads).toBe(1);
    expect(state.record.config).toEqual(originalConfig);
    expect(config).toHaveValue("{");

    fireEvent.change(config, { target: { value: '{"corrected":true}' } });
    const reopened = await saveAndReopenJsonResource("Resource A");
    expect(state.writes).toEqual([{ name: "Resource A", config: { corrected: true } }]);
    expect(state.reads).toBe(2);
    expect(state.record.config).toEqual({ corrected: true });
    expect(JSON.parse((reopened as HTMLTextAreaElement).value)).toEqual({ corrected: true });
  });
});

describe("RegisteredSettingsResourceAdminPage resource paths", () => {
  const resource = {
    key: "records",
    title: "Module records",
    list_path: "/api/modules/fixture/records",
    item_path: "/api/modules/fixture/records/{id}",
    collection_key: "items",
    id_field: "id",
    display_field: "name",
    fields: [{ key: "name", label: "Name", type: "text", required: true }],
  };

  function renderPage(overrides: Record<string, unknown>) {
    const page = {
      key: "module_records",
      page_key: "module_records",
      label: "Module Records",
      title: "Module Records",
      path: "/modules/records",
      control_surface: { kind: "resource_admin", resources: [{ ...resource, ...overrides }] },
    };
    render(<MemoryRouter><RegisteredSettingsResourceAdminPage page={page} /></MemoryRouter>);
  }

  beforeEach(() => {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue({ items: [] });
  });

  it("loads a resource from its same-origin API path", async () => {
    renderPage({});

    await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith("/api/modules/fixture/records"));
    expect(screen.getByRole("table", { name: "Module records" })).toBeInTheDocument();
  });

  it.each<Record<string, string>>([
    { list_path: "//evil.example/api/records" },
    { list_path: "/private/records" },
    { list_path: "https://evil.example/api/records" },
    { list_path: "/api/../admin/records" },
    { item_path: "//evil.example/api/records/{id}" },
    { item_path: "/private/records/{id}" },
  ])("rejects a resource whose path leaves the same-origin API: %j", (overrides) => {
    renderPage(overrides);

    expect(screen.getByRole("link", { name: "Open Module Records" })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Module records" })).not.toBeInTheDocument();
    expect(mockedFetchJson).not.toHaveBeenCalled();
  });

  it.each([".", "..", "a/b", "a\\b", "a?b", "a#b", "a\u0000b", "a\nb", "a\u007fb", "a\uD800b", "\uDC00"])(
    "refuses to build an item URL from the record id %j",
    async (id) => {
      mockedFetchJson.mockResolvedValue({ items: [{ id, name: "Odd record" }] });
      renderPage({});
      await waitFor(() => expect(screen.getByText("Odd record")).toBeInTheDocument());

      fireEvent.click(screen.getByRole("button", { name: "Edit" }));
      expect(screen.getByRole("alert")).toHaveTextContent("Record ID is missing.");
      fireEvent.click(screen.getByRole("button", { name: "Delete" }));
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      expect(screen.getByRole("alert")).toHaveTextContent("Record ID is missing.");

      // Only the list was read; no request ever addressed an item path.
      expect(mockedFetchJson).toHaveBeenCalledTimes(1);
      expect(mockedFetchJson).toHaveBeenCalledWith("/api/modules/fixture/records");
    },
  );

  it("requires a successful choices lookup before submitting an active choice field", async () => {
    const choicesPath = "/api/modules/fixture/people";
    let rejectChoices: (reason: Error) => void = () => undefined;
    let choices = new Promise<unknown>((_resolve, reject) => { rejectChoices = reject; });
    mockedFetchJson.mockImplementation((path) => path === choicesPath
      ? choices
      : Promise.resolve({ items: [{ id: "r1", name: "Usable record", people: ["u1"] }] }));
    renderPage({ fields: [
      { key: "people", label: "People", type: "multi_choice", options_path: choicesPath },
    ] });

    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByText("Loading field choices…")).toBeVisible();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

    rejectChoices(new Error("Lookup unavailable"));
    await waitFor(() => expect(screen.getByText("Field choices could not be loaded. Select Refresh and try again.")).toBeVisible());
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(mockedFetchJson.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);

    choices = Promise.resolve({ options: [] });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
  });

  it("substitutes a usable record id into the final item path segment", async () => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "a.b c", name: "Usable record" }] });
    renderPage({});
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete record" }),
    );

    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/modules/fixture/records/a.b%20c",
        expect.objectContaining({ method: "DELETE" }),
      );
    });
  });

  const revoke = {
    key: "revoke",
    label: "Revoke sessions",
    method: "POST",
    path_template: "/api/modules/fixture/records/{id}/revoke",
  };

  it("posts a row action to the row's path and shows its success text", async () => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "a b", name: "Usable record" }] });
    renderPage({ row_actions: [{ ...revoke, success_text: "Sessions revoked." }] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());
    // Next to Edit and Delete.
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Revoke sessions" }));

    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/modules/fixture/records/a%20b/revoke",
        expect.objectContaining({ method: "POST" }),
      );
    });
    await waitFor(() => expect(screen.getByText("Sessions revoked.")).toBeInTheDocument());
    // The list is read again after the action.
    expect(mockedFetchJson.mock.calls.filter(([path]) => path === "/api/modules/fixture/records")).toHaveLength(2);
  });

  it("asks before a row action that declares a confirmation and sends nothing on cancel", async () => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "r1", name: "Usable record" }] });
    renderPage({ row_actions: [{ ...revoke, confirm: "Sign this person out everywhere?" }] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Revoke sessions" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Sign this person out everywhere?");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(mockedFetchJson).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Revoke sessions" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Revoke sessions" }));
    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/modules/fixture/records/r1/revoke",
        expect.objectContaining({ method: "POST" }),
      );
    });
    await waitFor(() => expect(screen.getByText("Done.")).toBeInTheDocument());
  });

  it("shows the error of a failed row action", async () => {
    mockedFetchJson.mockImplementation((path) =>
      String(path).endsWith("/revoke") ? Promise.reject(new Error("Not allowed.")) : Promise.resolve({ items: [{ id: "r1", name: "Usable record" }] }),
    );
    renderPage({ row_actions: [revoke] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Revoke sessions" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Not allowed."));
  });

  it.each<Record<string, string>>([
    { path_template: "//evil.example/api/records/{id}/revoke" },
    { path_template: "/private/records/{id}/revoke" },
    { path_template: "/api/modules/fixture/records/revoke" },
    { path_template: "/api/modules/fixture/{a}/{b}" },
    { method: "DELETE" },
    { label: "" },
  ])("leaves out a row action the server would have refused: %j", async (overrides) => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "r1", name: "Usable record" }] });
    renderPage({ row_actions: [{ ...revoke, ...overrides }] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "Revoke sessions" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
  });

  const createAdmin = {
    key: "create_admin",
    label: "Create admin",
    path_template: "/api/modules/fixture/records/{id}/admins",
    dialog_title: "Create record administrator",
    submit_label: "Create",
    fields: [{ key: "email", label: "Email", type: "email", required: true }],
    result_link_key: "setup_link",
    result_link_text: "Send this link to the new administrator. It works once.",
  };

  it("asks for a row action's fields in a dialog and shows the answered link once to copy", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    mockedFetchJson.mockImplementation((path) => String(path).endsWith("/admins")
      ? Promise.resolve({ setup_link: "/reset-password?token=abc" })
      : Promise.resolve({ items: [{ id: "r 1", name: "Usable record" }] }));
    renderPage({ row_actions: [createAdmin] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Create admin" }));
    const dialog = await screen.findByRole("dialog", { name: "Create record administrator" });
    // Nothing is sent without the required email.
    fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Fill in Email.");
    expect(mockedFetchJson).toHaveBeenCalledTimes(1);

    const email = within(dialog).getByLabelText(/Email/);
    expect(email).toHaveAttribute("type", "email");
    fireEvent.change(email, { target: { value: " new@example.com " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/modules/fixture/records/r%201/admins",
        expect.objectContaining({ method: "POST", body: JSON.stringify({ email: "new@example.com" }) }),
      );
    });
    const link = `${globalThis.location.origin}/reset-password?token=abc`;
    await waitFor(() => expect(within(dialog).getByText(link)).toBeInTheDocument());
    expect(dialog).toHaveTextContent("Send this link to the new administrator. It works once.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Copy link" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(link));
    // The list is read again after the action.
    await waitFor(() => expect(mockedFetchJson.mock.calls.filter(([path]) => path === "/api/modules/fixture/records")).toHaveLength(2));

    fireEvent.click(within(dialog).getAllByRole("button", { name: "Close" }).at(-1) as HTMLElement);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.queryByText(link)).not.toBeInTheDocument();
  });

  it("keeps a row action dialog open with the error of a failed request", async () => {
    mockedFetchJson.mockImplementation((path) => String(path).endsWith("/admins")
      ? Promise.reject(new Error("A person with this email already exists"))
      : Promise.resolve({ items: [{ id: "r1", name: "Usable record" }] }));
    renderPage({ row_actions: [createAdmin] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Create admin" }));
    const dialog = await screen.findByRole("dialog", { name: "Create record administrator" });
    fireEvent.change(within(dialog).getByLabelText(/Email/), { target: { value: "taken@example.com" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("A person with this email already exists"));
    expect(within(dialog).getByLabelText(/Email/)).toHaveValue("taken@example.com");
  });

  it.each<[string, unknown]>([
    ["a link of another scheme", "javascript:alert(1)"],
    ["a protocol-relative link", "//evil.example/reset"],
    ["no link", undefined],
  ])("shows no link for %s and closes with the success text", async (_name, answered) => {
    mockedFetchJson.mockImplementation((path) => String(path).endsWith("/admins")
      ? Promise.resolve({ setup_link: answered })
      : Promise.resolve({ items: [{ id: "r1", name: "Usable record" }] }));
    renderPage({ row_actions: [{ ...createAdmin, success_text: "Administrator created." }] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Create admin" }));
    const dialog = await screen.findByRole("dialog", { name: "Create record administrator" });
    fireEvent.change(within(dialog).getByLabelText(/Email/), { target: { value: "new@example.com" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() => expect(screen.getByText("Administrator created.")).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy link" })).not.toBeInTheDocument();
  });

  it.each<Record<string, unknown>>([
    { fields: [{ key: "email", label: "Email", type: "password" }] },
    { fields: [{ key: "Email", label: "Email" }] },
    { fields: "email" },
    { result_link_key: "setup-link" },
  ])("leaves out a row action dialog the server would have refused: %j", async (overrides) => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "r1", name: "Usable record" }] });
    renderPage({ row_actions: [{ ...createAdmin, ...overrides }] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "Create admin" })).not.toBeInTheDocument();
  });

  const formAction = { ...createAdmin, placement: "edit_form", hidden_when: { field: "active", equals: false } };

  it("shows an edit_form action in the edit form of an existing record only", async () => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "r1", name: "Usable record", active: true }] });
    renderPage({ row_actions: [formAction] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    // Not in the row.
    expect(screen.queryByRole("button", { name: "Create admin" })).not.toBeInTheDocument();

    // Not in the Add form.
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByRole("textbox", { name: /Name/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create admin" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const button = screen.getByRole("button", { name: "Create admin" });
    expect(button).toHaveAttribute("type", "button");
  });

  it("opens an edit_form action's dialog and returns to the form with its unsaved values", async () => {
    mockedFetchJson.mockImplementation((path) => String(path).endsWith("/admins")
      ? Promise.resolve({ setup_link: "/reset-password?token=abc" })
      : Promise.resolve({ items: [{ id: "r1", name: "Usable record", active: true }] }));
    renderPage({ row_actions: [formAction] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Name/ }), { target: { value: "Renamed, not saved" } });

    fireEvent.click(screen.getByRole("button", { name: "Create admin" }));
    const dialog = await screen.findByRole("dialog", { name: "Create record administrator" });
    fireEvent.change(within(dialog).getByLabelText(/Email/), { target: { value: "new@example.com" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(mockedFetchJson).toHaveBeenCalledWith(
        "/api/modules/fixture/records/r1/admins",
        expect.objectContaining({ method: "POST", body: JSON.stringify({ email: "new@example.com" }) }),
      );
    });
    const link = `${globalThis.location.origin}/reset-password?token=abc`;
    await waitFor(() => expect(within(dialog).getByText(link)).toBeInTheDocument());

    fireEvent.click(within(dialog).getAllByRole("button", { name: "Close" }).at(-1) as HTMLElement);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("textbox", { name: /Name/ })).toHaveValue("Renamed, not saved");
    expect(screen.getByRole("button", { name: "Create admin" })).toBeInTheDocument();
    expect(mockedFetchJson.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });

  it("hides an edit_form action for a record its hidden_when matches", async () => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "r1", name: "Disabled record", active: false }] });
    renderPage({ row_actions: [formAction] });
    await waitFor(() => expect(screen.getByText("Disabled record")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    expect(screen.getByRole("textbox", { name: /Name/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create admin" })).not.toBeInTheDocument();
  });

  it("hides a row action for a row its hidden_when matches", async () => {
    mockedFetchJson.mockResolvedValue({ items: [
      { id: "r1", name: "Active record", active: true },
      { id: "r2", name: "Disabled record", active: false },
    ] });
    renderPage({ row_actions: [{ ...createAdmin, hidden_when: { field: "active", equals: false } }] });
    await waitFor(() => expect(screen.getByText("Disabled record")).toBeInTheDocument());

    expect(screen.getAllByRole("button", { name: "Create admin" })).toHaveLength(1);
  });

  it.each<Record<string, unknown>>([
    { placement: "toolbar" },
    { hidden_when: { field: "active" } },
    { hidden_when: { field: "is-active", equals: false } },
    { hidden_when: { field: "active", equals: [false] } },
    { hidden_when: "active" },
  ])("leaves out an action whose placement or hidden_when the server would have refused: %j", async (overrides) => {
    mockedFetchJson.mockResolvedValue({ items: [{ id: "r1", name: "Usable record", active: true }] });
    renderPage({ row_actions: [{ ...formAction, placement: "row", ...overrides }] });
    await waitFor(() => expect(screen.getByText("Usable record")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "Create admin" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.queryByRole("button", { name: "Create admin" })).not.toBeInTheDocument();
  });
});

describe("resource_report host renderer dispatch", () => {
  const reportSurface = {
    kind: "resource_report",
    list_path: "/api/modules/acme.journal/journal",
    columns: [{ key: "action", label: "Action", type: "text" }],
    page_size: 25,
    empty_text: "Nothing decided yet.",
  };

  beforeEach(() => {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue({ items: [{ id: "e-1", action: "approve" }], total: 1 });
  });

  it("renders a registered report page read only", async () => {
    const page = {
      key: "acme_journal",
      page_key: "acme_journal",
      label: "Journal",
      title: "Journal",
      path: "/acme/journal",
      control_surface: reportSurface,
    };
    render(<MemoryRouter><RegisteredSettingsResourceAdminPage page={page} /></MemoryRouter>);

    await waitFor(() => expect(screen.getByRole("table", { name: "Journal" })).toHaveTextContent("approve"));
    expect(mockedFetchJson).toHaveBeenCalledWith("/api/modules/acme.journal/journal?limit=25&offset=0");
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open Journal" })).not.toBeInTheDocument();
  });

  it("renders a report settings tab inside the hub", async () => {
    mockedUseAuth.mockReturnValue({
      error: null,
      isAuthenticated: true,
      logout: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
      switchAccount: vi.fn(async () => undefined),
      session: {
        authenticated: true,
        auth_source: "local",
        bootstrap_required: false,
        external_auth_enabled: false,
        local_auth_enabled: true,
        roles: ["admin"],
        user: sessionUser("admin"),
        permissions: { can_read: true, can_mutate: true },
        account_memberships: [],
        i18n: { locale: "en", fallback_locale: "en", supported_locales: [], messages: {} },
        feature_flags: {},
        environment: { edition: "community" },
        settings_pages: [{ page_key: "acme_journal", title: "Journal", path: "/settings/acme-journal", settings_tab: true, sort_order: 1, control_surface: reportSurface }],
        registered_pages: [],
        shell_navigation: {},
      },
      status: "authenticated",
    });
    render(<MemoryRouter initialEntries={["/settings/acme-journal"]}><Routes><Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} /></Routes></MemoryRouter>);

    await waitFor(() => expect(screen.getByRole("table", { name: "Journal" })).toHaveTextContent("approve"));
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
  });

  it("shows the page-unavailable state for a resource_admin page that is not entitled", async () => {
    mockedFetchJson.mockRejectedValue(new HttpError({ status: 403, url: "/api/modules/fixture/records", payload: { code: "feature_not_entitled", message: "Not entitled" } }));
    const page = {
      key: "module_records",
      page_key: "module_records",
      title: "Module Records",
      path: "/modules/records",
      control_surface: {
        kind: "resource_admin",
        resources: [{ key: "records", title: "Module records", list_path: "/api/modules/fixture/records", id_field: "id", fields: [{ key: "name", label: "Name", type: "text" }] }],
      },
    };
    render(<MemoryRouter><RegisteredSettingsResourceAdminPage page={page} /></MemoryRouter>);

    await waitFor(() => expect(screen.getByText("This page is not available.")).toBeInTheDocument());
    expect(screen.queryByRole("table", { name: "Module records" })).not.toBeInTheDocument();
  });
});

describe("SettingsHubPage for someone who does not administer the platform", () => {
  const journal = {
    page_key: "acme_journal",
    title: "Journal",
    path: "/settings/acme-journal",
    settings_tab: true,
    sort_order: 1,
    required_permission: "viewer",
    control_surface: { kind: "resource_report", list_path: "/api/modules/acme/journal", columns: [{ key: "action", label: "Action", type: "text" }] },
  };

  function renderAsOperator(settingsPages: Array<Record<string, unknown>>) {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue({ items: [{ id: "e-1", action: "approve" }], total: 1 });
    mockedUseAuth.mockReturnValue({
      error: null,
      isAuthenticated: true,
      logout: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
      switchAccount: vi.fn(async () => undefined),
      session: {
        authenticated: true,
        auth_source: "local",
        bootstrap_required: false,
        external_auth_enabled: false,
        local_auth_enabled: true,
        roles: ["operator"],
        user: sessionUser("operator"),
        permissions: { can_read: true, can_mutate: true },
        account_memberships: [],
        i18n: { locale: "en", fallback_locale: "en", supported_locales: [], messages: {} },
        feature_flags: {},
        environment: { edition: "community" },
        settings_pages: settingsPages as never,
        registered_pages: [],
        shell_navigation: {},
      },
      status: "authenticated",
    });
    render(<MemoryRouter initialEntries={["/settings/acme-journal"]}><Routes><Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} /></Routes></MemoryRouter>);
  }

  it("shows only the module pages the operator may open, never the built-in tabs", async () => {
    renderAsOperator([
      journal,
      { page_key: "general", title: "General", path: "/settings/general", settings_tab: true, sort_order: 0, required_permission: "view_settings" },
      { page_key: "acme_admin", title: "Admin module", path: "/settings/acme-admin", settings_tab: true, sort_order: 2, required_permission: "admin" },
    ]);

    await waitFor(() => expect(screen.getByRole("table", { name: "Journal" })).toHaveTextContent("approve"));
    const navigation = screen.getByRole("navigation", { name: "Settings areas" });
    expect(within(navigation).getAllByRole("link").map((link) => link.textContent)).toEqual(["Journal"]);
    expect(screen.queryByText("General surface")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Registry dashboard" })).not.toBeInTheDocument();
  });

  it("offers no built-in fallback tabs when the bootstrap lists none for the operator", () => {
    renderAsOperator([]);

    expect(screen.queryByRole("link", { name: "General" })).not.toBeInTheDocument();
    expect(screen.queryByText("General surface")).not.toBeInTheDocument();
  });
});

describe("status_document host renderer dispatch", () => {
  const statusSurface = {
    kind: "status_document",
    status_path: "/api/modules/acme.status/status",
    upload_path: "/api/modules/acme.status/document",
    fields: [{ key: "state", label: "State", type: "badge" }],
    upload_label: "Document text",
  };
  const statusPage = {
    page_key: "acme_status",
    title: "Module status",
    path: "/settings/acme-status",
    settings_tab: true,
    sort_order: 1,
    required_permission: "installation_admin",
    control_surface: statusSurface,
  };

  function mockSession(roles: string[], settingsPages: Array<Record<string, unknown>>) {
    const role = roles.includes("admin") ? "admin" : "operator";
    mockedUseAuth.mockReturnValue({
      error: null,
      isAuthenticated: true,
      logout: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
      switchAccount: vi.fn(async () => undefined),
      session: {
        authenticated: true,
        auth_source: "local",
        bootstrap_required: false,
        external_auth_enabled: false,
        local_auth_enabled: true,
        roles,
        user: sessionUser(role),
        permissions: { can_read: true, can_mutate: true },
        account_memberships: [],
        i18n: { locale: "en", fallback_locale: "en", supported_locales: [], messages: {} },
        feature_flags: {},
        environment: { edition: "community" },
        settings_pages: settingsPages as never,
        registered_pages: [],
        shell_navigation: {},
      },
      status: "authenticated",
    });
  }

  beforeEach(() => {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue({ state: "active" });
  });

  it("renders a registered status page with its upload form", async () => {
    render(<MemoryRouter><RegisteredSettingsResourceAdminPage page={{ key: "acme_status", label: "Module status", ...statusPage }} /></MemoryRouter>);

    await waitFor(() => expect(screen.getByText("active")).toBeInTheDocument());
    expect(mockedFetchJson).toHaveBeenCalledWith("/api/modules/acme.status/status");
    expect(screen.getByLabelText("Document text")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload" })).toBeInTheDocument();
  });

  it("renders an installation-wide status tab for the administrator the bootstrap listed it for", async () => {
    mockSession(["admin"], [statusPage]);
    render(<MemoryRouter initialEntries={["/settings/acme-status"]}><Routes><Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} /></Routes></MemoryRouter>);

    await waitFor(() => expect(screen.getByText("active")).toBeInTheDocument());
    expect(screen.getByRole("link", { name: "Module status" })).toHaveAttribute("aria-current", "page");
  });

  it("keeps an installation-wide status tab from someone who does not administer the platform", () => {
    mockSession(["operator"], [statusPage]);
    render(<MemoryRouter initialEntries={["/settings/acme-status"]}><Routes><Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} /></Routes></MemoryRouter>);

    expect(screen.queryByRole("link", { name: "Module status" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload" })).not.toBeInTheDocument();
    expect(mockedFetchJson).not.toHaveBeenCalledWith("/api/modules/acme.status/status");
  });
});

describe("grouped settings navigation", () => {
  const corePages = [
    { page_key: "general", title: "General", path: "/settings/general", sort_order: 1 },
    { page_key: "security", title: "Security", path: "/settings/security", sort_order: 20 },
    { page_key: "retention", title: "Retention", path: "/settings/retention", sort_order: 40 },
    { page_key: "notifications", title: "Notifications", path: "/settings/notifications", sort_order: 50 },
    { page_key: "email", title: "Email", path: "/settings/email", sort_order: 55 },
    { page_key: "service_accounts", title: "Service Accounts", path: "/settings/service-accounts", sort_order: 60 },
    { page_key: "model_providers", title: "Chat Models", path: "/settings/providers", sort_order: 70 },
    { page_key: "secret_storage", title: "Secret storage", path: "/settings/secret-storage", sort_order: 75 },
  ];
  const modulePages = [
    { page_key: "approval_journal", title: "Approval journal", path: "/settings/approval-journal", sort_order: 910, settings_group: "workflows" },
    { page_key: "approval_approvers", title: "Approval approvers", path: "/settings/approval-approvers", sort_order: 905, settings_group: "workflows" },
    { page_key: "project_access", title: "Project access", path: "/settings/project-access", sort_order: 920, settings_group: "people_access" },
    { page_key: "module_licence", title: "Licence", path: "/settings/licence", sort_order: 940, settings_group: "installation" },
    { page_key: "module_accounts", title: "Accounts", path: "/settings/accounts", sort_order: 930, settings_group: "installation" },
    { page_key: "pilot_accounts", title: "Pilot accounts", path: "/settings/pilot-accounts", sort_order: 935 },
    { page_key: "odd_module", title: "Odd module", path: "/settings/odd-module", sort_order: 950, settings_group: "licensing" },
  ];

  function mockSession(role: "admin" | "operator", settingsPages: Array<Record<string, unknown>>) {
    mockedUseAuth.mockReturnValue({
      error: null,
      isAuthenticated: true,
      logout: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
      switchAccount: vi.fn(async () => undefined),
      session: {
        authenticated: true,
        auth_source: "local",
        bootstrap_required: false,
        external_auth_enabled: false,
        local_auth_enabled: true,
        roles: [role],
        user: sessionUser(role),
        permissions: { can_read: true, can_mutate: true },
        account_memberships: [],
        i18n: { locale: "en", fallback_locale: "en", supported_locales: [], messages: {} },
        feature_flags: {},
        environment: { edition: "community" },
        settings_pages: settingsPages.map((page) => ({ settings_tab: true, ...page })) as never,
        registered_pages: [],
        shell_navigation: {},
      },
      status: "authenticated",
    });
  }

  function renderHub(path = "/settings") {
    return render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/settings" element={<SettingsHubPage />} />
          <Route path="/settings/users" element={<div>Users page</div>} />
          <Route path="/settings/:settingsPageKey" element={<SettingsHubPage />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  function navigationGroups() {
    const navigation = screen.getByRole("navigation", { name: "Settings areas" });
    return within(navigation).getAllByRole("group").map((group) => [
      group.getAttribute("aria-labelledby") ? within(group).getByRole("heading").textContent : "",
      within(group).getAllByRole("link").map((link) => link.textContent),
    ]);
  }

  beforeEach(() => {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue({});
  });

  it("lists built-in pages in their groups and module pages after them by sort order", () => {
    mockSession("admin", [...corePages, ...modulePages]);
    renderHub();

    expect(navigationGroups()).toEqual([
      ["General", ["General", "Notifications", "Email"]],
      ["People & access", ["Users", "Security", "Project access"]],
      ["AI", ["Chat Models"]],
      ["Workflows", ["Retention", "Approval approvers", "Approval journal"]],
      ["Data & secrets", ["Secret storage", "Service Accounts"]],
      ["Installation", ["Accounts", "Licence"]],
      ["Other", ["Pilot accounts", "Odd module"]],
    ]);
    expect(screen.getByRole("link", { name: "General" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("General surface")).toBeInTheDocument();
  });

  it("marks the page of the current path and keeps its address", () => {
    mockSession("admin", [...corePages, ...modulePages]);
    renderHub("/settings/approval-journal");

    const current = screen.getByRole("link", { name: "Approval journal" });
    expect(current).toHaveAttribute("aria-current", "page");
    expect(current).toHaveAttribute("href", "/settings/approval-journal");
    expect(screen.getByRole("link", { name: "Chat Models" })).toHaveAttribute("href", "/settings/providers");
    expect(screen.getByRole("link", { name: "General" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("region", { name: "Approval journal" })).toBeInTheDocument();
  });

  it("hides groups without items and the Other heading when every page has a group", () => {
    mockSession("admin", [corePages[0]!, modulePages[0]!]);
    renderHub();

    expect(navigationGroups()).toEqual([
      ["General", ["General"]],
      ["People & access", ["Users"]],
      ["Workflows", ["Approval journal"]],
    ]);
    expect(screen.queryByRole("heading", { name: "Other" })).not.toBeInTheDocument();
  });

  it("offers the Users item only to someone who may manage users, as a link to its page", () => {
    mockSession("admin", corePages);
    const { unmount } = renderHub();

    const users = screen.getByRole("link", { name: "Users" });
    expect(users).toHaveAttribute("href", "/settings/users");
    fireEvent.click(users);
    expect(screen.getByText("Users page")).toBeInTheDocument();
    unmount();

    mockSession("operator", [{ ...modulePages[0]!, required_permission: "operator" }]);
    renderHub("/settings/approval-journal");
    expect(screen.queryByRole("link", { name: "Users" })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { hidden: true, name: "Users" })).not.toBeInTheDocument();
  });

  it("offers the same grouped items in one select for narrow screens", () => {
    mockSession("admin", [...corePages, ...modulePages]);
    renderHub("/settings/security");

    // The stylesheet shows the select only below md; the test reads it regardless.
    const select = screen.getByRole("combobox", { hidden: true, name: "Settings areas" });
    expect(select).toHaveValue("/settings/security");
    const optgroups = within(select).getAllByRole("group", { hidden: true }).map((group) => [
      group.getAttribute("label"),
      within(group).getAllByRole("option", { hidden: true }).map((option) => option.textContent),
    ]);
    expect(optgroups).toEqual(navigationGroups());

    fireEvent.change(select, { target: { value: "/settings/service-accounts" } });
    expect(screen.getByRole("link", { name: "Service Accounts" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("Service accounts surface")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { hidden: true, name: "Settings areas" }), { target: { value: "/settings/users" } });
    expect(screen.getByText("Users page")).toBeInTheDocument();
  });
});
