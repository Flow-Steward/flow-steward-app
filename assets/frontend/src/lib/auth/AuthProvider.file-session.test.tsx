import { focusManager, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";

import { FilePreview } from "@/components/file-preview/file-preview";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { RequireAuth } from "@/lib/auth/guards";
import { useAuth } from "@/lib/auth/useAuth";
import { createQueryClient } from "@/lib/query/client";

const sessionMarker = "fs.account-session-changed";

function OpenFile() {
  const { logout } = useAuth();
  return <>
    <FilePreview kind="text" name="notes.txt" url="/api/jobs/j1/artifacts/notes/preview" />
    <button type="button" onClick={() => void logout().catch(() => undefined)}>Sign out</button>
  </>;
}

describe("open file and session changes", () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); globalThis.sessionStorage.clear(); focusManager.setFocused(undefined); });

  it.each(["this tab", "another tab", "tab returns without a signal", "workflow grant removed", "lost logout reply", "logout refused", "bootstrap unavailable", "logout accepted while bootstrap unavailable"] as const)(
    "updates the open preview and cached job after %s", async (scenario) => {
      let signedIn = true;
      let unreachable = false;
      let canRead = true;
      const write = vi.spyOn(globalThis.localStorage, "setItem");
      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        if (path.endsWith("/preview")) {
          return canRead ? new Response("Contents of the open file") : new Response(null, { status: 403 });
        }
        if (path === "/api/auth/logout") {
          if (scenario === "logout refused") return new Response(null, { status: 403 });
          signedIn = false;
          unreachable = scenario === "logout accepted while bootstrap unavailable";
          if (scenario === "lost logout reply") throw new TypeError("Connection closed");
          return new Response("{}");
        }
        if (path !== "/api/app/bootstrap") throw new Error("Unexpected request");
        if (unreachable) throw new TypeError("Connection closed");
        return Response.json({ auth: {
          authenticated: signedIn,
          user: signedIn ? { id: "person", account_id: "company", roles: ["viewer"], workflow_permissions: { project: canRead ? { workflow: ["jobs.read"] } : {} } } : undefined,
        } });
      });
      vi.stubGlobal("fetch", fetchMock);
      const queryClient = createQueryClient();
      queryClient.setQueryData(["jobs", "j1"], { filename: "notes.txt" });
      render(<QueryClientProvider client={queryClient}><AuthProvider><MemoryRouter initialEntries={["/job"]}>
        <Routes>
          <Route path="/job" element={<RequireAuth><OpenFile /></RequireAuth>} />
          <Route path="/login" element={<p>Login page</p>} />
        </Routes>
      </MemoryRouter></AuthProvider></QueryClientProvider>);

      await screen.findByText("Contents of the open file");
      globalThis.sessionStorage.setItem("fs.workflowEditSession:company:person:workflow", "draft");
      const resumed = scenario === "tab returns without a signal" || scenario === "workflow grant removed";
      const remote = resumed || scenario === "another tab" || scenario === "bootstrap unavailable";
      if (remote) {
        signedIn = scenario === "workflow grant removed";
        canRead = false;
        unreachable = scenario === "bootstrap unavailable";
        if (resumed) {
          act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
        } else {
          act(() => { globalThis.dispatchEvent(new StorageEvent("storage", { key: sessionMarker, newValue: "changed" })); });
        }
      } else {
        fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
      }

      if (scenario === "logout refused") {
        await waitFor(() => expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/bootstrap"))).toHaveLength(2));
        await waitFor(() => expect(screen.getByText("Contents of the open file")).toBeInTheDocument());
      } else {
        if (scenario === "workflow grant removed") await screen.findByText("The preview could not be loaded. Download the file instead.");
        else if (unreachable) await screen.findByText("Your session could not be checked");
        else await screen.findByText("Login page");
        expect(screen.queryByText("Contents of the open file")).not.toBeInTheDocument();
        expect(queryClient.getQueryData(["jobs", "j1"])).toBeUndefined();
        if (scenario !== "bootstrap unavailable" && scenario !== "workflow grant removed") {
          expect(globalThis.sessionStorage.getItem("fs.workflowEditSession:company:person:workflow")).toBeNull();
        }
      }
      expect(fetchMock.mock.calls.filter(([path]) => String(path) === "/api/auth/logout")).toHaveLength(remote ? 0 : 1);
      expect(write.mock.calls.filter(([key]) => key === sessionMarker)).toHaveLength(remote ? 0 : 1);
    },
  );
});
