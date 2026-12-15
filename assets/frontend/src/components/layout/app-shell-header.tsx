import { useI18n } from "@/lib/i18n/useI18n";

import { Fragment } from "react";

import { Bell, Check, ChevronRight, Menu, PanelLeft } from "lucide-react";
import { Link, NavLink } from "react-router";

import type { ShellBreadcrumb } from "@/components/layout/app-shell-breadcrumbs";
import {
  approvalJobId,
  approvalJobSubtitle,
  approvalJobTitle,
  type AwaitingApprovalJob,
} from "@/components/layout/app-shell-helpers";
import { SHELL_NAVIGATION_ID } from "@/components/layout/app-shell-layout";
import { AppShellSearchTrigger } from "@/components/layout/app-shell-search-trigger";
import { DsLoader } from "@/components/shared/ds-loader";
import { approvalAssignment, approvalWaitingForText } from "@/lib/auth/approval-assignment";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import { IconButton } from "@/components/ui/icon-button";

import type { ShellNotice } from "@/components/layout/use-notice-feeds";
import type { PersonalNotification } from "@/components/layout/use-personal-notifications";
import { formatRelativeTime } from "@/lib/time/relative-time";

export type AppShellHeaderProps = {
  approvalError: string;
  approvalJobs: AwaitingApprovalJob[];
  approvalLoaded: boolean;
  approvalLoading: boolean;
  approvalsOpen: boolean;
  breadcrumbs: ShellBreadcrumb[];
  hasNoticeFeeds?: boolean;
  notices?: readonly ShellNotice[];
  noticeTotal?: number;
  noticeOverflowLinks?: readonly { href: string; label: string }[];
  onOpenNotice?: () => void;
  /** The person's own unread notifications; their count adds to the badge. */
  personalNotifications?: readonly PersonalNotification[];
  personalUnread?: number;
  onOpenPersonalNotification?: (notification: PersonalNotification) => void;
  onMarkAllPersonalRead?: () => void;
  /** Mark one personal notification read without opening it. */
  onMarkPersonalRead?: (notification: PersonalNotification) => void;
  onOpenApprovalJob: (job: AwaitingApprovalJob) => void;
  onOpenSearch: () => void;
  onRetryApprovals: () => void;
  onToggleApprovals: () => void;
  onToggleRail: () => void;
  /** Below md the sidebar is a drawer: the header shows the menu button instead of the rail toggle. */
  onOpenMobileNav?: () => void;
  mobileNavOpen?: boolean;
  pendingApprovals: number;
  railExpanded: boolean;
};

