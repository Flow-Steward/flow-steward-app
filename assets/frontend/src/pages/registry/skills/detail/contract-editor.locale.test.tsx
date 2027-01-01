import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";

import { fallbackContext, I18nContext } from "@/lib/i18n/context";
import { interpolate } from "@/lib/i18n/interpolate";
import { ContractEditorCard, type ContractDraftItem } from "@/pages/registry/skills/detail/contract-editor";

it.each([
  ["text", "Tekstas"],
  ["json", "JSON"],
  ["list", "Sąrašas"],
  ["number", "skaičius"],
  ["boolean", "loginė reikšmė"],
])("localizes the contract type %s while saving the canonical draft value", async (valueType, label) => {
  const messages: Record<string, string> = {
    "trash.columns.type": "Tipas",
    "react.registry.text": "Tekstas",
    "react.registry.contract_type_json": "JSON",
    "react.workflows.list": "Sąrašas",
    "react.workflows.number": "skaičius",
    "react.workflows.boolean": "loginė reikšmė",
  };
  const onSave = vi.fn();
  function DraftEditor() {
    const [items, setItems] = useState<ContractDraftItem[]>([{
      contract_id: "",
      description: "Owner description",
      name: "owner_field",
      required: true,
      type: "text",
    }]);
    return <ContractEditorCard
      addLabel="Pridėti"
      contractOptions={[]}
      emptyMessage="Tuščia"
      items={items}
      onAdd={() => undefined}
      onChange={(index, next) => setItems((current) => current.map((item, position) => position === index ? { ...item, ...next } : item))}
      onRemove={() => undefined}
      onSave={() => onSave(items)}
      requiredByDefault
      saveLabel="Išsaugoti"
      saveStatus=""
      saving={false}
      title="Sutartis"
    />;
  }
  render(<I18nContext.Provider value={{ ...fallbackContext, locale: "lt", messages, t: (key, text = "", params) => interpolate(messages[key] || text, params) }}><DraftEditor /></I18nContext.Provider>);
  const user = userEvent.setup();

  expect(screen.getByRole("combobox", { name: "Tipas" })).toHaveTextContent("Tekstas");
  await user.click(screen.getByRole("combobox", { name: "Tipas" }));
  expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
    "Tekstas", "JSON", "Sąrašas", "skaičius", "loginė reikšmė",
  ]);
  await user.click(screen.getByRole("option", { name: label }));
  expect(screen.getByRole("combobox", { name: "Tipas" })).toHaveTextContent(label);
  await user.click(screen.getByRole("button", { name: "Išsaugoti" }));
  expect(onSave).toHaveBeenCalledWith([{
    contract_id: "", description: "Owner description", name: "owner_field", required: true, type: valueType,
  }]);
});

it("localizes name and description placeholders while preserving the user's contract values", () => {
  const messages: Record<string, string> = { "settings.mcp.fields.name": "Pavadinimas", "registry.workflows.simulation.description": "Aprašymas" };
  render(<I18nContext.Provider value={{ ...fallbackContext, locale: "lt", messages, t: (key, text = "", params) => interpolate(messages[key] || text, params) }}><ContractEditorCard addLabel="Pridėti" contractOptions={[]} emptyMessage="Tuščia" items={[{ contract_id: "", description: "Owner description", name: "owner_field", required: true, type: "text" }]} onAdd={() => undefined} onChange={() => undefined} onRemove={() => undefined} onSave={() => undefined} requiredByDefault saveLabel="Išsaugoti" saveStatus="" saving={false} title="Sutartis" /></I18nContext.Provider>);
  expect(screen.getByLabelText("Pavadinimas")).toHaveAttribute("placeholder", "Pavadinimas");
  expect(screen.getByLabelText("Aprašymas")).toHaveAttribute("placeholder", "Aprašymas");
  expect(screen.getByDisplayValue("owner_field")).toBeInTheDocument();
  expect(screen.getByDisplayValue("Owner description")).toBeInTheDocument();
});
