import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";

import {
  workflowFieldPayload,
  workflowOutputFieldPayload,
  type WorkflowInterfaceFieldDraft,
} from "./detail-interface";
import { createWorkflowInterfaceRenderers } from "./detail-interface-renderers";

type Editor = "input" | "output";

function EditorHarness({ editor, onSave, revision = 0 }: Readonly<{
  editor: Editor;
  onSave: (value: unknown) => void;
  revision?: number;
}>) {
  const [fields, setFields] = useState<WorkflowInterfaceFieldDraft[]>([]);
  const view = createWorkflowInterfaceRenderers({
    workflowInterfaceControlIdPrefix: "typing-regression",
  });
  const save = () => {
    onSave(editor === "input" ? workflowFieldPayload(fields) : workflowOutputFieldPayload(fields));
  };
  return <div data-revision={revision}>
    {view.renderWorkflowInterfaceFieldEditor("Fields", fields, setFields, editor)}
    <button onClick={save} type="button">Save contract</button>
  </div>;
}

describe("workflow Interface typing preserves editable row identity", () => {
  it.each(["input", "output"] as const)("types the entire first %s field without remounting its controls", async (editor) => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(<EditorHarness editor={editor} onSave={onSave} />);
    // An empty contract shows no phantom row: Add opens the row it adds.
    expect(screen.queryByRole("textbox", { name: "Name" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: editor === "input" ? "Add input" : "Add output" }));
    const name = screen.getByRole("textbox", { name: "Name" });
    const label = screen.getByRole("textbox", { name: "Label" });
    const description = screen.getByRole("textbox", { name: "Field description" });
    await user.type(name, "order_id");
    expect(name).toHaveValue("order_id");
    expect(name).toHaveFocus();
    expect(screen.getByRole("textbox", { name: "Name" })).toBe(name);
    expect(screen.getByRole("textbox", { name: "Label" })).toBe(label);
    await user.type(label, "Order ID");
    expect(label).toHaveValue("Order ID");
    expect(label).toHaveFocus();
    await user.type(description, "Customer order identifier");
    expect(description).toHaveValue("Customer order identifier");
    expect(description).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Save contract" }));
    expect(onSave).toHaveBeenCalledWith([{
      name: "order_id", type: "string", required: false,
      label: "Order ID", description: "Customer order identifier",
    }]);
  });

  it("explains the disabled default and saves an optional select only as a configured fixed default", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(<EditorHarness editor="input" onSave={onSave} />);
    await user.click(screen.getByRole("button", { name: "Add input" }));
    await user.type(screen.getByRole("textbox", { name: "Name" }), "priority");
    await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), "select");
    await user.type(screen.getByRole("textbox", { name: "Options" }), "normal, urgent");

    const defaultValue = screen.getByRole("combobox", { name: "Default value" });
    const fixedDefault = screen.getByRole("checkbox", { name: "Fixed default (callers may not supply this input)" });
    expect(screen.getByRole("checkbox", { name: "Required" })).not.toBeChecked();
    expect(defaultValue).toBeDisabled();
    expect(defaultValue).toHaveAccessibleDescription(/Enable Fixed default.*even if the input is optional/u);
    await user.click(fixedDefault);
    expect(defaultValue).toBeEnabled();
    await user.selectOptions(defaultValue, "normal");
    await user.click(screen.getByRole("button", { name: "Save contract" }));
    expect(onSave).toHaveBeenLastCalledWith([{
      name: "priority", type: "select", required: false, options: ["normal", "urgent"], default: "normal",
    }]);

    await user.click(fixedDefault);
    expect(defaultValue).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Save contract" }));
    expect(onSave).toHaveBeenLastCalledWith([{
      name: "priority", type: "select", required: false, options: ["normal", "urgent"],
    }]);
  });

  it("keeps the empty input focused across an unrelated parent render", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    const view = render(<EditorHarness editor="input" onSave={onSave} />);
    await user.click(screen.getByRole("button", { name: "Add input" }));
    const name = screen.getByRole("textbox", { name: "Name" });
    await user.click(name);
    view.rerender(<EditorHarness editor="input" onSave={onSave} revision={1} />);
    expect(screen.getByRole("textbox", { name: "Name" })).toBe(name);
    expect(name).toHaveFocus();
    await user.keyboard("order_id");
    expect(name).toHaveValue("order_id");
  });
});

