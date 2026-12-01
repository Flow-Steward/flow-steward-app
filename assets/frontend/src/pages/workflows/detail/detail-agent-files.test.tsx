import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import type { RunUploadLimits } from "@/lib/auth/AuthProvider";
import { isAgentFileStatePath } from "./detail-agent-file-path";
import { AgentFiles } from "./detail-agent-files";
import { normalizeAvailableWorkflowVariableSuggestions } from "./detail-core";

function renderFiles(limits?: RunUploadLimits) {
  const auth = { session: { run_upload_limits: limits } } as unknown as AuthContextValue;
  return render(<AuthContext.Provider value={auth}><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AgentFiles value="{}" onChange={() => undefined} /></QueryClientProvider></AuthContext.Provider>);
}
function formats(extensions: string[]) {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ text_extensions: extensions, text_encoding: "utf-8", rtf_mode: "source" }), { status: 200, headers: { "content-type": "application/json" } }));
}
afterEach(() => vi.restoreAllMocks());
it("retains the remaining file control and focus when an earlier row is removed", () => {
  formats([".txt"]);
  function Editor() {
    const [value, setValue] = useState(JSON.stringify({ agent: { file_bindings: [{ name: "first", source: "state.first" }, { name: "second", source: "state.second" }] }, extra: true }));
    return <><AgentFiles value={value} onChange={setValue} /><output aria-label="override">{value}</output></>;
  }
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Editor /></QueryClientProvider>);
  const second = screen.getByRole("textbox", { name: "File label 2" });
  second.focus();
  fireEvent.change(second, { target: { value: "updated" } });
  expect(screen.getByRole("textbox", { name: "File label 2" })).toBe(second);
  fireEvent.click(screen.getByRole("button", { name: "Remove file 1" }));
  expect(screen.getByRole("textbox", { name: "File label 1" })).toBe(second);
  expect(second).toHaveFocus();
  expect(second).toHaveValue("updated");
  expect(JSON.parse(screen.getByLabelText("override").textContent || "{}")).toEqual({ agent: { file_bindings: [{ name: "updated", source: "state.second" }] }, extra: true });
});
it("distinguishes deployment upload limits from the limits for files sent to the model", () => {
  formats([".txt"]);
  renderFiles({ max_file_bytes: 12 * 1024 * 1024, max_total_bytes: 36 * 1024 * 1024, max_files: 3 });
  const files = within(screen.getByRole("region", { name: "Files" }));
  expect(files.getByText(/workflow uploads.*deployment.*policy/i)).toBeVisible();
  expect(files.getByText(/ordinary run uploads.*3 files.*12 MiB per file.*36 MiB total/i)).toBeVisible();
  expect(files.getByText(/sent directly to the model.*5 MiB per file.*10 MiB total/i)).toBeVisible();
});
it("identifies provider-dependent processing and the UTF-8 fallback without requesting a format list", () => {
  formats([".txt"]);
  renderFiles();
  const files = within(screen.getByRole("region", { name: "Files" }));
  expect(files.getByText(/selected provider.*process.*file/i)).toBeVisible();
  expect(files.getByText(/UTF-8 files.*read.*pages/i)).toBeVisible();
  expect(files.queryByText(/ordinary run uploads.*MiB/i)).not.toBeInTheDocument();
  expect(globalThis.fetch).not.toHaveBeenCalled();
});
it("offers only file-typed state paths, including nested file members", () => {
  const suggestions = normalizeAvailableWorkflowVariableSuggestions({ prior_outputs: [
    { name: "text", type: "string", step_id: "producer" },
    { name: "document", type: "artifact_handle", step_id: "producer" },
    { name: "result", type: "object", step_id: "producer" },
  ] }, undefined, { producerMembers: { "producer:result": [{ name: "file", type: "artifact_handle" }] } });
  vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("offline"));
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AgentFiles value={'{"agent":{"file_bindings":[{"name":"input","source":""}]}}'} onChange={() => undefined} suggestions={suggestions} renderVariableInput={({ accept }) => <output aria-label="accepted">{suggestions.flatMap((group) => group.options).filter((option) => accept(option.value)).map((option) => option.value).sort().join(",")}</output>} /></QueryClientProvider>);
  expect(screen.getByLabelText("accepted")).toHaveTextContent("state.document,state.result.file");
});
it("accepts Unicode decimal array indices but rejects other numeric characters", () => {
  expect(isAgentFileStatePath("state.rows[١]")).toBe(true);
  expect(isAgentFileStatePath("state.rows[²]")).toBe(false);
});
