import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { HttpError } from "@/lib/http/errors";
import { blobBytes, readStoredZip } from "@/test/zip-helpers";
import { fetchProjectsList } from "@/pages/projects/list/api";
import { AiAgentsSection } from "@/pages/settings/account/ai-agents";
import {
  fetchAgentAccessSetup,
  fetchAgentAccessToken,
  fetchAgentConnections,
  fetchPersonalTokensCollection,
  issueAgentAccessToken,
  revokePersonalToken,
} from "@/pages/settings/shared/api";
import type {
  AgentAccessIssueResult,
  AgentAccessSetup,
  AgentClientPackage,
  AgentConnection,
  AgentSetupStep,
} from "@/pages/settings/shared/types";

vi.mock("@/pages/settings/shared/api", () => ({
  fetchAgentAccessSetup: vi.fn(),
  fetchAgentAccessToken: vi.fn(),
  fetchAgentConnections: vi.fn(),
  fetchPersonalTokensCollection: vi.fn(),
  issueAgentAccessToken: vi.fn(),
  revokePersonalToken: vi.fn(),
}));
vi.mock("@/pages/projects/list/api", () => ({ fetchProjectsList: vi.fn() }));

const mockedSetup = vi.mocked(fetchAgentAccessSetup);
const mockedConnections = vi.mocked(fetchAgentConnections);
const mockedIssue = vi.mocked(issueAgentAccessToken);
const mockedToken = vi.mocked(fetchAgentAccessToken);
const mockedTokens = vi.mocked(fetchPersonalTokensCollection);
const mockedRevoke = vi.mocked(revokePersonalToken);
const mockedProjects = vi.mocked(fetchProjectsList);

const MCP = "https://fs.example.com/mcp";
const SECRET = "fs_pat_secret_value"; // pragma: allowlist secret
const TOKEN_TITLE = "Copy the token";

function step(overrides: Partial<AgentSetupStep>): AgentSetupStep {
  return {
    id: "s",
    kind: "value",
    title_key: "react.agent_access.test_step",
    title: "A step",
    description_key: "",
    description: "",
    values: {},
    content: "",
    uses_token: false,
    uses_mcp_url: false,
    file_name: "",
    archive_layout: "",
    manifest_dir: "",
    url: "",
    ...overrides,
  };
}

const download = step({ id: "download_package", kind: "link", title: "Download the package", url: "https://github.com/x/releases/tag/v0.9.6" });

function operator(overrides: Partial<AgentClientPackage> = {}, mcpUrl = MCP): AgentClientPackage {
  const servers = JSON.stringify({ mcpServers: { "flow-steward": { type: "http", url: mcpUrl } } });
  return {
    package_id: "flow-steward-operator",
    offered: true,
    available: true,
    auth: "personal_token",
    verified: true,
    message_key: "",
    message: "",
    steps: [
      step({ id: "download_plugin", kind: "package", archive_layout: "claude_marketplace", file_name: "flow-steward-operator-claude-code.zip", title: "Download your plugin", content: servers, uses_mcp_url: true }),
      step({ id: "install_plugin", kind: "command", title: "Install it", content: "claude plugin install flow-steward-operator@flow-steward-operator", hint_key: "react.agent_access.test_hint", hint: "To install a newer download, first run `claude plugin marketplace remove flow-steward-operator`." }),
      step({ id: "configure_plugin_token", title: TOKEN_TITLE, content: "{token}", uses_token: true }),
    ],
    ...overrides,
  };
}

const developer: AgentClientPackage = {
  package_id: "flow-steward-developer",
  offered: true,
  available: true,
  auth: "none",
  verified: false,
  message_key: "",
  message: "",
  steps: [download],
};

