import { fetchJson } from "@/lib/http/client";
import { fetchWorkflows } from "@/pages/workflows/shared/api";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));

const mockedFetchJson = vi.mocked(fetchJson);

describe("fetchWorkflows", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
    mockedFetchJson.mockResolvedValue([] as never);
  });

  it("asks for the full list by default", async () => {
    await fetchWorkflows({ enabledOnly: false, search: "" });

    expect(mockedFetchJson).toHaveBeenCalledWith("/api/workflows", { cache: "no-store" });
  });

  it("asks for summary rows when only names and owners are needed", async () => {
    await fetchWorkflows({ enabledOnly: true, search: "invoice", summary: true });

    expect(mockedFetchJson).toHaveBeenCalledWith(
      "/api/workflows?enabled_only=true&search=invoice&view=summary",
      { cache: "no-store" },
    );
  });
});
