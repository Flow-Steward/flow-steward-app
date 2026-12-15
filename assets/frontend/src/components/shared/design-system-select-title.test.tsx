import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DsSelect, SingleCombobox } from "./design-system-selects";

const longLabel = "Export every matching WooCommerce product with its variations";
const options = [{ value: "test", label: "Test the connection" }, { value: "export", label: longLabel }];

it("shows the whole label of a truncated option and of the chosen value on hover", async () => {
  const user = userEvent.setup();
  render(<DsSelect ariaLabel="Action" onChange={vi.fn()} options={options} value="export" />);
  const trigger = screen.getByRole("combobox", { name: "Action" });
  expect(within(trigger).getByTitle(longLabel)).toHaveTextContent(longLabel);
  await user.click(trigger);
  expect(within(screen.getByRole("option", { name: longLabel })).getByTitle(longLabel)).toHaveTextContent(longLabel);
});

it("gives combobox options their whole label on hover", async () => {
  const user = userEvent.setup();
  render(<SingleCombobox ariaLabel="Action" onChange={vi.fn()} options={options} value="" />);
  await user.click(screen.getByRole("combobox", { name: "Action" }));
  expect(within(screen.getByRole("option", { name: longLabel })).getByTitle(longLabel)).toHaveTextContent(longLabel);
});

it("finds and distinguishes people with the same display name by username", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<SingleCombobox ariaLabel="Person" onChange={onChange} options={[
    { value: "1", label: "Anna Green", description: "anna.sales" },
    { value: "2", label: "Anna Green", description: "anna.support" },
  ]} value="" />);

  await user.click(screen.getByRole("combobox", { name: "Person" }));
  expect(screen.getByRole("option", { name: /Anna Green.*anna.sales/ })).toBeVisible();
  await user.type(screen.getByRole("combobox", { name: "Person" }), "anna.support");
  expect(screen.queryByRole("option", { name: /anna.sales/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole("option", { name: /Anna Green.*anna.support/ }));
  expect(onChange).toHaveBeenCalledWith("2");
});