function setupPayload(overrides: Partial<AgentAccessSetup> = {}, mcpUrl = MCP): AgentAccessSetup {
  return {
    mcp_url: mcpUrl,
    mcp_blocker: "",
    cloud_readiness: { ready: false, blockers: ["public_https_required"] },
    core_version: "0.9.6",
    packages: [
      { id: "flow-steward-operator", display_name: "Flow Steward Operator", short_description: "", version: "1.0.0", needs_mcp: true, description_key: "react.agent_access.package_operator_description", description: "Operator package" },
      { id: "flow-steward-developer", display_name: "Flow Steward Developer", short_description: "", version: "1.0.0", needs_mcp: false, description_key: "react.agent_access.package_developer_description", description: "Developer package" },
    ],
    presets: [
      { id: "operational", scopes: ["projects.read", "jobs.read"], available: true, reason: "", subset_of_preset: false },
      { id: "full_authoring", scopes: ["admin:all"], available: false, reason: "exceeds_authority", subset_of_preset: false },
    ],
    expiry_days_options: [7, 30, 90],
    expiry_dates: { "7": "2026-11-07T12:00:00Z", "30": "2026-11-30T12:00:00Z", "90": "2027-01-29T12:00:00Z" },
    default_expiry_days: 30,
    // The admin's view: the advanced options exist, folded away.
    role_access: { preset: "my_role", scopes: ["admin:all"], expiry_days: 90, advanced_options: true },
    first_request: step({ id: "first_request", title: "Make the first request", content: "List my Flow Steward projects and their enabled workflows." }),
    clients: [
      { id: "claude_code", label: "Local agent", connection: "local", description_key: "react.agent_access.client_claude_code_description", description: "Terminal", mcp_blockers: [], packages: [operator({}, mcpUrl), developer] },
      {
        id: "chatgpt",
        label: "ChatGPT",
        connection: "cloud",
        description_key: "react.agent_access.client_chatgpt_description",
        description: "Chat",
        mcp_blockers: ["public_https_required"],
        packages: [operator({ auth: "oauth", verified: false, steps: [step({ id: "custom_connector", title: "Add Flow Steward as a custom MCP connector", content: MCP, uses_mcp_url: true })] }), { ...developer, available: false, message_key: "react.agent_access.reason_listing_not_published", message: "Not published", steps: [] }],
      },
    ],
    ...overrides,
  };
}

// Relative to now: a fixed date turns the issued token into "Expired" once it passes.
const TOKEN_EXPIRES_AT = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString();

function created(overrides: Partial<AgentAccessIssueResult> = {}): AgentAccessIssueResult {
  return {
    status: "created",
    token: { id: "tok-1", label: "AI agent · Local agent", scopes: ["projects.read"] },
    secret: SECRET,
    secret_already_shown: false,
    ...overrides,
  };
}

function renderSection() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={queryClient}><AiAgentsSection /></QueryClientProvider>);
}

function clickContinue() {
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
}

/** Step 1 → client, step 2 → its preselected package, then the access step. */
async function chooseClient(name: RegExp) {
  fireEvent.click(await screen.findByRole("radio", { name }));
  clickContinue();
  await screen.findByRole("radio", { name: /Flow Steward Operator/ });
}

/** An admin on the access step, with the advanced options opened. */
async function chooseLocalOperator() {
  renderSection();
  await chooseClient(/Local agent/);
  clickContinue();
  await screen.findByRole("button", { name: "Create token" });
  fireEvent.click(screen.getByRole("button", { name: "Advanced options" }));
}

/** An operator's or a viewer's setup: the server says they choose nothing. */
function roleSetup(): AgentAccessSetup {
  return setupPayload({ role_access: { preset: "my_role", scopes: ["read:*", "registry.read", "command:*"], expiry_days: 90, advanced_options: false } });
}

async function createLocalToken() {
  mockedIssue.mockResolvedValue(created());
  await chooseLocalOperator();
  fireEvent.click(screen.getByRole("button", { name: "Create token" }));
  return screen.findByLabelText(TOKEN_TITLE);
}

function currentStep() {
  return document.querySelector("[aria-current='step']") as HTMLElement;
}

