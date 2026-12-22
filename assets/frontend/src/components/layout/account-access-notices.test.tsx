import { fireEvent, render, screen } from "@testing-library/react";

import { withoutAnyCompany } from "./account-access";
import { AccessRemovedBanner, NoCompanyAccess } from "./account-access-notices";

describe("a person's access to companies", () => {
  it("shows the removal message once and marks it read when closed", () => {
    const onDismiss = vi.fn();
    render(
      <AccessRemovedBanner
        items={[
          { id: "n1", kind: "account.access_removed", title: "Your access to company D was removed. If this is a mistake, contact your administrator." },
          { id: "n2", kind: "account.access_granted", title: "You now have access to Main as Viewer." },
        ]}
        onDismiss={onDismiss}
      />,
    );

    expect(screen.getByText(/Your access to company D was removed/)).toBeInTheDocument();
    expect(screen.queryByText(/You now have access/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onDismiss).toHaveBeenCalledWith("n1");
  });

  it("draws nothing without a removal message", () => {
    const { container } = render(<AccessRemovedBanner items={[{ id: "n2", title: "Other" }]} onDismiss={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("knows when no company gives the person a role", () => {
    expect(withoutAnyCompany([])).toBe(false);
    expect(withoutAnyCompany([{ isActive: true, withoutRole: true }, { isActive: false, withoutRole: false }])).toBe(true);
    expect(withoutAnyCompany([{ isActive: true, withoutRole: true }, { isActive: true, withoutRole: false }])).toBe(false);
  });

  it("offers only Sign out on the no-company screen", () => {
    const onSignOut = vi.fn();
    render(<NoCompanyAccess loggingOut={false} onSignOut={onSignOut} />);
    expect(screen.getByText("You don't have access to any company. Contact your administrator.")).toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Sign Out" }));
    expect(onSignOut).toHaveBeenCalled();
  });
});
