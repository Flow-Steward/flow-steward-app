import { Link, useNavigate } from "react-router";

import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import type { SettingsNavEntry, SettingsNavGroup } from "@/pages/settings/hub/settings-nav";

/**
 * The hub's grouped navigation: a vertical list beside the content, and on a
 * narrow screen one select above it (the stylesheet shows one or the other).
 * `#settings-tabs [data-tab=…]` is what tests/ui addresses.
 */
export function SettingsNavigation<T extends SettingsNavEntry>({
  activeKey,
  groups,
  pathOf,
}: Readonly<{
  activeKey: string;
  groups: Array<SettingsNavGroup<T>>;
  pathOf: (item: SettingsNavGroup<T>["items"][number]) => string;
}>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const label = t("react.settings.settings_areas", "Settings areas");
  const activeItem = groups.flatMap((group) => group.items).find((item) => item.key === activeKey);
  const activePath = activeItem ? pathOf(activeItem) : "";
  return (
    <>
      <nav aria-label={label} className="fs-settings-nav" id="settings-tabs">
        {groups.map((group) => (
          <div aria-labelledby={`settings-group-${group.key}`} className="fs-settings-nav__group" key={group.key} role="group">
            <h2 className="fs-settings-nav__group-label" id={`settings-group-${group.key}`}>
              {group.title}
            </h2>
            <ul className="fs-settings-nav__list">
              {group.items.map((item) => (
                <li key={item.key}>
                  <Link
                    aria-current={item.key === activeKey ? "page" : undefined}
                    className="fs-settings-nav__item"
                    data-tab={item.key}
                    id={`settings-tab-${item.key}`}
                    to={pathOf(item)}
                  >
                    {item.title}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
      <div className="fs-settings-nav-select">
        <select
          aria-label={label}
          className="fs-input"
          onChange={(event) => {
            if (event.target.value) ignoreAsyncResult(navigate(event.target.value));
          }}
          value={activePath}
        >
          {activePath ? null : <option disabled value="">{label}</option>}
          {groups.map((group) => (
            <optgroup key={group.key} label={group.title}>
              {group.items.map((item) => (
                <option key={item.key} value={pathOf(item)}>
                  {item.title}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </div>
    </>
  );
}
