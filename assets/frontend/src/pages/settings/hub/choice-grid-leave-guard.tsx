import { useCallback, useContext, useEffect } from "react";
import { UNSAFE_DataRouterContext, useBlocker, type BlockerFunction } from "react-router";

import { DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";

/**
 * Unsaved changes of a `choice_grid` (ADR 0082) are not lost unasked: while there
 * are any, closing or reloading the tab asks the browser's own question, and moving
 * to another page of the app asks "Leave without saving?". The app's router can
 * hold a move only as a data router; under any other router only the browser's
 * question is asked.
 */
export function ChoiceGridLeaveGuard({ dirty }: Readonly<{ dirty: boolean }>) {
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    globalThis.addEventListener("beforeunload", warn);
    return () => globalThis.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const dataRouter = useContext(UNSAFE_DataRouterContext);
  return dataRouter ? <RouteLeaveQuestion dirty={dirty} /> : null;
}

function RouteLeaveQuestion({ dirty }: Readonly<{ dirty: boolean }>) {
  const { t } = useI18n();
  const blocker = useBlocker(
    useCallback<BlockerFunction>(
      ({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname,
      [dirty],
    ),
  );
  const blocked = blocker.state === "blocked";
  const stay = () => {
    if (blocker.state === "blocked") blocker.reset();
  };
  return (
    <DsDialog
      closeLabel={t("react.settings.close_action_confirmation", "Close confirmation")}
      description={t("react.settings.choice_grid_leave_body", "You have unsaved changes. Leave without saving?")}
      eyebrow={t("shell.nav.settings", "Settings")}
      footer={
        <>
          <button className="fs-button" onClick={stay} type="button">
            {t("react.settings.choice_grid_leave_stay", "Stay")}
          </button>
          <Button
            onClick={() => {
              if (blocker.state === "blocked") blocker.proceed();
            }}
            type="button"
            variant="danger"
          >
            {t("react.settings.choice_grid_leave_confirm", "Leave without saving")}
          </Button>
        </>
      }
      onClose={stay}
      open={blocked}
      title={t("react.settings.choice_grid_leave_title", "Unsaved changes")}
      variant="confirm"
    />
  );
}
