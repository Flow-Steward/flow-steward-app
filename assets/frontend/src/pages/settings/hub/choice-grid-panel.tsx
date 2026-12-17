import { useI18n } from "@/lib/i18n/useI18n";
import { ArrowLeft, Check, ChevronDown, ChevronLeft, ChevronRight, Pencil, RotateCcw, X } from "lucide-react";
import { Link, useInRouterContext } from "react-router";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";

import { AdvancedTableFilters, BlankCell, DsAlert, DsCard, DsCheckbox, DsDialog, DsSelect, type DsFilterField } from "@/components/shared/design-system";
import { DsLoader } from "@/components/shared/ds-loader";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import { Button } from "@/components/ui/button";
import { DsSearchInput } from "@/components/ui/search-input";
import { fetchJson } from "@/lib/http/client";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { choiceLabel, type ChoiceOption } from "@/pages/settings/hub/choice-options";
import {
  applyEffect,
  cellEditable,
  changedCellEffects,
  cellKey,
  chosenValues,
  conditionHolds,
  expandableSections,
  fieldEffect,
  fieldValueEmpty,
  fieldValueText,
  groupSpans,
  inheritedText,
  matchingItems,
  mergeGridData,
  normalizeGridData,
  normalizeGridList,
  offeredActions,
  resolveGridPath,
  itemGroups,
  rowChanged,
  rowGroups,
  rowHasChildren,
  saveAnswerNotice,
  sectionAllHold,
  visibleRows,
  withActionTexts,
  type ChoiceGridAction,
  type ChoiceGridActionText,
  type ChoiceGridBadge,
  type ChoiceGridCell,
  type ChoiceGridColumn,
  type ChoiceGridData,
  type ChoiceGridDeclaration,
  type ChoiceGridFieldValue,
  type ChoiceGridFormField,
  type ChoiceGridItem,
  type ChoiceGridLink,
  type ChoiceGridList,
  type ChoiceGridPageTexts,
  type ChoiceGridRow,
  type ChoiceGridSection,
  type ChoiceGridSurface,
} from "@/pages/settings/hub/choice-grid";
import { ChoiceGridActionDialog } from "@/pages/settings/hub/choice-grid-action-dialog";
import { ChoiceGridFieldControl } from "@/pages/settings/hub/choice-grid-fields";
import { ChoiceGridLeaveGuard } from "@/pages/settings/hub/choice-grid-leave-guard";
import { isFeatureNotEntitled } from "@/pages/settings/hub/resource-report";
import { RegisteredPageUnavailable } from "@/pages/settings/hub/resource-report-panel";

/**
 * Host renderer for `control_surface.kind = "choice_grid"` (ADR 0082, section 6):
 * grids whose columns, rows and cells the module serves. Cells are ticks,
 * single choices, read-only marks or text; rows may form a tree. An answer may add
 * fields above its cells (a choice may set cells and other fields), its own mode
 * toggle, notices and further Save buttons. Changed cells and fields are kept
 * until Save sends them to the module, which decides; a refusal shows the
 * module's message and the grid is read again, and a save answer's `notice` is
 * shown in place of the default confirmation. Actions the module offers on the
 * grid, a column, a row or an item call the declared paths.
 *
 * An answer may draw sections instead of its own cells: a section may be a
 * `checklist` (one line of labelled ticks per row group), `collapsible` (folded
 * under its title while `collapsed`), carry the answer's mode toggle on its
 * heading (`mode_toggle`), and a row may open another item of the list
 * (`open_item`, its button labelled `open_label`). A field's effects may set the
 * cells of a section (`section` on each effect cell), and `save_confirm_when`
 * may name a field and its values instead of a section. A `choice` cell may carry
 * `effects` too (by value, as a field's), and a row may name sections it `expands`:
 * a click on the row (or Enter on it) shows them, one row at a time, the row marked
 * selected (`expand_hint` its tooltip); such a section is hidden while its row is not
 * expanded. Width shares in percent (`width` of a column, `row_header_width`,
 * `group_width` of a section) fix the table's layout; a column may be centered
 * (`align: "center"`). A section may draw one column's mode on its heading
 * (`mode_column`, labelled `mode_on_label` while on), with that column's fields
 * above the table; once on it is a badge (Discard or Save ends it). A choice cell's
 * effects may set field values, a notice may name a `column_mode`, expandable rows
 * show a pencil, the bar of unsaved changes stays in view, and leaving with unsaved
 * changes asks first (`ChoiceGridLeaveGuard`).
 */

type Message = { text: string; tone: "danger" | "success" };

type PendingAction = {
  action: ChoiceGridAction;
  subject: string;
  target: string;
};

type ActionScope = { column?: string; item?: string; row?: string };

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function sameValue(left: ChoiceGridFieldValue | undefined, right: ChoiceGridFieldValue | undefined): boolean {
  if (Array.isArray(left) || Array.isArray(right)) {
    const a = Array.isArray(left) ? left : [];
    const b = Array.isArray(right) ? right : [];
    return a.length === b.length && a.every((value, index) => value === b[index]);
  }
  return (left ?? "") === (right ?? "");
}

function initialFieldValues(fields: readonly ChoiceGridFormField[]): Record<string, ChoiceGridFieldValue> {
  return Object.fromEntries(fields.map((field) => [field.key, field.value]));
}

/** The cell changes the fields' current choices set, against the answered cells. */
function effectChanges(data: ChoiceGridData, values: Readonly<Record<string, ChoiceGridFieldValue>>, base: ReadonlyMap<string, boolean | string>, columns?: ReadonlySet<string>) {
  const next = new Map(base);
  for (const field of data.fields) applyEffect(data, next, fieldEffect(field, values[field.key] ?? ""), columns);
  return next;
}

/** Whether a field is shown: its mode (the grid's, or its column's) is on and its condition holds. */
function fieldShown(
  field: ChoiceGridFormField,
  modeOn: boolean,
  columnModes: ReadonlySet<string>,
  values: Readonly<Record<string, ChoiceGridFieldValue>>,
): boolean {
  if (field.modeGated && !modeOn) return false;
  if (field.columnMode && !columnModes.has(field.columnMode)) return false;
  return conditionHolds(field.visibleWhen, values);
}

/** The row, column and section a change key names. */
function changeTarget(key: string): { column: string; row: string; section: string } {
  const [row, column, section] = JSON.parse(key) as [string, string, string?];
  return { column, row, section: section ?? "" };
}