describe("returned files in the workflow interface", () => {
  it("lists each returned file with its step source, read only and without Add", () => {
    const view = createWorkflowInterfaceRenderers({
      workflowInterfaceControlIdPrefix: "returned",
      workflowInterfaceReturnedFiles: [{
        name: "invoice_pdf", type: "file", required: false,
        source: { step_id: "render", step_name: "Render invoice", result: "file", target: "state.invoice_pdf" },
      }],
    });
    render(<>{view.renderWorkflowReturnedFiles()}</>);
    const block = screen.getByTestId("workflow-contract-returned-files");
    expect(block).toHaveTextContent("Returned files");
    expect(block).toHaveTextContent("1 file");
    expect(block).toHaveTextContent("invoice_pdf");
    expect(block).toHaveTextContent("Render invoice → file");
    expect(screen.queryByRole("button", { name: /Add/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("says how to return a file when none is ticked", () => {
    const view = createWorkflowInterfaceRenderers({ workflowInterfaceControlIdPrefix: "returned" });
    render(<>{view.renderWorkflowReturnedFiles()}</>);
    expect(screen.getByText("No returned files.")).toBeVisible();
    expect(screen.getByText(/tick “Return from workflow” on the step result/)).toBeVisible();
  });
});

describe("declared field shapes in the workflow interface", () => {
  it("allows an arbitrary file to be selected as a file list’s saved test sample", async () => {
    const user = userEvent.setup();
    render(<EditorHarness editor="input" onSave={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Add input" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), "array");
    await user.selectOptions(screen.getByRole("combobox", { name: "Element type" }), "file");

    const picker = screen.getByLabelText("Test file");
    expect(picker).not.toHaveAttribute("accept");
    await user.upload(picker, new File(["original bytes"], "example.fstbin", { type: "application/vnd.fs-test" }));
    expect(screen.getByText(/example\.fstbin.*uploaded on save/)).toBeVisible();
  });

  it("describes several files with item bounds and a dated text field", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(<EditorHarness editor="input" onSave={onSave} />);
    await user.click(screen.getByRole("button", { name: "Add input" }));
    await user.type(screen.getByRole("textbox", { name: "Name" }), "photos");
    await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), "array");
    await user.selectOptions(screen.getByRole("combobox", { name: "Element type" }), "file");
    await user.type(screen.getByRole("spinbutton", { name: "Minimum items" }), "1");
    await user.type(screen.getByRole("spinbutton", { name: "Maximum items" }), "4");
    await user.click(screen.getByRole("button", { name: "Save contract" }));
    expect(onSave).toHaveBeenLastCalledWith([{
      name: "photos", type: "array", required: false, items: { type: "file" }, min_items: 1, max_items: 4,
    }]);

    await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), "string");
    expect(screen.queryByRole("combobox", { name: "Element type" })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "Format" }), "date");
    await user.click(screen.getByRole("button", { name: "Save contract" }));
    expect(onSave).toHaveBeenLastCalledWith([{ name: "photos", type: "string", required: false, format: "date" }]);
  });

  it("offers no file elements for an output", async () => {
    const user = userEvent.setup();
    render(<EditorHarness editor="output" onSave={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Add output" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), "array");
    const elementTypes = screen.getByRole("combobox", { name: "Element type" });
    expect(within(elementTypes).getAllByRole("option").map((option) => (option as HTMLOptionElement).value)).not.toContain("file");
  });
});
