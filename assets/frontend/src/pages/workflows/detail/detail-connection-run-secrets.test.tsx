import { fireEvent, render, screen } from "@testing-library/react";

import { bindingForConnection } from "./detail-connection-run-binding";
import { ConnectionRunSecrets } from "./detail-connection-run-secrets";
import { createWorkflowInterfaceFieldDraft } from "./detail-interface";

const input = (overrides: Record<string, unknown> = {}) =>
  createWorkflowInterfaceFieldDraft({ name: "user_key", label: "User key", type: "secret", ...overrides });
const connection = (runSupplied = false) => ({
  connection_id: "c1",
  credential_fields: [{ name: "user_token", label: "User token", run_supplied: runSupplied }],
});

const onChange = vi.fn();

beforeEach(() => onChange.mockClear());

function renderPicker(props: Partial<Parameters<typeof ConnectionRunSecrets>[0]> = {}) {
  render(
    <ConnectionRunSecrets binding={{ connection_id: "c1" }} connection={connection()} inputs={[input()]} onChange={onChange} {...props} />,
  );
}

function choose(option: string) {
  fireEvent.click(screen.getByRole("combobox", { name: "User token" }));
  fireEvent.click(screen.getByRole("option", { name: option }));
}

describe("ConnectionRunSecrets", () => {
  it("maps a credential to a workflow input and back to the saved one", () => {
    renderPicker();
    expect(screen.getByText(/Every run uses the same account/)).toBeInTheDocument();
    choose("From the run: User key");
    expect(onChange).toHaveBeenCalledWith({ connection_id: "c1", secret_inputs: { user_token: "user_key" } });
  });

  it("removes the mapping when the saved credential is chosen again", () => {
    renderPicker({ binding: { connection_id: "c1", secret_inputs: { user_token: "user_key" } } });
    expect(screen.getByText(/uses the one saved in the connection/)).toBeInTheDocument();
    choose("Saved in the connection");
    expect(onChange).toHaveBeenCalledWith({ connection_id: "c1" });
  });

  it("says when every run must bring its own value", () => {
    renderPicker({
      binding: { connection_id: "c1", secret_inputs: { user_token: "user_key" } },
      inputs: [input({ required: true })],
    });
    expect(screen.getByText("Every run must bring its own value.")).toBeInTheDocument();
  });

  it("stays out of the way when the workflow has no input to choose", () => {
    renderPicker({ inputs: [input({ type: "string" }), input({ defaultConfigured: true }), input({ catalogSecretId: "s1" })] });  // pragma: allowlist secret - workflow input name
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("asks for an input when the connection expects the credential from the run", () => {
    renderPicker({ connection: connection(true), inputs: [] });
    expect(screen.getByRole("combobox", { name: "User token" })).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(/Add a secret input to the workflow first/)).toBeInTheDocument();
  });

  it("names an input that is gone instead of showing the saved credential", () => {
    renderPicker({ binding: { connection_id: "c1", secret_inputs: { user_token: "old_key" } } });
    expect(screen.getByText(/The input "old_key" is not a secret input/)).toBeInTheDocument();
  });
});

describe("bindingForConnection", () => {
  it("keeps only the choices the other connection has a field for", () => {
    const binding = { connection_id: "c1", subject_key: "s", secret_inputs: { user_token: "a", other: "b" } };
    expect(bindingForConnection(binding, "c2", connection())).toEqual({
      connection_id: "c2",
      subject_key: "s",
      secret_inputs: { user_token: "a" },
    });
    expect(bindingForConnection(binding, "c3", {})).toEqual({ connection_id: "c3", subject_key: "s" });
  });
});
