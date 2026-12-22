import type { ReactNode } from "react";

import { CatalogFact } from "@/components/shared/catalog-browse";
import { BlankCell } from "@/components/shared/design-system";
import { DsTable } from "@/components/shared/design-system-table";
import { asList, asRecord } from "@/components/workflow-inputs/form-field";
import { useI18n } from "@/lib/i18n/useI18n";
import type { FieldValues, TypeField } from "@/pages/knowledge-base/api";
import { valueText } from "@/pages/knowledge-base/card-fields-model";
import { CardText } from "@/pages/knowledge-base/card-content";
import { OperatorCell } from "@/pages/operator/section-cell";

const FORMATS: Partial<Record<TypeField["kind"], string>> = { number: "number", date: "date", yes_no: "boolean" };

/** One value of a card in a list, by the kind of its field. */
export function FieldCell({ field, value }: Readonly<{ field: TypeField; value: unknown }>) {
  if (value === undefined || value === null) return <BlankCell />;
  if (field.kind === "link" || field.kind === "email") {
    const text = String(value);
    return field.kind === "email"
      ? <a className="fs-link" href={`mailto:${text}`}>{text}</a>
      : <a className="fs-link" href={text} rel="noreferrer noopener" target="_blank">{text}</a>;
  }
  return <OperatorCell column={{ id: field.key, source: "input", path: field.key, label: field.label, format: FORMATS[field.kind] ?? "text" }} row={{ operator_values: { [field.key]: value } }} />;
}

/** The rows of a field as a table of the parts that are filled in. One part needs no table. */
function FieldRows({ field, rows }: Readonly<{ field: TypeField; rows: readonly unknown[] }>) {
  const { t } = useI18n();
  const lines = rows.map((row, index) => ({ key: String(index), values: asRecord(row) }));
  const parts = field.fields.filter((part) => lines.some((line) => line.values[part.key] !== undefined));
  if (parts.length < 2) return <>{lines.map((line) => <div key={line.key}>{parts.map((part) => valueText(part, line.values[part.key], t))}</div>)}</>;
  return (
    <DsTable
      ariaLabel={field.label}
      columns={parts.map((part) => ({ key: part.key, header: part.label, cell: (line: (typeof lines)[number]) => valueText(part, line.values[part.key], t) }))}
      embedded
      rowKey={(line) => line.key}
      rows={lines}
    />
  );
}

function FieldValue({ field, value }: Readonly<{ field: TypeField; value: unknown }>): ReactNode {
  const { t } = useI18n();
  if (field.kind === "long_text") return <CardText text={String(value)} />;
  if (field.kind === "rows") return <FieldRows field={field} rows={asList(value)} />;
  if (field.option_labels && Object.keys(field.option_labels).length) return valueText(field, value, t);
  return <FieldCell field={field} value={value} />;
}

/** The filled fields of a card, in the order of its type. */
export function FieldFacts({ type, values }: Readonly<{ type: { fields: readonly TypeField[] } | undefined; values: FieldValues }>) {
  return (
    <>
      {(type?.fields ?? []).filter((field) => values[field.key] !== undefined).map((field) => (
        <CatalogFact key={field.key} term={field.label}><FieldValue field={field} value={values[field.key]} /></CatalogFact>
      ))}
    </>
  );
}
