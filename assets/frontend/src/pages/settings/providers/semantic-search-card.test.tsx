import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { HttpError } from "@/lib/http/errors";
import { SemanticSearchCard } from "@/pages/settings/providers/semantic-search-card";
import { fetchEmbeddingSettings, selectEmbeddingProvider } from "@/pages/settings/shared/api";

vi.mock("@/pages/settings/shared/api", () => ({
  fetchEmbeddingSettings: vi.fn(),
  selectEmbeddingProvider: vi.fn(),
}));

const mockedFetch = vi.mocked(fetchEmbeddingSettings);
const mockedSelect = vi.mocked(selectEmbeddingProvider);

const off = {
  model: "text-embedding-3-small",
  provider_id: "",
  providers: [{ id: "p-1", name: "Company OpenAI" }],
  status: "off" as const,
};

function renderCard() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <SemanticSearchCard />
    </QueryClientProvider>,
  );
}

async function choose(label: string) {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("combobox", { name: "Provider" }));
  await user.click(await screen.findByRole("option", { name: label }));
  return user;
}

describe("SemanticSearchCard", () => {
  beforeEach(() => {
    mockedFetch.mockReset().mockResolvedValue(off);
    mockedSelect.mockReset();
  });

  it("turns semantic search on with the chosen provider", async () => {
    mockedSelect.mockResolvedValue({ ...off, provider_id: "p-1", status: "ready" });
    renderCard();

    const user = await choose("Company OpenAI");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(mockedSelect).toHaveBeenCalledWith("p-1"));
    await waitFor(() => expect(screen.getByText(/Semantic search is on\./)).toBeInTheDocument());
    expect(screen.getByText("On")).toBeInTheDocument();
  });

  it("turns it off with an empty provider", async () => {
    mockedFetch.mockResolvedValue({ ...off, provider_id: "p-1", status: "ready" });
    mockedSelect.mockResolvedValue(off);
    renderCard();

    const user = await choose("Off");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(mockedSelect).toHaveBeenCalledWith(""));
    await waitFor(() => expect(screen.getByText("Semantic search is off.")).toBeInTheDocument());
  });

  it("explains what to add when there is no OpenAI provider", async () => {
    mockedFetch.mockResolvedValue({ ...off, providers: [] });
    renderCard();

    await waitFor(() => expect(screen.getByText(/a ChatGPT subscription does not replace it/)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("shows a saved provider that stopped working", async () => {
    mockedFetch.mockResolvedValue({ ...off, provider_id: "gone", status: "unavailable" });
    renderCard();

    await waitFor(() => expect(screen.getByText("Not working")).toBeInTheDocument());
    expect(screen.getByText(/its verification expired/)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Provider" })).toHaveTextContent("Current provider (unavailable)");
  });

  it("shows the reason when the key is rejected and keeps the choice", async () => {
    mockedSelect.mockRejectedValue(new HttpError({ payload: { code: "authentication_error" }, status: 422, url: "/api/model-providers/embedding" }));
    renderCard();

    const user = await choose("Company OpenAI");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.getByText(/The provider rejected the API key/)).toBeInTheDocument());
    expect(screen.getByRole("combobox", { name: "Provider" })).toHaveTextContent("Company OpenAI");
  });
});
