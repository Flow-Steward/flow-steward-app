import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import {
  approveDatasetQueryVersion,
  fetchDatasetQueryVersions,
  previewDatasetQueryTemplate,
  type DatasetQueryTemplate,
  type DatasetQueryVersion,
} from "@/pages/registry/datasets/api";

import { QueryVersionsDialog } from "./query-versions-dialog";

const permission = vi.hoisted(() => ({ approve: true }));

vi.mock("@/lib/auth/permissions", () => ({ useHasPermission: () => permission.approve }));
vi.mock("@/pages/registry/datasets/api", () => ({
  approveDatasetQueryVersion: vi.fn(),
  fetchDatasetQueryVersions: vi.fn(),
  previewDatasetQueryTemplate: vi.fn(),
}));

const query: DatasetQueryTemplate = {
  query_template_id: "arrivals",
  dataset_id: "tourism",
  display_name: "Arrivals",
  query_language: "sql",
  enabled: true,
  version: 2,
};

function version(number: number, values: Partial<DatasetQueryVersion> = {}): DatasetQueryVersion {
  return {
    version: number,
    query_language: "sql",
    query_definition_jsonb: { sql: `SELECT ${number}` },
    params_schema_jsonb: {},
    output_schema_jsonb: {},
    explanation_jsonb: { measure: "Every tourist once per arrival" },
    knowledge_cards: [],
    needs_check: false,
    created_by: "assistant",
    approved: false,
    ...values,
  };
}

function open(versions: DatasetQueryVersion[]) {
  vi.mocked(fetchDatasetQueryVersions).mockResolvedValue(versions);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <QueryVersionsDialog
          datasetId="tourism" onClose={vi.fn()} projectOptions={[]} query={query} requiresProject={false}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("QueryVersionsDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    permission.approve = true;
    vi.mocked(approveDatasetQueryVersion).mockResolvedValue({});
    vi.mocked(previewDatasetQueryTemplate).mockResolvedValue({
      ok: true,
      result: { rows: [{ country: "Italy", arrivals: 2 }], row_count: 1, complete: true },
    });
  });

  it("approves only after the administrator has seen the SQL and the trial result", async () => {
    const user = userEvent.setup();
    const shown: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element) { shown.push(this); };
    open([version(2), version(1, { approved: true })]);

    const approve = await screen.findByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    expect(screen.getByText("SELECT 2")).toBeVisible();
    expect(screen.getByText("Every tourist once per arrival")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Try it" }));
    await waitFor(() => expect(screen.getByRole("cell", { name: "Italy" })).toBeVisible());
    expect(screen.getByText("Rows in total: 1.")).toBeVisible();
    expect(shown).toContain(screen.getByTestId("query-version-trial"));
    expect(previewDatasetQueryTemplate).toHaveBeenCalledWith("arrivals", {}, 100, undefined, 2);
    await user.click(approve);

    await waitFor(() => expect(approveDatasetQueryVersion).toHaveBeenCalledWith("arrivals", 2));
  });

  it("starts the trial with today's dates and takes no type cast for a parameter", async () => {
    open([version(2, {
      query_definition_jsonb: { sql: "SELECT 1 FROM t WHERE day >= :from_date::date AND day < now()::timestamp" },
      params_schema_jsonb: { properties: { from_date: { type: "string", format: "date" } } },
    })]);

    const values = await screen.findByRole("textbox", { name: "Values for the trial" });
    expect(JSON.parse((values as HTMLTextAreaElement).value)).toEqual({
      from_date: new Date().toISOString().slice(0, 10),
    });
  });

  it("does not approve after a failed trial and says why", async () => {
    const user = userEvent.setup();
    vi.mocked(previewDatasetQueryTemplate).mockResolvedValue({
      ok: false, errors: [{ code: "connection_failed", message: "The database is unavailable" }],
    });
    open([version(2)]);

    await user.click(await screen.findByRole("button", { name: "Try it" }));

    await waitFor(() => expect(screen.getByText("The database is unavailable")).toBeVisible());
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("asks to check an approved query whose definition changed", async () => {
    open([version(2, {
      approved: true,
      needs_check: true,
      knowledge_cards: [{ base_id: "b", card_id: "c", title: "Arrival", status: "changed", path: "/knowledge/c" }],
    })]);

    await waitFor(() => expect(screen.getByText("Check this: a definition it relies on has changed")).toBeVisible());
    expect(screen.getByRole("link", { name: "Arrival" })).toHaveAttribute("href", "/knowledge/c");
    expect(screen.getByRole("button", { name: "Still right" })).toBeDisabled();
  });

  it("offers no approval without the right", async () => {
    permission.approve = false;
    open([version(2)]);

    await waitFor(() => expect(screen.getByText("An administrator tries and approves this version.")).toBeVisible());
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
  });
});