function GridFields({
  disabled,
  fields,
  idPrefix,
  columnModes,
  modeOn,
  onChange,
  values,
}: Readonly<{
  columnModes: ReadonlySet<string>;
  disabled: boolean;
  fields: readonly ChoiceGridFormField[];
  idPrefix: string;
  modeOn: boolean;
  onChange: (field: ChoiceGridFormField, value: ChoiceGridFieldValue) => void;
  values: Readonly<Record<string, ChoiceGridFieldValue>>;
}>) {
  const shown = fields.filter((field) => fieldShown(field, modeOn, columnModes, values));
  if (!shown.length) return null;
  return (
    <div className="fs-choice-grid-fields">
      {shown.map((field) => {
        const controlId = `${idPrefix}-${field.key}`;
        const value = values[field.key] ?? field.value;
        if (field.type === "check") {
          return (
            <div className="fs-field" key={field.key}>
              <ChoiceGridFieldControl controlId={controlId} disabled={disabled || !field.editable} field={field} onChange={(next) => onChange(field, next)} value={value} />
            </div>
          );
        }
        return (
          <div className="fs-field" key={field.key}>
            <label className={field.required && field.editable ? "fs-field-label fs-required-label" : "fs-field-label"} htmlFor={controlId}>
              {field.label}
              {field.required && field.editable ? <span aria-hidden="true" className="fs-required">*</span> : null}
            </label>
            {field.editable ? (
              <ChoiceGridFieldControl controlId={controlId} disabled={disabled} field={field} onChange={(next) => onChange(field, next)} value={value} />
            ) : (
              <span className="fs-ink-secondary" id={controlId}>{fieldValueText(field, value)}</span>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Runs actions for one grid or list: confirmations, input dialogs and requests. */
function useGridActions({
  onDone,
  setMessage,
}: Readonly<{
  onDone: (action: ChoiceGridAction, payload: unknown) => void;
  setMessage: (message: Message | null) => void;
}>) {
  const { t } = useI18n();
  const [confirming, setConfirming] = useState<PendingAction | null>(null);
  const [asking, setAsking] = useState<PendingAction | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(pending: PendingAction) {
    setBusy(true);
    setMessage(null);
    try {
      const payload = await fetchJson<unknown>(pending.target, {
        method: pending.action.method,
        ...(pending.action.method === "POST" ? { body: JSON.stringify({}) } : {}),
      });
      setMessage({ text: pending.action.successText || t("react.settings.row_action_done", "Done."), tone: "success" });
      onDone(pending.action, payload);
    } catch (error) {
      setMessage({ text: errorText(error, t("react.settings.row_action_failed", "The action failed.")), tone: "danger" });
      onDone(pending.action, null);
    } finally {
      setBusy(false);
      setConfirming(null);
    }
  }

  function request(action: ChoiceGridAction, scope: ActionScope, subject: string) {
    const target = resolveGridPath(action.path, { column: scope.column ?? "", item: scope.item ?? "", row: scope.row ?? "" });
    if (target === null) return;
    const pending = { action, subject, target };
    if (action.fields.length) {
      setMessage(null);
      setAsking(pending);
    } else if (action.confirm) {
      setConfirming(pending);
    } else {
      ignoreAsyncResult(run(pending));
    }
  }

  const dialogs = (
    <>
      <DsDialog
        busy={busy}
        closeLabel={t("react.settings.close_action_confirmation", "Close confirmation")}
        description={confirming?.action.confirm ?? ""}
        eyebrow={t("shell.nav.settings", "Settings")}
        footer={
          <>
            <button className="fs-button" disabled={busy} onClick={() => setConfirming(null)} type="button">
              {t("common.cancel", "Cancel")}
            </button>
            <Button
              busy={busy}
              onClick={() => {
                if (confirming) ignoreAsyncResult(run(confirming));
              }}
              type="button"
              variant={confirming?.action.method === "DELETE" ? "danger" : "primary"}
            >
              {confirming?.action.label ?? ""}
            </Button>
          </>
        }
        onClose={() => setConfirming(null)}
        open={Boolean(confirming)}
        title={confirming ? `${confirming.action.label}: ${confirming.subject}` : ""}
        variant="confirm"
      />
      <ChoiceGridActionDialog
        action={asking?.action ?? null}
        onClose={() => setAsking(null)}
        onDone={(payload) => {
          const action = asking?.action;
          setAsking(null);
          if (!action) return;
          setMessage({ text: action.successText || t("react.settings.row_action_done", "Done."), tone: "success" });
          onDone(action, payload);
        }}
        subject={asking?.subject ?? ""}
        target={asking?.target ?? ""}
      />
    </>
  );
  return { busy, dialogs, request };
}

function ActionButtons({
  actions,
  disabled,
  label,
  onAction,
}: Readonly<{
  actions: ChoiceGridAction[];
  disabled: boolean;
  /** Names the group for assistive technology. */
  label: string;
  onAction: (action: ChoiceGridAction) => void;
}>) {
  if (!actions.length) return null;
  return (
    <span aria-label={label} className="fs-footer-actions" role="group">
      {actions.map((action) => (
        <button
          className={action.method === "DELETE" ? "fs-button ghost-danger" : "fs-button ghost"}
          disabled={disabled}
          key={action.key}
          onClick={() => onAction(action)}
          type="button"
        >
          {action.label}
        </button>
      ))}
    </span>
  );
}

/** A link inside the app: the router's when there is one, else a plain link. */
function AppLink({ children, className, path, title }: Readonly<{ children: ReactNode; className?: string; path: string; title?: string }>) {
  const routed = useInRouterContext();
  return routed ? (
    <Link className={className} title={title} to={path}>
      {children}
    </Link>
  ) : (
    <a className={className} href={path} title={title}>
      {children}
    </a>
  );
}

function RowBadges({ badges }: Readonly<{ badges: readonly ChoiceGridBadge[] }>) {
  if (!badges.length) return null;
  return (
    <span className="fs-badge-row">
      {badges.map((badge) => {
        const className = `fs-badge${badge.tone === "success" ? " green" : badge.tone === "warning" ? " orange" : ""}`;
        return badge.path ? (
          <AppLink className={className} key={`${badge.label}-${badge.path}`} path={badge.path} title={badge.title || undefined}>
            {badge.label}
          </AppLink>
        ) : (
          <span className={className} key={badge.label} title={badge.title || undefined}>
            {badge.label}
          </span>
        );
      })}
    </span>
  );
}

function GridCellView({
  cell,
  column,
  editable,
  inheritedLabel,
  lockedLook = false,
  onChange,
  options,
  row,
  value,
}: Readonly<{
  /** Draw a tick the mode keeps locked as a disabled checkbox (a mode that warns first). */
  lockedLook?: boolean;
  cell: ChoiceGridCell | undefined;
  column: ChoiceGridColumn;
  editable: boolean;
  /** What an inherited value shows (the cell's own text, or the row above's value). */
  inheritedLabel: string;
  onChange: (value: boolean | string) => void;
  options: ChoiceOption[];
  row: ChoiceGridRow;
  value: boolean | string;
}>) {
  const { t } = useI18n();
  if (!cell) return <BlankCell />;
  const name = t("react.settings.choice_grid_cell_label", "{row}, {column}", { row: row.label, column: column.label });
  const isInherited = value === cell.inheritedWhen;
  const inherited = inheritedLabel && isInherited ? <span className="fs-ink-secondary fs-choice-grid-inherited">{inheritedLabel}</span> : null;
  if (cell.kind === "check" && editable) {
    return (
      <span className="fs-choice-grid-cell">
        <DsCheckbox checked={value === true} onChange={onChange}>
          <span className="sr-only">{name}</span>
        </DsCheckbox>
        {inherited}
      </span>
    );
  }
  if (lockedLook && cell.kind === "check" && cell.editable && cell.modeGated && !editable) {
    // A tick the grid's mode keeps locked: shown as a disabled checkbox.
    return (
      <span className="fs-choice-grid-cell is-locked">
        <DsCheckbox checked={value === true} disabled onChange={onChange}>
          <span className="sr-only">{name}</span>
        </DsCheckbox>
        {inherited}
      </span>
    );
  }
  if (cell.kind === "check" || cell.kind === "mark") {
    return (
      <span className="fs-choice-grid-cell">
        {value === true ? (
          <span role="img" aria-label={`${name}: ${t("react.settings.choice_grid_yes", "Yes")}`}>
            <Check aria-hidden="true" className="fs-choice-grid-mark" />
          </span>
        ) : (
          <span className="sr-only">{`${name}: ${t("react.settings.choice_grid_no", "No")}`}</span>
        )}
        {inherited}
      </span>
    );
  }
  if (cell.kind === "choice" && editable) {
    const overridden = cell.resettable && !isInherited;
    // An inherited value of a tree is shown in the choice itself, greyed.
    const inChoice = cell.inheritParent && isInherited && Boolean(inheritedLabel);
    return (
      <span className={overridden ? "fs-choice-grid-cell is-overridden" : inChoice ? "fs-choice-grid-cell is-inherited" : "fs-choice-grid-cell"}>
        <DsSelect
          ariaLabel={name}
          onChange={onChange}
          options={options}
          placeholder={inChoice ? inheritedLabel : undefined}
          value={typeof value === "string" ? value : ""}
        />
        {inChoice ? null : inherited}
        {overridden ? (
          <button className="fs-button sm ghost" onClick={() => onChange(cell.inheritedWhen)} type="button">
            <RotateCcw aria-hidden="true" />
            {t("react.settings.choice_grid_reset", "Reset")}
            <span className="sr-only">{`: ${name}`}</span>
          </button>
        ) : null}
      </span>
    );
  }
  const shown = cell.kind === "choice" ? choiceLabel(options, String(value)) : String(value);
  return (
    <span className="fs-choice-grid-cell">
      {inherited ? null : <span>{shown}</span>}
      {inherited}
    </span>
  );
}

/** One table of an answer: its own columns, rows and cells (the answer's own, or a section's). */
type GridTableSource = {
  cells: ReadonlyMap<string, ChoiceGridCell>;
  columns: ChoiceGridColumn[];
  emptyText: string;
  groupHeader: string;
  key: string;
  rowHeader: string;
  rows: ChoiceGridRow[];
  /** A column whose mode toggle is drawn on the section heading, not in its header. */
  modeColumn: string;
  /** Width shares in percent of the row header and the group column (0: automatic). */
  rowHeaderWidth: number;
  groupWidth: number;
};

function tableClass(grouped: boolean, sized: boolean): string {
  return ["fs-table fs-choice-grid", grouped ? "fs-choice-grid-grouped" : "", sized ? "fs-choice-grid-sized" : ""].filter(Boolean).join(" ");
}

function cellClass(column: ChoiceGridColumn): string | undefined {
  return column.align === "center" ? "fs-choice-grid-center" : undefined;
}

function rowClass(groupOpen: boolean, expandable: boolean, expanded: boolean): string | undefined {
  const classes = [groupOpen ? "fs-choice-grid-group-open" : "", expandable ? "fs-choice-grid-expandable" : "", expanded ? "is-selected" : ""].filter(Boolean);
  return classes.length ? classes.join(" ") : undefined;
}

function GridTable({
  changes,
  chosen,
  columnModes,
  data,
  declaration,
  disabled,
  expanded,
  loadingChildren,
  modeOn,
  onAction,
  onChange,
  onColumnMode,
  onExpand,
  onOpenItem,
  onToggle,
  expandedRow,
  onlyChanges,
  openLocked,
  search,
  source,
  title,
}: Readonly<{
  changes: ReadonlyMap<string, boolean | string>;
  /** The values the answer's choice cells hold now; a `shown_if_chosen` column needs its id among them. */
  chosen: ReadonlySet<string>;
  columnModes: ReadonlySet<string>;
  data: ChoiceGridData;
  declaration: ChoiceGridDeclaration;
  disabled: boolean;
  expanded: ReadonlySet<string>;
  loadingChildren: ReadonlySet<string>;
  modeOn: boolean;
  onAction: (action: ChoiceGridAction, scope: ActionScope, subject: string) => void;
  onChange: (row: ChoiceGridRow, column: ChoiceGridColumn, value: boolean | string) => void;
  onColumnMode: (column: ChoiceGridColumn) => void;
  /** Opens another item of the list (a row's `open_item`); absent outside a list. */
  onOpenItem?: (row: ChoiceGridRow) => void;
  onToggle: (row: ChoiceGridRow) => void;
  /** The row expanded now (`section:row`), whose `expands` sections are shown. */
  expandedRow: string;
  /** Expands a row (or folds it when it is the expanded one). */
  onExpand: (row: ChoiceGridRow) => void;
  /** Keep only rows holding their own value or a change (and the rows above them). */
  onlyChanges: boolean;
  /** Unsaved changes keep the rows' `open_item` buttons disabled. */
  openLocked: boolean;
  search: string;
  source: GridTableSource;
  title: string;
}>) {
  const { t } = useI18n();
  // A section's rows are drawn flat, in the module's order; the answer's own may form a tree.
  const rows = source.key
    ? source.rows.map((row) => ({ depth: 0, row }))
    : visibleRows(source.rows, expanded, search, onlyChanges ? (row) => rowChanged(row, source.cells, changes, source.key, source.columns) : undefined);
  const filtering = Boolean(search.trim()) || onlyChanges;
  const columns = source.columns.filter((column) => !column.shownIfChosen || chosen.has(column.id) || columnModes.has(column.id));
  const grouped = source.rows.some((row) => row.group);
  // A tree: every row keeps the toggle's room, so labels of one level line up.
  const tree = !source.key && source.rows.some((row) => rowHasChildren(source.rows, row));
  const spans = new Map(groupSpans(rows.map(({ row }) => row)).map(({ row, span }) => [row.id, span]));
  const actionsOf = (offered: string[], placement: "column" | "row") =>
    offeredActions(declaration.actions, offered, placement, modeOn).map((action) => withActionTexts(action, data.actionTexts));
  if (!rows.length) {
    return (
      <div className="fs-table-state">
        <strong>
          {filtering
            ? t("react.settings.choice_grid_no_matches", "No rows match your search.")
            : source.emptyText || t("react.settings.choice_grid_empty", "Nothing to show yet.")}
        </strong>
      </div>
    );
  }
  return (
    <div className="fs-table-scroll">
      <table aria-label={title} className={tableClass(grouped, Boolean(source.rowHeaderWidth || source.groupWidth || columns.some((column) => column.width)))}>
        <thead>
          <tr>
            {grouped ? <th scope="col" style={source.groupWidth ? { width: `${source.groupWidth}%` } : undefined}>{source.groupHeader}</th> : null}
            <th scope="col" style={source.rowHeaderWidth ? { width: `${source.rowHeaderWidth}%` } : undefined}>{source.rowHeader}</th>
            {columns.map((column) => {
              const columnModeOn = columnModes.has(column.id);
              return (
                <th className={cellClass(column)} key={column.id} scope="col" style={column.width ? { width: `${column.width}%` } : undefined}>
                  <span className="fs-choice-grid-heading">
                    <span title={column.description || undefined}>{column.label}</span>
                    {column.description ? <span className="sr-only">{column.description}</span> : null}
                    {column.modeLabel && column.id !== source.modeColumn ? (
                      <button
                        aria-pressed={columnModeOn}
                        className={columnModeOn ? "fs-button sm primary" : "fs-button sm ghost"}
                        disabled={disabled}
                        onClick={() => onColumnMode(column)}
                        type="button"
                      >
                        {column.modeLabel}
                        <span className="sr-only">{`: ${column.label}`}</span>
                      </button>
                    ) : null}
                    <ActionButtons
                      actions={actionsOf(column.actions, "column")}
                      disabled={disabled}
                      label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: column.label })}
                      onAction={(action) => onAction(action, { column: column.id }, column.label)}
                    />
                  </span>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ depth, row }, index) => {
            const parent = !source.key && rowHasChildren(source.rows, row);
            const open = expanded.has(row.id) || filtering;
            const span = spans.get(row.id) ?? 1;
            const groupEnds = index + 1 >= rows.length || rows[index + 1].row.group !== row.group;
            return (
              <tr
                aria-level={source.key ? undefined : depth + 1}
                className={rowClass(grouped && !groupEnds, row.expands.length > 0, expandedRow === `${source.key}:${row.id}`)}
                key={row.id}
                {...(row.expands.length
                  ? {
                      "aria-expanded": expandedRow === `${source.key}:${row.id}`,
                      "data-clickable": true,
                      onClick: (event: ReactMouseEvent<HTMLTableRowElement>) => {
                        // A click on the row's own controls (a choice, a button) is theirs.
                        if (disabled || (event.target as Element).closest("a, button, input, select, textarea, [role='combobox'], [role='listbox'], [role='option']")) return;
                        onExpand(row);
                      },
                      onKeyDown: (event: ReactKeyboardEvent<HTMLTableRowElement>) => {
                        if (!disabled && event.key === "Enter" && event.target === event.currentTarget) onExpand(row);
                      },
                      tabIndex: 0,
                      title: row.expandHint || row.expandLabel || undefined,
                    }
                  : {})}
              >
                {grouped ? (
                  <td className="fs-choice-grid-group">{span > 0 ? row.group : null}</td>
                ) : null}
                <th className="fs-choice-grid-row" data-depth={tree ? depth : undefined} scope="row" style={{ "--fs-choice-grid-depth": depth } as CSSProperties}>
                  <span className="fs-choice-grid-heading">
                    {parent ? (
                      <button
                        aria-expanded={open}
                        aria-label={
                          open
                            ? t("react.settings.choice_grid_collapse", "Collapse {name}", { name: row.label })
                            : t("react.settings.choice_grid_expand", "Expand {name}", { name: row.label })
                        }
                        className="fs-icon-button"
                        disabled={filtering || loadingChildren.has(row.id)}
                        onClick={() => onToggle(row)}
                        type="button"
                      >
                        {open ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
                      </button>
                    ) : tree ? (
                      <span aria-hidden="true" className="fs-choice-grid-toggle-space" />
                    ) : null}
                    <span className="fs-user-copy">
                      {grouped ? <span className="fs-choice-grid-row-label">{row.label}</span> : <strong>{row.label}</strong>}
                      {row.description ? <span>{row.description}</span> : null}
                    </span>
                    <RowBadges badges={row.badges} />
                    {row.expands.length ? <Pencil aria-hidden="true" className="fs-choice-grid-row-hint" /> : null}
                    {loadingChildren.has(row.id) ? <DsLoader variant="orbit-inline" /> : null}
                    {row.openItem && onOpenItem ? (
                      <button className="fs-button sm ghost" disabled={disabled || openLocked} onClick={() => onOpenItem(row)} type="button">
                        {row.openLabel || row.label}
                        <span className="sr-only">{`: ${row.label}`}</span>
                      </button>
                    ) : null}
                    <ActionButtons
                      actions={actionsOf(row.actions, "row")}
                      disabled={disabled}
                      label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: row.label })}
                      onAction={(action) => onAction(action, { row: row.id }, row.label)}
                    />
                  </span>
                </th>
                {columns.map((column) => {
                  const key = cellKey(row.id, column.id, source.key);
                  const cell = source.cells.get(key);
                  const value = changes.has(key) ? (changes.get(key) as boolean | string) : cell?.value ?? "";
                  const changed = changes.has(key);
                  return (
                    <td className={[cellClass(column), changed ? "is-changed" : ""].filter(Boolean).join(" ") || undefined} key={column.id}>
                      <span className="fs-choice-grid-cell-line">
                        <GridCellView
                          cell={cell}
                          column={column}
                          editable={Boolean(cell) && !disabled && cellEditable(cell as ChoiceGridCell, row, column, modeOn || columnModes.has(column.id))}
                          inheritedLabel={cell ? inheritedText(data, source.rows, source.cells, changes, source.key, row, column.id) : ""}
                          lockedLook={Boolean(data.mode?.confirm)}
                          onChange={(next) => onChange(row, column, next)}
                          options={cell ? data.choices[cell.options] ?? [] : []}
                          row={row}
                          value={value}
                        />
                      </span>
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * A section drawn as a checklist: one line per row group, its label once, then the
 * ticks of the section's first column, each labelled with its row. A group without
 * rows is never drawn.
 */
function GridChecklist({
  changes,
  disabled,
  modeOn,
  onChange,
  section,
}: Readonly<{
  changes: ReadonlyMap<string, boolean | string>;
  disabled: boolean;
  modeOn: boolean;
  onChange: (row: ChoiceGridRow, column: ChoiceGridColumn, value: boolean | string) => void;
  section: ChoiceGridSection;
}>) {
  const { t } = useI18n();
  const column = section.columns[0];
  const groups = rowGroups(section.rows.filter((row) => column && section.cells.has(cellKey(row.id, column.id, section.key))));
  if (!column || !groups.length) {
    return (
      <div className="fs-table-state">
        <strong>{section.emptyText || t("react.settings.choice_grid_empty", "Nothing to show yet.")}</strong>
      </div>
    );
  }
  return (
    <div className="fs-choice-grid-checklist">
      {groups.map((group) => (
        <div aria-label={group.label || section.title} className="fs-choice-grid-checklist-line" key={`${group.label}-${group.rows[0].id}`} role="group">
          {group.label ? <span className="fs-choice-grid-checklist-group">{group.label}</span> : null}
          <span className="fs-choice-grid-checklist-ticks">
            {group.rows.map((row) => {
              const key = cellKey(row.id, column.id, section.key);
              const cell = section.cells.get(key) as ChoiceGridCell;
              const value = changes.has(key) ? changes.get(key) : cell.value;
              const editable = !disabled && cellEditable(cell, row, column, modeOn);
              return (
                <span
                  className={`fs-choice-grid-checklist-tick${editable ? "" : " is-readonly"}${changes.has(key) ? " is-changed" : ""}`}
                  key={row.id}
                  title={row.description || undefined}
                >
                  <DsCheckbox checked={value === true} disabled={!editable} onChange={(next) => onChange(row, column, next)}>
                    {row.label}
                  </DsCheckbox>
                </span>
              );
            })}
          </span>
        </div>
      ))}
    </div>
  );
}

function readFolded(key: string): Set<string> {
  try {
    const stored: unknown = JSON.parse(globalThis.sessionStorage?.getItem(key) ?? "[]");
    return new Set(Array.isArray(stored) ? stored.filter((item): item is string => typeof item === "string") : []);
  } catch {
    return new Set();
  }
}

/** One grid: loads its data, keeps the changed cells until Save, runs its actions. */
function GridSection({
  declaration,
  header,
  item,
  modeOn,
  headingActions,
  onChanged,
  onDirty,
  onOpenItem,
  onPageTexts,
}: Readonly<{
  declaration: ChoiceGridDeclaration;
  /** Buttons drawn on the grid's own heading (an open item's actions beside a list). */
  headingActions?: ReactNode;
  /** Told whether the grid holds unsaved changes (a list beside it asks before switching). */
  onDirty?: (dirty: boolean) => void;
  /** Shown above the grid of an open item (its name and a way back). */
  header?: ReactNode;
  item?: ChoiceGridItem;
  modeOn: boolean;
  /** Called after a save or an action, whatever its outcome (the list may show the item). */
  onChanged?: () => void;
  /** Opens another item of the list in place of this one (a row's `open_item`). */
  onOpenItem?: (id: string, label: string) => void;
  onPageTexts: (texts: ChoiceGridPageTexts) => void;
}>) {
  const { t } = useI18n();
  const searchId = useId();
  const [folded, setFolded] = useState<Set<string>>(new Set());
  // The row whose `expands` sections are shown, as `[section, row]` JSON; one at a time.
  const [expandedRow, setExpandedRow] = useState("");
  const [data, setData] = useState<ChoiceGridData | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [message, setMessage] = useState<Message | null>(null);
  const [changes, setChanges] = useState<Map<string, boolean | string>>(new Map());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [loadingChildren, setLoadingChildren] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState("");
  const [saving, setSaving] = useState(false);
  const [reloads, setReloads] = useState(0);
  const [fieldValues, setFieldValues] = useState<Record<string, ChoiceGridFieldValue>>({});
  const [gridMode, setGridMode] = useState(false);
  const [confirmingSave, setConfirmingSave] = useState<{ option: string } | null>(null);
  const [columnModes, setColumnModes] = useState<Set<string>>(new Set());
  const [onlyChanges, setOnlyChanges] = useState(false);
  // The grid's own mode, when the answer asks before it turns on.
  const [confirmingMode, setConfirmingMode] = useState(false);
  const [typedConfirmation, setTypedConfirmation] = useState("");
  const cancelModeRef = useRef<HTMLButtonElement | null>(null);
  // A choice whose value asks first: the change waits here until it is confirmed.
  const [confirmingChoice, setConfirmingChoice] = useState<{
    column: ChoiceGridColumn;
    question: string;
    row: ChoiceGridRow;
    section: string;
    value: string;
  } | null>(null);
  const tokens = useMemo(() => ({ item: item?.id ?? "" }), [item?.id]);
  const dataPath = resolveGridPath(declaration.dataPath, tokens);

  // A load runs when its path changes or a reload is asked, never because the
  // translations were read again: that would drop the unsaved changes and modes.
  const textRef = useRef(t);
  useEffect(() => {
    textRef.current = t;
  }, [t]);
  const load = useCallback(
    async (isCurrent: () => boolean) => {
      if (!dataPath) return;
      setLoading(true);
      setLoadError("");
      try {
        const next = normalizeGridData(await fetchJson<unknown>(dataPath));
        if (!isCurrent()) return;
        setData(next);
        setChanges(new Map());
        setFieldValues(initialFieldValues(next.fields));
        setGridMode(false);
        setColumnModes(new Set());
        setExpanded(new Set(next.rows.filter((row) => row.expanded).map((row) => row.id)));
        setFolded(new Set(next.sections.filter((section) => section.collapsed).map((section) => section.key)));
        setUnavailable(null);
        onPageTexts(next.page);
      } catch (error) {
        if (!isCurrent()) return;
        if (isFeatureNotEntitled(error)) {
          setUnavailable(error instanceof Error ? error.message : "");
        } else {
          setLoadError(errorText(error, textRef.current("react.settings.failed_to_load_this_settings_area", "Failed to load this settings area.")));
        }
      } finally {
        if (isCurrent()) setLoading(false);
      }
    },
    [dataPath, onPageTexts],
  );

  useEffect(() => {
    let current = true;
    ignoreAsyncResult(load(() => current));
    return () => {
      current = false;
    };
  }, [load, reloads]);

  const reload = () => {
    setReloads((value) => value + 1);
    onChanged?.();
  };
  const actions = useGridActions({
    onDone: () => reload(),
    setMessage,
  });
  const loaderShown = useLoaderDelay(loading && !data);
  const effectiveMode = modeOn || gridMode;
  const shownFields = (data?.fields ?? []).filter((field) => fieldShown(field, effectiveMode, columnModes, fieldValues));
  const changedFields = shownFields.filter((field) => field.editable && !sameValue(fieldValues[field.key], field.value)).length;
  // A column in its mode is a change too: only Discard or Save ends it.
  const dirty = changes.size > 0 || changedFields > 0 || columnModes.size > 0;
  const busy = saving || actions.busy || loading;
  useEffect(() => {
    onDirty?.(dirty);
  }, [dirty, onDirty]);

  function changeField(field: ChoiceGridFormField, value: ChoiceGridFieldValue) {
    if (!data) return;
    const effect = fieldEffect(field, value);
    const values = { ...fieldValues, ...(effect?.fields ?? {}), [field.key]: value };
    setMessage(null);
    setFieldValues(values);
    if (effect?.cells.length) setChanges((current) => effectChanges({ ...data, fields: [field] }, values, current));
  }

  function toggleGridMode(confirmed = false) {
    if (!data) return;
    if (!gridMode && !confirmed && data.mode?.confirm) {
      setTypedConfirmation("");
      setConfirmingMode(true);
      return;
    }
    if (gridMode) {
      // Leaving the mode drops what only the mode allowed: mode-gated fields and edited cells.
      const values = { ...fieldValues };
      for (const field of data.fields) if (field.modeGated) values[field.key] = field.value;
      setFieldValues(values);
      setChanges(effectChanges(data, values, new Map()));
    }
    setMessage(null);
    setGridMode((value) => !value);
  }

  function toggleColumnMode(column: ChoiceGridColumn) {
    if (!data) return;
    if (columnModes.has(column.id)) {
      // Leaving a column's mode drops what only it allowed: its edited cells and its
      // fields. What the chosen values set in it (their effects) is set again.
      setChanges((current) => {
        const kept = new Map([...current].filter(([key]) => changeTarget(key).column !== column.id));
        const only = new Set([column.id]);
        const next = effectChanges(data, fieldValues, kept, only);
        for (const effect of changedCellEffects(data, kept)) applyEffect(data, next, effect, only);
        return next;
      });
      setFieldValues((current) => {
        const values = { ...current };
        for (const field of data.fields) if (field.columnMode === column.id) values[field.key] = field.value;
        return values;
      });
    }
    setMessage(null);
    setColumnModes((current) => {
      const next = new Set(current);
      if (next.has(column.id)) next.delete(column.id);
      else next.add(column.id);
      return next;
    });
  }

  function discard() {
    setChanges(new Map());
    setFieldValues(initialFieldValues(data?.fields ?? []));
    setGridMode(false);
    setColumnModes(new Set());
  }

  async function loadChildren(row: ChoiceGridRow) {
    const base = declaration.childrenPath ? resolveGridPath(declaration.childrenPath, tokens) : null;
    if (!base || !data || data.rows.some((candidate) => candidate.parent === row.id)) return;
    setLoadingChildren((current) => new Set(current).add(row.id));
    try {
      const payload = await fetchJson<unknown>(`${base}?parent=${encodeURIComponent(row.id)}`);
      setData((current) => (current ? mergeGridData(current, payload) : current));
    } catch (error) {
      setMessage({ text: errorText(error, t("react.settings.choice_grid_children_failed", "The rows under {name} could not be loaded.", { name: row.label })), tone: "danger" });
    } finally {
      setLoadingChildren((current) => {
        const next = new Set(current);
        next.delete(row.id);
        return next;
      });
    }
  }

  function toggle(row: ChoiceGridRow) {
    const opening = !expanded.has(row.id);
    setExpanded((current) => {
      const next = new Set(current);
      if (opening) next.add(row.id);
      else next.delete(row.id);
      return next;
    });
    if (opening) ignoreAsyncResult(loadChildren(row));
  }

  function change(section: string, row: ChoiceGridRow, column: ChoiceGridColumn, value: boolean | string, confirmed = false) {
    const key = cellKey(row.id, column.id, section);
    const cells = section ? data?.sections.find((candidate) => candidate.key === section)?.cells : data?.cells;
    const cell = cells?.get(key);
    const original = cell?.value;
    const question = !confirmed && cell?.kind === "choice" && typeof value === "string" ? cell.confirm[value] : "";
    if (question) {
      setConfirmingChoice({ column, question, row, section, value: value as string });
      return;
    }
    setMessage(null);
    setChanges((current) => {
      const next = new Map(current);
      if (value === original) next.delete(key);
      else next.set(key, value);
      // A choice with effects sets the cells they name at once, as a field's do.
      if (data && cell?.kind === "choice" && typeof value === "string") applyEffect(data, next, cell.effects[value]);
      return next;
    });
    // ... and the field values they name (a name to start from, say).
    const named = cell?.kind === "choice" && typeof value === "string" ? cell.effects[value]?.fields : undefined;
    if (named && Object.keys(named).length) setFieldValues((current) => ({ ...current, ...named }));
  }

  function requestSave(option = "") {
    const missing = shownFields.find((field) => field.editable && field.required && fieldValueEmpty(fieldValues[field.key]));
    if (missing) {
      setMessage({ text: t("react.settings.row_action_field_required", "Fill in {field}.", { field: missing.label }), tone: "danger" });
      return;
    }
    const asks =
      data?.saveConfirm &&
      (!data.saveConfirmWhen || sectionAllHold(data, data.saveConfirmWhen, changes)) &&
      conditionHolds(data.saveConfirmFieldWhen, fieldValues);
    if (asks) setConfirmingSave({ option });
    else ignoreAsyncResult(save(option));
  }

  async function save(option = "") {
    const target = declaration.savePath ? resolveGridPath(declaration.savePath, tokens) : null;
    setConfirmingSave(null);
    if (!target || !dirty || saving) return;
    const body: Record<string, unknown> = {
      revision: data?.revision ?? "",
      changes: [...changes.entries()].map(([key, value]) => {
        const { column, row, section } = changeTarget(key);
        return section ? { section, row, column, value } : { row, column, value };
      }),
    };
    const sources = [data?.columns ?? [], ...(data?.sections ?? []).map((section) => section.columns)];
    if (sources.some((columns) => columns.some((column) => column.modeLabel))) body.column_modes = [...columnModes];
    if (data?.fields.length) {
      body.fields = Object.fromEntries(shownFields.map((field) => [field.key, fieldValues[field.key] ?? field.value]));
    }
    if (data?.mode) body.mode = gridMode;
    if (option) body.option = option;
    setSaving(true);
    setMessage(null);
    try {
      const answer = await fetchJson<unknown>(target, { method: "PUT", body: JSON.stringify(body) });
      setMessage({ text: saveAnswerNotice(answer) || t("react.settings.choice_grid_saved", "Changes saved."), tone: "success" });
    } catch (error) {
      setMessage({ text: errorText(error, t("react.settings.choice_grid_save_failed", "The changes were not saved.")), tone: "danger" });
    } finally {
      setSaving(false);
      reload();
    }
  }

  if (unavailable !== null) {
    return <RegisteredPageUnavailable description={unavailable} />;
  }

  const title = data?.title || declaration.title;
  const description = data?.description || declaration.description;
  // A text field the answer names as its title is edited in the heading itself.
  const titleField = data?.fields.find((field) => field.key === data.titleField && field.type === "text" && field.editable) ?? null;
  const backLink = data?.back ? (
    <AppLink className="fs-button ghost" path={data.back.path}>
      <ArrowLeft aria-hidden="true" />
      {data.back.label}
    </AppLink>
  ) : null;
  const notices = (data?.notices ?? []).filter(
    (notice) =>
      (!notice.modeGated || effectiveMode) && (!notice.columnMode || columnModes.has(notice.columnMode)) && conditionHolds(notice.visibleWhen, fieldValues),
  );
  const saveOptions = (data?.saveOptions ?? []).filter((option) => (!option.modeGated || effectiveMode) && conditionHolds(option.visibleWhen, fieldValues));
  const gridActions = data
    ? offeredActions(declaration.actions, data.actions, "grid", modeOn).map((action) => withActionTexts(action, data.actionTexts))
    : [];
  const chosen = data ? chosenValues(data, changes) : new Set<string>();
  const sectioned = Boolean(data?.sections.length);
  // Fields of a column's mode are drawn under the table holding that column.
  const columnFields = (columns: readonly ChoiceGridColumn[]) => {
    const ids = new Set(columns.map((column) => column.id));
    const fields = (data?.fields ?? []).filter((field) => field.columnMode && ids.has(field.columnMode));
    return fields.length && data ? (
      <GridFields
        columnModes={columnModes}
        disabled={busy}
        fields={fields}
        idPrefix={`${searchId}-${fields[0].columnMode}`}
        modeOn={effectiveMode}
        onChange={changeField}
        values={fieldValues}
      />
    ) : null;
  };
  const table = (source: GridTableSource, label: string) =>
    data ? (
      <GridTable
        changes={changes}
        chosen={chosen}
        columnModes={columnModes}
        data={data}
        declaration={declaration}
        disabled={busy}
        expanded={expanded}
        loadingChildren={loadingChildren}
        modeOn={effectiveMode}
        onAction={(action, scope, subject) => actions.request(action, { ...scope, item: item?.id }, subject)}
        onChange={(row, column, value) => change(source.key, row, column, value)}
        onColumnMode={toggleColumnMode}
        onOpenItem={onOpenItem ? (row) => onOpenItem(row.openItem, row.label) : undefined}
        onlyChanges={source.key ? false : onlyChanges}
        onToggle={toggle}
        expandedRow={expandedRow ? `${(JSON.parse(expandedRow) as [string, string]).join(":")}` : ""}
        onExpand={(row) => {
          const key = JSON.stringify([source.key, row.id]);
          setExpandedRow((current) => (current === key ? "" : key));
        }}
        openLocked={dirty}
        search={source.key ? "" : search}
        source={source}
        title={label}
      />
    ) : null;
  // The answer's mode toggle, on the panel heading or on the section that asks for it.
  const modeButton = data?.mode ? (
    <button
      aria-pressed={gridMode}
      className={gridMode ? "fs-button sm primary" : "fs-button sm"}
      disabled={busy}
      onClick={() => toggleGridMode()}
      title={data.mode.description || undefined}
      type="button"
    >
      {data.mode.label}
    </button>
  ) : null;
  const modeOnSection = Boolean(data?.sections.some((section) => section.modeToggle));
  const toggleFolded = (key: string) =>
    setFolded((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  let body: ReactNode = null;
  if (loaderShown) {
    body = <article className="fs-card fs-table-card"><div className="fs-table-state"><DsLoader variant="wide-block" /></div></article>;
  } else if (data && sectioned) {
    const expandable = expandableSections(data);
    const [expandedSection, expandedId] = expandedRow ? (JSON.parse(expandedRow) as [string, string]) : ["", ""];
    const shownByRow = new Set(
      data.sections.find((section) => section.key === expandedSection)?.rows.find((row) => row.id === expandedId)?.expands ?? [],
    );
    body = data.sections.filter((section) => !expandable.has(section.key) || shownByRow.has(section.key)).map((section) => {
      const isFolded = section.collapsible && folded.has(section.key);
      const heading = section.collapsible ? (
        <button aria-expanded={!isFolded} className="fs-choice-grid-fold" onClick={() => toggleFolded(section.key)} type="button">
          {isFolded ? <ChevronRight aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
          <span className="fs-panel-title">{section.title || title}</span>
        </button>
      ) : section.title ? (
        <h3 className="fs-panel-title">{section.title}</h3>
      ) : null;
      const content =
        section.layout === "checklist" ? (
          <GridChecklist changes={changes} disabled={busy} modeOn={effectiveMode} onChange={(row, column, value) => change(section.key, row, column, value)} section={section} />
        ) : (
          <article className="fs-card fs-table-card">{table(section, section.title || title)}</article>
        );
      // A column's mode drawn on the heading: a clear on/off button, its hint and
      // fields (a name the Save needs) above the table while it is on.
      const modeColumn = section.modeColumn ? section.columns.find((column) => column.id === section.modeColumn && column.modeLabel) : undefined;
      const modeColumnOn = Boolean(modeColumn && columnModes.has(modeColumn.id));
      // Off: a button that turns the column's mode on. On: a badge, not a button —
      // the mode ends with Discard changes or after a save, never by a stray click.
      const columnToggle = modeColumn ? (
        modeColumnOn ? (
          <span aria-live="polite" className="fs-button fs-choice-grid-mode-on" role="status" title={modeColumn.description || undefined}>
            <Check aria-hidden="true" />
            {modeColumn.modeOnLabel || modeColumn.modeLabel}
          </span>
        ) : (
          <button className="fs-button primary" disabled={busy} onClick={() => toggleColumnMode(modeColumn)} title={modeColumn.description || undefined} type="button">
            <Pencil aria-hidden="true" />
            {modeColumn.modeLabel}
          </button>
        )
      ) : null;
      return (
        <div className="fs-choice-grid-section" key={section.key}>
          {heading || section.description || section.modeToggle || columnToggle ? (
            <div className="fs-choice-grid-section-heading">
              <div className="fs-panel-heading">
                {heading}
                {section.modeToggle ? modeButton : null}
                {columnToggle}
              </div>
              {section.description && !isFolded ? <p className="fs-ink-secondary">{section.description}</p> : null}
              {modeColumnOn && modeColumn?.description ? <DsAlert title={modeColumn.description} tone="neutral" /> : null}
            </div>
          ) : null}
          {isFolded || !modeColumnOn ? null : columnFields(section.columns)}
          {isFolded ? null : content}
          {isFolded || modeColumnOn ? null : columnFields(section.columns)}
        </div>
      );
    });
  } else if (data) {
    body = (
      <>
        <article className="fs-card fs-table-card">
          {table({ cells: data.cells, columns: data.columns, emptyText: data.emptyText, groupHeader: "", key: "", rowHeader: data.rowHeader, rows: data.rows, modeColumn: "", rowHeaderWidth: 0, groupWidth: 0 }, title)}
        </article>
        {columnFields(data.columns)}
      </>
    );
  }
  return (
    <section aria-label={title} className="fs-panel-group">
      {header}
      {backLink ? <div className="fs-panel-heading">{backLink}</div> : null}
      <div className="fs-panel-heading">
        <div className="fs-choice-grid-title-block">
          {titleField ? (
            <input
              aria-label={titleField.label}
              className="fs-input fs-choice-grid-title-input"
              disabled={busy}
              onChange={(event) => changeField(titleField, event.target.value)}
              required={titleField.required}
              value={String(fieldValues[titleField.key] ?? titleField.value)}
            />
          ) : (
            <h2 className="fs-panel-title">{title}</h2>
          )}
          {description ? <p>{description}</p> : null}
          {data?.status ? <p className="fs-ink-secondary fs-choice-grid-status">{data.status}</p> : null}
        </div>
        <span className="fs-footer-actions">
          {headingActions}
          {data?.mode && !modeOnSection ? (
            <button
              aria-pressed={gridMode}
              className={gridMode ? "fs-button primary" : "fs-button"}
              disabled={busy}
              onClick={() => toggleGridMode()}
              title={data.mode.description || undefined}
              type="button"
            >
              {data.mode.label}
            </button>
          ) : null}
          <ActionButtons
            actions={gridActions}
            disabled={busy || dirty}
            label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: title })}
            onAction={(action) => actions.request(action, { item: item?.id }, title)}
          />
        </span>
      </div>
      {data ? (
        <GridFields
          columnModes={columnModes}
          disabled={busy}
          fields={data.fields.filter((field) => !field.columnMode && field.key !== titleField?.key)}
          idPrefix={searchId}
          modeOn={effectiveMode}
          onChange={changeField}
          values={fieldValues}
        />
      ) : null}
      {notices.map((notice) => (
        <DsAlert key={notice.text} title={notice.text} tone={notice.tone === "warning" ? "warning" : "neutral"} />
      ))}
      {data && !sectioned && data.searchable && data.rows.length > 0 ? (
        <div className="fs-table-toolbar fs-choice-grid-toolbar">
          <div className="fs-field">
            <label className="sr-only" htmlFor={searchId}>{t("react.settings.choice_grid_search", "Search rows")}</label>
            <input
              className="fs-input"
              id={searchId}
              onChange={(event) => setSearch(event.target.value)}
              placeholder={data.searchPlaceholder || t("react.settings.choice_grid_search", "Search rows")}
              type="search"
              value={search}
            />
          </div>
          {data.changesFilterLabel ? (
            <DsCheckbox checked={onlyChanges} onChange={setOnlyChanges}>
              {data.changesFilterLabel}
            </DsCheckbox>
          ) : null}
        </div>
      ) : null}
      {loadError ? <DsAlert title={loadError} tone="warning" /> : null}
      {message ? <DsAlert title={message.text} tone={message.tone} /> : null}
      {body}
      {dirty ? (
        <div className="fs-footer-actions fs-choice-grid-savebar" role="status">
          <span className="fs-ink-secondary">{t("react.settings.choice_grid_unsaved", "{count} unsaved changes", { count: changes.size + changedFields + columnModes.size })}</span>
          <button className="fs-button" disabled={saving} onClick={discard} type="button">
            {t("react.settings.choice_grid_discard", "Discard changes")}
          </button>
          {saveOptions.map((option) => (
            <button className="fs-button" disabled={saving} key={option.key} onClick={() => requestSave(option.key)} type="button">
              {option.label}
            </button>
          ))}
          <Button busy={saving} busyLabel={t("react.settings.saving", "Saving…")} onClick={() => requestSave()} type="button" variant="primary">
            {t("react.settings.choice_grid_save", "Save changes")}
          </Button>
        </div>
      ) : null}
      <DsDialog
        busy={saving}
        closeLabel={t("react.settings.close_action_confirmation", "Close confirmation")}
        description={data?.saveConfirm ?? ""}
        eyebrow={t("shell.nav.settings", "Settings")}
        footer={
          <>
            <button className="fs-button" disabled={saving} onClick={() => setConfirmingSave(null)} type="button">
              {t("common.cancel", "Cancel")}
            </button>
            <Button busy={saving} onClick={() => ignoreAsyncResult(save(confirmingSave?.option ?? ""))} type="button" variant="primary">
              {t("react.settings.choice_grid_save", "Save changes")}
            </Button>
          </>
        }
        onClose={() => setConfirmingSave(null)}
        open={Boolean(confirmingSave)}
        title={t("react.settings.choice_grid_save", "Save changes")}
        variant="confirm"
      />
      <DsDialog
        closeLabel={t("react.settings.close_action_confirmation", "Close confirmation")}
        description={data?.mode?.confirmTone === "danger" ? "" : data?.mode?.confirm ?? ""}
        eyebrow={t("shell.nav.settings", "Settings")}
        footer={
          <>
            <button className="fs-button" onClick={() => setConfirmingMode(false)} ref={cancelModeRef} type="button">
              {t("common.cancel", "Cancel")}
            </button>
            <Button
              disabled={Boolean(data?.mode?.confirmTypeToContinue) && typedConfirmation !== data?.mode?.confirmTypeToContinue}
              onClick={() => {
                setConfirmingMode(false);
                toggleGridMode(true);
              }}
              type="button"
              variant={data?.mode?.confirmTone === "danger" ? "danger" : "primary"}
            >
              {data?.mode?.confirmActionLabel || t("react.settings.choice_grid_continue", "Continue")}
            </Button>
          </>
        }
        initialFocusRef={cancelModeRef}
        onClose={() => setConfirmingMode(false)}
        open={confirmingMode}
        title={data?.mode?.confirmTitle || data?.mode?.label || ""}
        variant="confirm"
      >
        {data?.mode?.confirmTone === "danger" ? <DsAlert title={data.mode.confirm} tone="danger" /> : null}
        {data?.mode?.confirmTypeToContinue ? (
          <label className="fs-field">
            <span className="fs-field-label">
              {t("react.settings.choice_grid_type_to_continue", "Type {text} to continue", { text: data.mode.confirmTypeToContinue })}
            </span>
            <input
              autoComplete="off"
              className="fs-input"
              onChange={(event) => setTypedConfirmation(event.target.value)}
              value={typedConfirmation}
            />
          </label>
        ) : null}
      </DsDialog>
      <DsDialog
        closeLabel={t("react.settings.close_action_confirmation", "Close confirmation")}
        description={confirmingChoice?.question ?? ""}
        eyebrow={t("shell.nav.settings", "Settings")}
        footer={
          <>
            <button className="fs-button" onClick={() => setConfirmingChoice(null)} type="button">
              {t("common.cancel", "Cancel")}
            </button>
            <Button
              onClick={() => {
                const pending = confirmingChoice;
                setConfirmingChoice(null);
                if (pending) change(pending.section, pending.row, pending.column, pending.value, true);
              }}
              type="button"
              variant="danger"
            >
              {t("react.settings.choice_grid_continue", "Continue")}
            </Button>
          </>
        }
        onClose={() => setConfirmingChoice(null)}
        open={Boolean(confirmingChoice)}
        title={confirmingChoice ? confirmingChoice.row.label : ""}
        variant="confirm"
      />
      {actions.dialogs}
      <ChoiceGridLeaveGuard dirty={dirty} />
    </section>
  );
}

/** A grid behind a list of items: the list, an add action, and each item's own grid. */
function GridListSection({
  declaration,
  modeOn,
  onPageTexts,
}: Readonly<{
  declaration: ChoiceGridDeclaration;
  modeOn: boolean;
  onPageTexts: (texts: ChoiceGridPageTexts) => void;
}>) {
  const { t } = useI18n();
  const listPath = declaration.list?.listPath ?? "";
  const [listing, setListing] = useState<ChoiceGridList | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [message, setMessage] = useState<Message | null>(null);
  const [openItem, setOpenItem] = useState<ChoiceGridItem | null>(null);
  const [reloads, setReloads] = useState(0);
  const [search, setSearch] = useState("");
  const [filterValues, setFilterValues] = useState<Record<string, string>>({});
  const [detailDirty, setDetailDirty] = useState(false);
  const searchId = useId();
  const side = declaration.list?.layout === "side";
  // Folded groups are kept for the browser session; each group pages on its own.
  const foldKey = `fs-choice-grid-folded:${listPath}`;
  const [folded, setFolded] = useState<Set<string>>(() => readFolded(foldKey));
  const [pageOf, setPageOf] = useState<Record<string, number>>({});
  const toggleGroup = (label: string) =>
    setFolded((current) => {
      const next = new Set(current);
      if (next.has(label)) next.delete(label);
      else next.add(label);
      try {
        globalThis.sessionStorage?.setItem(foldKey, JSON.stringify([...next]));
      } catch {
        // Storage may be unavailable; folding still works for this page.
      }
      return next;
    });

  // A load runs when its path changes or a reload is asked, never because the
  // translations were read again: that would drop the unsaved changes and modes.
  const textRef = useRef(t);
  useEffect(() => {
    textRef.current = t;
  }, [t]);
  const load = useCallback(
    async (isCurrent: () => boolean) => {
      setLoading(true);
      setLoadError("");
      try {
        const next = normalizeGridList(await fetchJson<unknown>(listPath));
        if (!isCurrent()) return;
        setListing(next);
        setUnavailable(null);
        onPageTexts(next.page);
      } catch (error) {
        if (!isCurrent()) return;
        if (isFeatureNotEntitled(error)) {
          setUnavailable(error instanceof Error ? error.message : "");
        } else {
          setLoadError(errorText(error, textRef.current("react.settings.failed_to_load_this_settings_area", "Failed to load this settings area.")));
        }
      } finally {
        if (isCurrent()) setLoading(false);
      }
    },
    [listPath, onPageTexts],
  );

  useEffect(() => {
    let current = true;
    ignoreAsyncResult(load(() => current));
    return () => {
      current = false;
    };
  }, [load, reloads]);

  const reload = () => setReloads((value) => value + 1);
  // Beside the list, the first item opens at once; an item that left the list closes.
  useEffect(() => {
    if (!side || !listing) return;
    setOpenItem((current) => {
      if (current && listing.items.some((candidate) => candidate.id === current.id)) return current;
      return listing.items.find((candidate) => candidate.openable) ?? null;
    });
  }, [listing, side]);
  const texts: Record<string, ChoiceGridActionText> = listing?.actionTexts ?? {};
  const actions = useGridActions({
    onDone: (action, payload) => {
      reload();
      if (action.placement === "item") setOpenItem(null);
      const id = payload && typeof payload === "object" ? String((payload as Record<string, unknown>).id ?? "").trim() : "";
      if (action.opensItem && id) {
        const label = String((payload as Record<string, unknown>).label ?? "").trim() || id;
        setOpenItem({ actions: [], description: "", filterValues: {}, group: "", id, label, openable: true, values: {} });
      }
    },
    setMessage,
  });
  const loaderShown = useLoaderDelay(loading && !listing);

  if (unavailable !== null) {
    return <RegisteredPageUnavailable description={unavailable} />;
  }

  const itemActions = (item: ChoiceGridItem) =>
    offeredActions(declaration.actions, item.actions, "item", modeOn).map((action) => withActionTexts(action, texts));

  const inline = declaration.list?.openInline === true;
  let detail: ReactNode = null;
  if (openItem) {
    const current = listing?.items.find((candidate) => candidate.id === openItem.id) ?? openItem;
    detail = (
      <GridSection
        declaration={declaration}
        header={
          <>
            {message && !inline ? <DsAlert title={message.text} tone={message.tone} /> : null}
            {side ? null : (
            <div className="fs-panel-heading">
              {inline ? (
                <button className="fs-button ghost" onClick={() => setOpenItem(null)} type="button">
                  <X aria-hidden="true" />
                  {t("react.settings.choice_grid_close", "Close")}
                </button>
              ) : (
                <button className="fs-button ghost" onClick={() => setOpenItem(null)} type="button">
                  <ArrowLeft aria-hidden="true" />
                  {t("react.settings.choice_grid_back", "Back to the list")}
                </button>
              )}
              <ActionButtons
                actions={itemActions(current)}
                disabled={actions.busy}
                label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: current.label })}
                onAction={(action) => actions.request(action, { item: current.id }, current.label)}
              />
            </div>
            )}
            {side ? null : <h3 className="fs-panel-title">{current.label}</h3>}
            {side || !current.description ? null : <p className="fs-ink-secondary">{current.description}</p>}
            {inline ? null : actions.dialogs}
          </>
        }
        headingActions={
          side ? (
            <ActionButtons
              actions={itemActions(current)}
              disabled={actions.busy}
              label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: current.label })}
              onAction={(action) => actions.request(action, { item: current.id }, current.label)}
            />
          ) : undefined
        }
        item={current}
        key={current.id}
        modeOn={modeOn}
        onChanged={reload}
        onDirty={setDetailDirty}
        onOpenItem={(id, label) => setOpenItem({ actions: [], description: "", filterValues: {}, group: "", id, label, openable: true, values: {} })}
        onPageTexts={onPageTexts}
      />
    );
    if (!inline) return detail;
  }

  const title = listing?.title || declaration.title;
  const shownItems = listing ? matchingItems(listing.items, search, filterValues) : [];
  const listActions = listing
    ? offeredActions(declaration.actions, listing.actions, "list", modeOn).map((action) => withActionTexts(action, texts))
    : [];
  let body: ReactNode = null;
  if (loaderShown) {
    body = <div className="fs-table-state"><DsLoader variant="wide-block" /></div>;
  } else if (listing && !listing.items.length) {
    body = (
      <div className="fs-table-state">
        <strong>{listing.emptyText || declaration.list?.emptyText || t("react.settings.choice_grid_list_empty", "The list is empty.")}</strong>
      </div>
    );
  } else if (listing && !shownItems.length) {
    body = (
      <div className="fs-table-state">
        <strong>{t("react.settings.choice_grid_list_no_matches", "Nothing matches your search.")}</strong>
      </div>
    );
  } else if (listing) {
    // Beside an open item the list stays narrow: no action column (the open item's
    // heading carries its actions), one line per item, long names cut with a tooltip.
    const hasActions = !side && listing.items.some((item) => itemActions(item).length > 0);
    const groups = itemGroups(shownItems);
    const grouped = groups.some((group) => group.label);
    const renderItem = (item: ChoiceGridItem) => {
      const open = () => {
        if (actions.busy || openItem?.id === item.id) return;
        if (
          detailDirty &&
          !globalThis.confirm(t("react.settings.choice_grid_discard_question", "Discard the unsaved changes?"))
        ) {
          return;
        }
        setDetailDirty(false);
        setOpenItem(item);
      };
      return (
        <tr
          aria-current={openItem?.id === item.id ? "true" : undefined}
          className={openItem?.id === item.id ? "is-selected" : undefined}
          data-clickable={item.openable ? true : undefined}
          key={item.id}
          {...(item.openable
            ? {
                onClick: (event: ReactMouseEvent<HTMLTableRowElement>) => {
                  if ((event.target as Element).closest("a, button")) return;
                  open();
                },
                onKeyDown: (event: ReactKeyboardEvent<HTMLTableRowElement>) => {
                  if (event.key === "Enter" && event.target === event.currentTarget) open();
                },
                tabIndex: 0,
              }
            : {})}
        >
          <th scope="row" title={side ? [item.label, item.description].filter(Boolean).join(" — ") : undefined}>
            <span className="fs-user-copy">
              <strong>{item.label}</strong>
              {item.description ? <span>{item.description}</span> : null}
            </span>
          </th>
          {listing.columns.map((column) => (
            <td key={column.id}>{item.values[column.id] ?? ""}</td>
          ))}
          {hasActions ? (
            <td className="fs-table-action-cell">
              <ActionButtons
                actions={itemActions(item)}
                disabled={actions.busy}
                label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: item.label })}
                onAction={(action) => actions.request(action, { item: item.id }, item.label)}
              />
            </td>
          ) : null}
        </tr>
      );
    };
    const span = 1 + listing.columns.length + (hasActions ? 1 : 0);
    body = (
      <div className={side ? "fs-table-scroll fs-choice-grid-list-compact" : "fs-table-scroll"}>
        <table aria-label={title} className="fs-table">
          <thead>
            <tr>
              <th scope="col">{listing.itemHeader}</th>
              {listing.columns.map((column) => (
                <th key={column.id} scope="col">{column.label}</th>
              ))}
              {hasActions ? <th aria-label={t("monitoring.table.actions", "Actions")} scope="col" /> : null}
            </tr>
          </thead>
          {groups.map((group) => {
            const isFolded = grouped && folded.has(group.label);
            const size = listing.pageSize || group.items.length || 1;
            const pages = Math.max(1, Math.ceil(group.items.length / size));
            const page = Math.min(pageOf[group.label] ?? 0, pages - 1);
            const visible = group.items.slice(page * size, page * size + size);
            return (
              <tbody key={group.label || "items"}>
                {grouped ? (
                  <tr className="fs-choice-grid-list-group">
                    <th colSpan={span} scope="rowgroup">
                      <button aria-expanded={!isFolded} className="fs-choice-grid-fold" onClick={() => toggleGroup(group.label)} type="button">
                        {isFolded ? <ChevronRight aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
                        <span>{group.label}</span>
                        <span className="fs-ink-secondary">{group.items.length}</span>
                      </button>
                    </th>
                  </tr>
                ) : null}
                {isFolded ? null : visible.map(renderItem)}
                {!isFolded && pages > 1 ? (
                  <tr className="fs-choice-grid-list-pager">
                    <td colSpan={span}>
                      <span className="fs-footer-actions">
                        <span className="fs-ink-secondary">
                          {t("react.settings.choice_grid_list_range", "{from}–{to} of {total}", {
                            from: String(page * size + 1),
                            to: String(page * size + visible.length),
                            total: String(group.items.length),
                          })}
                        </span>
                        <button
                          aria-label={t("react.settings.choice_grid_previous_page", "Previous page")}
                          className="fs-icon-button"
                          disabled={page === 0}
                          onClick={() => setPageOf((current) => ({ ...current, [group.label]: page - 1 }))}
                          type="button"
                        >
                          <ChevronLeft aria-hidden="true" />
                        </button>
                        <button
                          aria-label={t("react.settings.choice_grid_next_page", "Next page")}
                          className="fs-icon-button"
                          disabled={page >= pages - 1}
                          onClick={() => setPageOf((current) => ({ ...current, [group.label]: page + 1 }))}
                          type="button"
                        >
                          <ChevronRight aria-hidden="true" />
                        </button>
                      </span>
                    </td>
                  </tr>
                ) : null}
              </tbody>
            );
          })}
        </table>
      </div>
    );
  }
  const filterFields: DsFilterField[] = (listing?.filters ?? []).map((filter) => ({ key: filter.id, label: filter.label, options: filter.options }));
  const toolbar =
    listing && listing.items.length > 0 && (listing.searchable || filterFields.length) ? (
      <div className="fs-table-toolbar">
        {filterFields.length ? (
          <AdvancedTableFilters
            fields={filterFields}
            onChange={(key, value) => setFilterValues((current) => ({ ...current, [key]: value }))}
            onClear={() => setFilterValues({})}
            values={filterValues}
          />
        ) : null}
        {listing.searchable ? (
          <DsSearchInput
            aria-label={listing.searchPlaceholder || t("react.settings.choice_grid_list_search", "Search")}
            id={searchId}
            onValueChange={(value) => {
              setSearch(value);
              setPageOf({});
            }}
            placeholder={listing.searchPlaceholder || t("react.settings.choice_grid_list_search", "Search")}
            value={search}
          />
        ) : null}
        <span aria-live="polite" className="fs-ink-secondary">
          {t("react.settings.choice_grid_list_count", "Showing {shown} of {total}", { shown: String(shownItems.length), total: String(listing.items.length) })}
        </span>
      </div>
    ) : null;
  return (
    <section aria-label={title} className="fs-panel-group">
      <div className="fs-panel-heading">
        <div>
          <h2 className="fs-panel-title">{title}</h2>
          {listing?.description || declaration.description ? <p>{listing?.description || declaration.description}</p> : null}
        </div>
        <ActionButtons
          actions={listActions}
          disabled={actions.busy || loading}
          label={t("react.settings.choice_grid_actions_of", "Actions for {name}", { name: title })}
          onAction={(action) => actions.request(action, {}, title)}
        />
      </div>
      {loadError ? <DsAlert title={loadError} tone="warning" /> : null}
      {message ? <DsAlert title={message.text} tone={message.tone} /> : null}
      {side ? (
        <div className="fs-choice-grid-split">
          <article className="fs-card fs-table-card fs-choice-grid-master">
            {toolbar}
            {body}
          </article>
          <div className="fs-choice-grid-detail">{detail}</div>
        </div>
      ) : (
        <>
          <article className="fs-card fs-table-card">
            {toolbar}
            {body}
          </article>
        </>
      )}
      {actions.dialogs}
      {side ? null : detail}
    </section>
  );
}

/** The `item` parameter of the page address, for a grid that opens one item directly. */
function queryItem(): string {
  const search = globalThis.location?.search ?? "";
  return (new URLSearchParams(search).get("item") ?? "").trim().slice(0, 400);
}

export function ChoiceGridPanel({
  surface,
  title,
}: Readonly<{
  surface: ChoiceGridSurface;
  title: string;
}>) {
  const { t } = useI18n();
  const [modeOn, setModeOn] = useState(false);
  const [texts, setTexts] = useState<ChoiceGridPageTexts>({ description: "", link: null, modeDescription: "", modeLabel: "" });
  // The module answers the page texts in the reader's language with each grid.
  const rememberTexts = useCallback((next: ChoiceGridPageTexts) => {
    setTexts((current) => ({
      description: next.description || current.description,
      link: next.link ?? current.link,
      modeDescription: next.modeDescription || current.modeDescription,
      modeLabel: next.modeLabel || current.modeLabel,
    }));
  }, []);
  const mode = surface.mode;
  const description = texts.description || surface.description;
  const link: ChoiceGridLink | null = texts.link;
  return (
    <>
      <DsCard
        description={
          description || link ? (
            <>
              {description}
              {link ? (
                <>
                  {" "}
                  <AppLink className="fs-link" path={link.path}>
                    {link.label}
                  </AppLink>
                </>
              ) : null}
            </>
          ) : undefined
        }
        title={title}
      >
        {mode ? (
          <div className="fs-panel-heading">
            <span className="fs-ink-secondary">{texts.modeDescription || mode.description}</span>
            <button aria-pressed={modeOn} className={modeOn ? "fs-button primary" : "fs-button"} onClick={() => setModeOn((value) => !value)} type="button">
              {texts.modeLabel || mode.label}
            </button>
          </div>
        ) : null}
      </DsCard>
      {surface.grids.map((grid) => {
        if (grid.list) return <GridListSection declaration={grid} key={grid.key} modeOn={modeOn} onPageTexts={rememberTexts} />;
        if (grid.itemFromQuery) {
          // The page opens one item named in its address (`?item=`).
          const id = queryItem();
          if (!id) return <DsAlert key={grid.key} title={t("react.settings.choice_grid_no_item", "Nothing was chosen to open.")} tone="warning" />;
          const item: ChoiceGridItem = { actions: [], description: "", filterValues: {}, group: "", id, label: "", openable: true, values: {} };
          return <GridSection declaration={grid} item={item} key={`${grid.key}:${id}`} modeOn={modeOn} onPageTexts={rememberTexts} />;
        }
        return <GridSection declaration={grid} key={grid.key} modeOn={modeOn} onPageTexts={rememberTexts} />;
      })}
    </>
  );
}