export function AppShellHeader({
  approvalError,
  approvalJobs,
  approvalLoaded,
  approvalLoading,
  approvalsOpen,
  breadcrumbs,
  hasNoticeFeeds = false,
  notices = [],
  noticeTotal = notices.length,
  noticeOverflowLinks = [],
  onOpenNotice,
  personalNotifications = [],
  personalUnread = personalNotifications.length,
  onOpenPersonalNotification,
  onMarkAllPersonalRead,
  onMarkPersonalRead,
  onOpenApprovalJob,
  onOpenSearch,
  onRetryApprovals,
  onToggleApprovals,
  onToggleRail,
  onOpenMobileNav,
  mobileNavOpen = false,
  pendingApprovals,
  railExpanded,
}: Readonly<AppShellHeaderProps>) {
  const { locale, t } = useI18n();
  const approvalLoaderShown = useLoaderDelay(approvalLoading);
  const notificationCount = pendingApprovals + noticeTotal + personalUnread;
  const showsNotifications = hasNoticeFeeds || personalNotifications.length > 0;
  const bellLabel = showsNotifications
    ? notificationCount > 0
      ? t("react.shared.open_notifications_count", "Open notifications, {count} waiting", { count: String(notificationCount) })
      : t("react.shared.open_notifications", "Open notifications")
    : pendingApprovals > 0
      ? t("react.shared.open_approvals_value1_waiting", "Open approvals, {value1} waiting", { value1: String(pendingApprovals) })
      : t("react.shared.open_approvals", "Open approvals");
  return (
    <header className="fs-app-header">
      <div data-testid="header-order-trigger">
        <IconButton
          aria-expanded={railExpanded}
          className="fs-app-header__trigger fs-app-header__trigger--rail"
          icon={PanelLeft}
          iconSize={16}
          label={t("react.shared.toggle_sidebar", "Toggle sidebar")}
          onClick={onToggleRail}
          showTooltip={false}
          size="small"
        />
        {onOpenMobileNav ? (
          <IconButton
            aria-controls={SHELL_NAVIGATION_ID}
            aria-expanded={mobileNavOpen}
            className="fs-app-header__trigger fs-app-header__trigger--mobile"
            icon={Menu}
            iconSize={24}
            label={t("react.shared.open_menu", "Open menu")}
            onClick={onOpenMobileNav}
            showTooltip={false}
            size="small"
          />
        ) : null}
      </div>
      <span
        aria-hidden="true"
        className="fs-app-header__separator"
        data-testid="header-order-separator"
      />
      <nav
        aria-label={t("react.shared.breadcrumb", "Breadcrumb")}
        className="fs-app-header__breadcrumbs"
        data-testid="header-order-breadcrumbs"
      >
        {breadcrumbs.map((item, index) => (
          <Fragment key={`${item.to ?? "current"}:${item.label}`}>
            {index > 0 ? (
              <ChevronRight aria-hidden="true" size={12} strokeWidth={2} />
            ) : null}
            {item.to ? (
              <NavLink end to={item.to}>
                {item.label}
              </NavLink>
            ) : (
              <span aria-current="page">{item.label}</span>
            )}
          </Fragment>
        ))}
      </nav>
      <div
        className="fs-app-header__search-slot"
        data-testid="header-order-search"
      >
        <AppShellSearchTrigger onOpenSearch={onOpenSearch} />
      </div>
      <div
        className="fs-app-header__approvals"
        data-testid="header-order-approvals"
      >
        <IconButton
          aria-expanded={approvalsOpen}
          data-testid="approval-bell"
          icon={Bell}
          label={bellLabel}
          onClick={onToggleApprovals}
        />
        {notificationCount > 0 ? (
          <span
            aria-hidden="true"
            className="fs-app-header__approval-count"
            data-testid="approval-badge"
          >
            {notificationCount}
          </span>
        ) : null}
        {approvalsOpen ? (
          <dialog
            aria-label={showsNotifications ? t("settings.tab.notifications", "Notifications") : t("react.shared.approvals", "Approvals")}
            className="fs-app-header__approval-menu"
            open
          >
            {approvalLoaderShown ? <p><DsLoader label={t("react.shared.loading_approvals", "Loading approvals…")} variant="orbit-inline" /></p> : null}
            {approvalError ? (
              <div>
                <p>{approvalError}</p>
                <button onClick={onRetryApprovals} type="button">
                  {t("react.shared.retry_approvals", "Retry approvals")} </button>
              </div>
            ) : null}
            {approvalLoaded &&
            !approvalLoading &&
            !approvalLoaderShown &&
            !approvalError &&
            notificationCount === 0 ? (
              <p>{showsNotifications
                ? t("react.shared.no_notifications_are_waiting", "No notifications are waiting.")
                : t("react.shared.no_approvals_are_waiting", "No approvals are waiting.")}</p>
            ) : null}
            {personalNotifications.length > 0 ? (
              <div className="fs-app-header__notification-head">
                <span>{t("settings.tab.notifications", "Notifications")}</span>
                {personalUnread > 0 && onMarkAllPersonalRead ? (
                  <button
                    className="fs-app-header__notification-mark-all"
                    data-testid="personal-notifications-mark-all"
                    onClick={onMarkAllPersonalRead}
                    type="button"
                  >
                    {t("react.shared.mark_all_notifications_as_read", "Mark all as read")}
                  </button>
                ) : null}
              </div>
            ) : null}
            {personalNotifications.map((notification) => {
              const content = (
                <>
                  <span>{notification.title}</span>
                  {notification.body ? <span>{notification.body}</span> : null}
                  {notification.createdAt ? (
                    <span>
                      <time dateTime={notification.createdAt}>
                        {formatRelativeTime(notification.createdAt, locale)}
                      </time>
                    </span>
                  ) : null}
                </>
              );
              const open = () => onOpenPersonalNotification?.(notification);
              const entry = notification.link ? (
                <Link data-testid="personal-notification" onClick={open} to={notification.link}>
                  {content}
                </Link>
              ) : (
                <button data-testid="personal-notification" onClick={open} type="button">
                  {content}
                </button>
              );
              return (
                <div className="fs-app-header__notification" key={`personal:${notification.id}`}>
                  {entry}
                  {onMarkPersonalRead ? (
                    <IconButton
                      className="fs-app-header__notification-read"
                      data-testid="personal-notification-mark-read"
                      icon={Check}
                      label={t("react.shared.mark_notification_as_read", "Mark as read")}
                      onClick={() => onMarkPersonalRead(notification)}
                    />
                  ) : null}
                </div>
              );
            })}
            {notices.map((notice) => (
              <Link key={notice.key} to={notice.href} onClick={onOpenNotice}>
                <span>{notice.title}</span>
                {notice.description ? <span>{notice.description}</span> : null}
              </Link>
            ))}
            {noticeOverflowLinks.map(({ href, label }) => (
              <Link key={href} to={href} onClick={onOpenNotice}>
                <span>{t("shell.search.view_all", "View all")}</span>
                <span>{label}</span>
              </Link>
            ))}
            {approvalJobs.map((job) => {
              // A step assigned to other people opens for reading; the row says who decides it.
              const assignment = approvalAssignment(job);
              return (
                <button
                  data-testid="approval-job-link"
                  key={approvalJobId(job)}
                  onClick={() => onOpenApprovalJob(job)}
                  type="button"
                >
                  <span>{approvalJobTitle(job, t)}</span>
                  {approvalJobSubtitle(job, t) ? (
                    <span>{approvalJobSubtitle(job, t)}</span>
                  ) : null}
                  {assignment.canDecide ? null : (
                    <span data-testid="approval-job-waiting-for">
                      {approvalWaitingForText(assignment.approvers, t)}
                    </span>
                  )}
                </button>
              );
            })}
          </dialog>
        ) : null}
      </div>
    </header>
  );
}