describe("AiAgentsSection", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedSetup.mockResolvedValue(setupPayload());
    mockedConnections.mockResolvedValue({ connections: [], reminder_days: 7 });
    mockedProjects.mockResolvedValue({ projects: [{ id: "p-1", name: "Shop" }] } as never);
    mockedToken.mockResolvedValue({ token: { id: "tok-1", label: "AI agent · Local agent", scopes: ["projects.read"], last_used_at: null, expires_at: TOKEN_EXPIRES_AT, allowed_project_ids: [] } });
    mockedTokens.mockResolvedValue({ tokens: [], total: 0, page: 1, per_page: 25, total_pages: 1 } as never);
  });

  it("groups the clients the server describes and opens one step at a time", async () => {
    renderSection();
    await waitFor(() => expect(screen.getByRole("group", { name: "On your computer" })).toHaveTextContent("Local agent"));
    expect(screen.getByRole("group", { name: "In the cloud" })).toHaveTextContent("ChatGPT");
    expect(within(currentStep()).getByRole("heading", { name: "Step 1. AI client" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Step 4. Set up the client" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /Flow Steward Operator/ })).not.toBeInTheDocument();
  });

  it("says why Continue does not move on without a client", async () => {
    renderSection();
    await screen.findByRole("radio", { name: /Local agent/ });
    clickContinue();
    expect(screen.getByRole("alert")).toHaveTextContent("Choose a client to continue.");
    fireEvent.click(screen.getByRole("radio", { name: /Local agent/ }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    clickContinue();
    expect(within(currentStep()).getByRole("heading", { name: "Step 2. Package" })).toBeInTheDocument();
    expect(screen.getByText("Local agent · On your computer")).toBeInTheDocument();
  });

  it("shows only the presets the role allows, with their scopes, and no setup before the token", async () => {
    await chooseLocalOperator();
    expect(screen.getByText("Flow Steward Operator")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Monitor and run workflows/ })).toBeChecked();
    expect(screen.queryByRole("radio", { name: /Full authoring/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/more than your role allows/)).not.toBeInTheDocument();
    expect(screen.getByText("jobs.read")).toBeInTheDocument();
    expect(screen.getByText(/agents and skills belong to the whole account/)).toBeInTheDocument();
    expect(screen.getByText(/^The token expires on /)).toBeInTheDocument();
    expect(screen.queryByLabelText(TOKEN_TITLE)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Download flow-steward-operator-claude-code/ })).not.toBeInTheDocument();
  });

  it("describes admin:all once, next to its choice", async () => {
    mockedSetup.mockResolvedValue(setupPayload({ presets: [
      { id: "operational", scopes: ["projects.read"], available: true, reason: "", subset_of_preset: false },
      { id: "full_authoring", scopes: ["admin:all"], available: true, reason: "", subset_of_preset: false },
    ] }));
    await chooseLocalOperator();
    fireEvent.click(screen.getByRole("radio", { name: /Full authoring/ }));
    expect(screen.getAllByText(/admin:all is full access/)).toHaveLength(1);
  });

  it("sends one request for a double click and fills the token in once", async () => {
    let resolve: (value: AgentAccessIssueResult) => void = () => undefined;
    mockedIssue.mockImplementation(() => new Promise((done) => { resolve = done; }));
    await chooseLocalOperator();
    const button = screen.getByRole("button", { name: "Create token" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(mockedIssue).toHaveBeenCalledTimes(1);
    expect(button).toHaveAttribute("aria-busy", "true");
    resolve(created());
    await waitFor(() => expect(screen.getByLabelText(TOKEN_TITLE)).toHaveTextContent(SECRET));
    const [key, request] = mockedIssue.mock.calls[0];
    expect(key).toMatch(/^[\w-]{16,}$/);
    expect(request).toEqual({ client_id: "claude_code", package_id: "flow-steward-operator", preset: "operational", expiry_days: 30, project_ids: [] });
    expect(within(currentStep()).getByRole("heading", { name: "Step 4. Set up Local agent" })).toBeInTheDocument();
    expect(screen.getByText("Your token is already in this setup")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("No request yet")).toBeInTheDocument());
    // The access summary arrives with the refreshed token list, after the request status.
    await waitFor(() => expect(screen.getByText("Active")).toBeInTheDocument());
    expect(screen.getByText(/^Monitor and run workflows · All projects · Expires /)).toBeInTheDocument();
    expect(screen.getByText("The plugin includes this installation's MCP address. Enter the token in Claude when prompted.")).toBeInTheDocument();
  });

  it("puts the update command of a hint in code under its block", async () => {
    await createLocalToken();
    expect(screen.getByText("claude plugin marketplace remove flow-steward-operator").tagName).toBe("CODE");
  });

  it.each([MCP, `${MCP}?label={token}`])("downloads the plugin for %s without embedding the issued token", async (mcpUrl) => {
    mockedSetup.mockResolvedValue(setupPayload({}, mcpUrl));
    mockedIssue.mockResolvedValue(created());
    const blobs: Blob[] = [];
    const original = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
    URL.createObjectURL = vi.fn((blob: Blob) => { blobs.push(blob); return "blob:plugin"; });
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    try {
      await chooseLocalOperator();
      fireEvent.click(screen.getByRole("button", { name: "Create token" }));
      const downloadButton = await screen.findByRole("button", { name: "Download flow-steward-operator-claude-code.zip" });
      await waitFor(() => expect(downloadButton).toBeEnabled());
      fireEvent.click(downloadButton);
      await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
      await waitFor(() => expect(screen.getByText("Downloaded flow-steward-operator-claude-code.zip.")).toBeInTheDocument());
      const files = readStoredZip(await blobBytes(blobs[0]));
      const manifest = JSON.parse(files.get("flow-steward-operator/.claude-plugin/plugin.json") || "{}");
      expect(manifest.mcpServers["flow-steward"]).toEqual({ type: "http", url: mcpUrl, headers: { Authorization: "Bearer ${user_config.mcp_token}" } });
      expect(manifest.userConfig).toEqual({ mcp_token: expect.objectContaining({ required: true, sensitive: true }) });
      expect([...files.values()].join("\n")).not.toContain(SECRET);
      expect(screen.getByLabelText(TOKEN_TITLE)).toHaveTextContent(SECRET);
    } finally {
      click.mockRestore();
      URL.createObjectURL = original.create;
      URL.revokeObjectURL = original.revoke;
    }
  });

  it("copies in the button itself: Copied for a moment, then Copy again", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    try {
      await createLocalToken();
      const block = screen.getByRole("group", { name: TOKEN_TITLE });
      fireEvent.click(within(block).getByRole("button", { name: "Copy" }));
      await waitFor(() => expect(within(block).getByRole("button", { name: "Copied" })).toBeInTheDocument());
      expect(writeText).toHaveBeenCalledWith(SECRET);
      expect(screen.queryByText("Copied.")).not.toBeInTheDocument();
      await waitFor(() => expect(within(block).getByRole("button", { name: "Copy" })).toBeInTheDocument());
    } finally {
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
    }
  });

  it("keeps Copy and says so under the block when the clipboard is not available", async () => {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
    await createLocalToken();
    const block = screen.getByRole("group", { name: TOKEN_TITLE });
    fireEvent.click(within(block).getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(within(block).getByRole("alert")).toHaveTextContent("Couldn't copy. Select the text and copy it manually."));
    expect(within(block).getByRole("button", { name: "Copy" })).toBeInTheDocument();
  });

  it("creates another token on request, reopening the access step", async () => {
    await createLocalToken();
    fireEvent.click(screen.getByRole("button", { name: "Create another token" }));
    expect(within(currentStep()).getByRole("heading", { name: "Step 3. Access" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create token" })).toBeEnabled();
    expect(screen.queryByLabelText(TOKEN_TITLE)).not.toBeInTheDocument();
  });

  it("changing the client keeps the token and the other choices", async () => {
    await createLocalToken();
    fireEvent.click(screen.getByRole("button", { name: "Change AI client" }));
    expect(screen.getByRole("radio", { name: /Local agent/ })).toBeChecked();
    clickContinue();
    expect(screen.getByRole("radio", { name: /Flow Steward Operator/ })).toBeChecked();
    clickContinue();
    expect(within(currentStep()).getByRole("heading", { name: "Step 4. Set up Local agent" })).toBeInTheDocument();
    expect(screen.getByLabelText(TOKEN_TITLE)).toHaveTextContent(SECRET);
    expect(mockedIssue).toHaveBeenCalledTimes(1);
  });

  it("after a lost response asks about the same attempt and never shows the secret again", async () => {
    mockedIssue.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    mockedIssue.mockResolvedValueOnce(created({ status: "replayed", secret: "", secret_already_shown: true }));
    mockedTokens.mockResolvedValue({ tokens: [{ id: "tok-1", label: "AI agent · Local agent", created_at: "2026-10-31T12:00:00Z", scopes: [], allowed_project_ids: [], allowed_workflow_ids: [] }], total: 1, page: 1, per_page: 25, total_pages: 1 } as never);
    await chooseLocalOperator();
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await waitFor(() => expect(screen.getByText("We could not confirm whether the token was created")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText(/AI agent · Local agent/)).toBeInTheDocument());
    expect(screen.getByRole("radio", { name: /Monitor and run workflows/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(screen.getByText("This token already exists; its secret was shown once")).toBeInTheDocument());
    expect(mockedIssue).toHaveBeenCalledTimes(2);
    expect(mockedIssue.mock.calls[1][0]).toBe(mockedIssue.mock.calls[0][0]);
    expect(mockedIssue.mock.calls[1][1]).toEqual(mockedIssue.mock.calls[0][1]);
    expect(screen.getByLabelText(TOKEN_TITLE)).toHaveTextContent("<your personal token>");
  });

  it("a refusal creates nothing, and the next click is a new attempt", async () => {
    mockedIssue.mockRejectedValueOnce(new HttpError({ status: 403, url: "/api/auth/agent-access/tokens", payload: { error: "exceeds_authority" } }));
    mockedIssue.mockResolvedValueOnce(created());
    await chooseLocalOperator();
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await waitFor(() => expect(screen.getByText("This access is more than your own role allows.")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await waitFor(() => expect(mockedIssue).toHaveBeenCalledTimes(2));
    expect(mockedIssue.mock.calls[1][0]).not.toBe(mockedIssue.mock.calls[0][0]);
  });

  it("revokes the token in place from the access step", async () => {
    mockedRevoke.mockResolvedValue({});
    await createLocalToken();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    const confirm = screen.getByRole("group", { name: "Revoke “AI agent · Local agent”?" });
    mockedToken.mockResolvedValue({ token: { id: "tok-1", label: "AI agent · Local agent", scopes: [], revoked: true, last_used_at: "2026-10-31T12:05:00Z" } });
    fireEvent.click(within(confirm).getByRole("button", { name: "Revoke token" }));
    await waitFor(() => expect(mockedRevoke).toHaveBeenCalledWith("tok-1"));
    await waitFor(() => expect(screen.getByText("Revoked")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Revoke" })).not.toBeInTheDocument();
    expect(screen.getByText(/Access used/)).toBeInTheDocument();
    expect(screen.getByLabelText(TOKEN_TITLE)).toHaveTextContent("<your personal token>");
    expect(screen.getByText("This setup has no token")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Create another token" })[1]);
    expect(within(currentStep()).getByRole("heading", { name: "Step 3. Access" })).toBeInTheDocument();
  });

  it("asks a cloud client for access in Flow Steward, not for a token", async () => {
    mockedSetup.mockResolvedValue(setupPayload({ clients: [setupPayload().clients[0], { ...setupPayload().clients[1], mcp_blockers: [] }] }));
    renderSection();
    await chooseClient(/ChatGPT/);
    clickContinue();
    expect(screen.getByText("ChatGPT connects through OAuth: you choose access in Flow Steward when you connect.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Personal tokens › Connected AI apps" })).toHaveAttribute("href", "/settings/account?tab=tokens");
    expect(screen.queryByRole("button", { name: "Create token" })).not.toBeInTheDocument();
    clickContinue();
    expect(screen.getByLabelText("Add Flow Steward as a custom MCP connector")).toHaveTextContent(MCP);
    expect(screen.getByLabelText("Make the first request")).toHaveTextContent("List my Flow Steward projects");
    expect(screen.getByText(/appears under Personal tokens → Connected AI apps/)).toBeInTheDocument();
  });

  it("shows a cloud client's blocker instead of an address or a token", async () => {
    renderSection();
    await chooseClient(/ChatGPT/);
    // A package this client cannot use is not offered as a choice at all.
    expect(screen.queryByRole("radio", { name: /Flow Steward Developer/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Not published")).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Flow Steward Operator/ })).toBeChecked();
    clickContinue();
    await waitFor(() => expect(screen.getByText("A public HTTPS address is required")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Create token" })).not.toBeInTheDocument();
    clickContinue();
    expect(screen.queryByText("Add Flow Steward as a custom MCP connector")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Make the first request")).not.toBeInTheDocument();
  });

  it("names a missing public address as the blocker for a local client", async () => {
    mockedSetup.mockResolvedValue(setupPayload({
      mcp_url: "",
      mcp_blocker: "public_address_missing",
      clients: [{ ...setupPayload().clients[0], mcp_blockers: ["public_address_missing"] }],
    }));
    await chooseLocalOperator();
    expect(screen.getByText("This installation has no public address")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create token" })).toBeDisabled();
    expect(screen.queryByLabelText(TOKEN_TITLE)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Download flow-steward-operator-claude-code/ })).not.toBeInTheDocument();
  });

  it("Developer needs no token: access and the first request are not needed", async () => {
    renderSection();
    await chooseClient(/Local agent/);
    fireEvent.click(screen.getByRole("radio", { name: /Flow Steward Developer/ }));
    clickContinue();
    expect(screen.queryByRole("button", { name: "Create token" })).not.toBeInTheDocument();
    expect(screen.getAllByText("Not needed: the Developer package does not connect to this installation.")).toHaveLength(2);
    expect(within(currentStep()).getByText("This package does not connect to this installation, so no token is needed.")).toBeInTheDocument();
    expect(within(currentStep()).getByRole("link", { name: "Open the release" })).toBeInTheDocument();
    expect(mockedIssue).not.toHaveBeenCalled();
  });
  describe("ADR 0076: an operator or a viewer connects as their role", () => {
    it("offers one button and no access, scope, project or expiry choice", async () => {
      mockedSetup.mockResolvedValue(roleSetup());
      renderSection();
      await chooseClient(/Local agent/);
      clickContinue();
      await waitFor(() => expect(screen.getByText("Local agent gets the same access as you. It can never do more than you can.")).toBeInTheDocument());
      expect(screen.getByText("Works for 90 days; you can connect again anytime.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Connect" })).toBeEnabled();
      expect(screen.queryByRole("radio", { name: /Monitor and run workflows/ })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Advanced options" })).not.toBeInTheDocument();
      expect(screen.queryByText("Expiration")).not.toBeInTheDocument();
      expect(screen.queryByText("Projects")).not.toBeInTheDocument();
      expect(screen.queryByText("read:*")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Create token" })).not.toBeInTheDocument();
      expect(mockedProjects).not.toHaveBeenCalled();
    });

    it("sends only the client and the package, then shows the address, Copy and one instruction", async () => {
      mockedSetup.mockResolvedValue(roleSetup());
      mockedIssue.mockResolvedValue(created());
      renderSection();
      await chooseClient(/Local agent/);
      clickContinue();
      fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
      const address = await screen.findByRole("group", { name: "Address" });
      expect(mockedIssue).toHaveBeenCalledTimes(1);
      expect(mockedIssue.mock.calls[0][1]).toEqual({ client_id: "claude_code", package_id: "flow-steward-operator" });
      expect(address).toHaveTextContent(MCP);
      expect(within(address).getByRole("button", { name: "Copy" })).toBeInTheDocument();
      expect(screen.getByText("Add Flow Steward in Local agent with the steps below; the address and your key are already filled in.")).toBeInTheDocument();
      await waitFor(() => expect(screen.getByText(/^Same access as you · All projects · Expires /)).toBeInTheDocument());
      expect(screen.getByRole("button", { name: "Connect again" })).toBeInTheDocument();
    });

    it("says what an operator can do when the server refuses an admin-only option", async () => {
      mockedSetup.mockResolvedValue(roleSetup());
      mockedIssue.mockRejectedValueOnce(new HttpError({ status: 403, url: "/api/auth/agent-access/tokens", payload: { error: "advanced_options_admin_only" } }));
      renderSection();
      await chooseClient(/Local agent/);
      clickContinue();
      fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
      await waitFor(() => expect(screen.getByText("Your agent gets the access of your role; only an admin chooses the access, the expiry and the projects.")).toBeInTheDocument());
    });
  });

  describe("ADR 0076: each connection says when it ends", () => {
    function connection(overrides: Partial<AgentConnection> = {}): AgentConnection {
      return {
        id: "tok-9",
        kind: "personal_token",
        client_id: "claude_code",
        client_label: "Local agent",
        created_at: "2026-08-27T12:00:00Z",
        ends_at: "2026-11-25T12:00:00Z",
        last_used_at: null,
        days_left: 5,
        ending_soon: true,
        renew: "connect_again",
        ...overrides,
      };
    }

    it("lists the connections with their end date and warns about one ending soon", async () => {
      mockedSetup.mockResolvedValue(roleSetup());
      mockedConnections.mockResolvedValue({
        reminder_days: 7,
        connections: [
          connection(),
          connection({ id: "grant-1", kind: "oauth_grant", client_id: "", client_label: "ChatGPT", ends_at: "2027-01-20T12:00:00Z", days_left: 61, ending_soon: false, renew: "reconnect_from_client" }),
        ],
      });
      renderSection();
      const list = await screen.findByRole("region", { name: "Your connections" });
      expect(within(list).getByText("ChatGPT")).toBeInTheDocument();
      expect(within(list).getByText(/^In the cloud · Works until /)).toHaveTextContent("2027");
      expect(within(list).getByText(/^Local agent stops working in 5 days, on /)).toBeInTheDocument();
      // Only the connection ending soon has a warning and an action.
      expect(within(list).getAllByRole("button", { name: "Connect again" })).toHaveLength(1);
    });

    it("tells a cloud client's owner to connect again from the client", async () => {
      mockedConnections.mockResolvedValue({
        reminder_days: 7,
        connections: [connection({ id: "grant-1", kind: "oauth_grant", client_id: "", client_label: "ChatGPT", renew: "reconnect_from_client" })],
      });
      renderSection();
      const list = await screen.findByRole("region", { name: "Your connections" });
      expect(within(list).getByText("To keep it working, connect Flow Steward again from ChatGPT. Flow Steward asks you to allow it once more.")).toBeInTheDocument();
      expect(within(list).queryByRole("button", { name: "Connect again" })).not.toBeInTheDocument();
    });

    it("Connect again issues a fresh token for the same client as the person's role", async () => {
      mockedSetup.mockResolvedValue(roleSetup());
      mockedConnections.mockResolvedValue({ reminder_days: 7, connections: [connection()] });
      mockedIssue.mockResolvedValue(created());
      renderSection();
      const list = await screen.findByRole("region", { name: "Your connections" });
      await screen.findByRole("radio", { name: /Local agent/ });
      fireEvent.click(within(list).getByRole("button", { name: "Connect again" }));
      await waitFor(() => expect(mockedIssue).toHaveBeenCalledTimes(1));
      expect(mockedIssue.mock.calls[0][1]).toEqual({ client_id: "claude_code", package_id: "flow-steward-operator" });
      await waitFor(() => expect(screen.getByLabelText(TOKEN_TITLE)).toBeInTheDocument());
      await waitFor(() => expect(mockedConnections.mock.calls.length).toBeGreaterThan(1));
    });
  });

  it("folds an admin's access, expiry and projects away by default", async () => {
    renderSection();
    await chooseClient(/Local agent/);
    clickContinue();
    const toggle = await screen.findByRole("button", { name: "Advanced options" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("Monitor and run workflows · 30 days · All projects")).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /Monitor and run workflows/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Expiration")).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Hide advanced options" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("radio", { name: /Monitor and run workflows/ })).toBeChecked();
    expect(screen.getByText("Expiration")).toBeInTheDocument();
  });

  it.each(["claude_code", "codex"])("shows the local certificate path in step 4 for %s", async (clientId) => {
    const mcpUrl = "https://localhost:8099/mcp";
    const view = setupPayload({ local_tls_certificate_path: ".ssl/cert.pem" }, mcpUrl);
    view.clients = view.clients.map((client) => client.id === "claude_code" ? { ...client, id: clientId } : client);
    mockedSetup.mockResolvedValue(view);
    await createLocalToken();
    const setup = within(currentStep());
    expect(setup.getByText("Trust this installation’s HTTPS certificate")).toBeVisible();
    expect(setup.getByText(".ssl/cert.pem")).toBeVisible();
    if (clientId === "claude_code") {
      expect(setup.getByText(/NODE_EXTRA_CA_CERTS=/)).toBeVisible();
    } else {
      expect(setup.queryByText(/NODE_EXTRA_CA_CERTS=/)).not.toBeInTheDocument();
    }
  });
});
