import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";

import { fetchJobApproval } from "./api";
import type * as ApiModule from "./api";
import { ApprovalOnlyPanel } from "./approval-only-panel";

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  fetchJobApproval: vi.fn(),
  submitApprovalDecision: vi.fn(),
}));

const mockedFetchJobApproval = vi.mocked(fetchJobApproval);

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ApprovalOnlyPanel jobId="job-1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("ApprovalOnlyPanel", () => {
  beforeEach(() => mockedFetchJobApproval.mockReset());

  it("shows the approval alone to an approver who may decide it", async () => {
    mockedFetchJobApproval.mockResolvedValue({
      job_id: "job-1",
      thread_id: "t-1",
      approval_id: "a-1",
      task_summary: "Pay invoice 42",
      allowed_actions: ["approve", "reject"],
      payload: { step_id: "sign" },
      can_decide: true,
    } as never);

    renderPanel();

    await waitFor(() => expect(screen.getByRole("heading", { name: "Pay invoice 42" })).toBeInTheDocument());
    expect(screen.getByText("You decide this approval. The run and its workflow are not shown to you.")).toBeInTheDocument();
  });

  it("shows nothing when the gate cannot be read or may not be decided", async () => {
    mockedFetchJobApproval.mockResolvedValue({ job_id: "job-1", can_decide: false, payload: {} } as never);

    const { container } = renderPanel();

    await waitFor(() => {
      expect(mockedFetchJobApproval).toHaveBeenCalled();
      expect(container).toBeEmptyDOMElement();
    });
  });
});
