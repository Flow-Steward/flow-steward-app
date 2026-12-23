import type { ReactNode } from "react";

import { CatalogFact } from "@/components/shared/catalog-browse";
import { useI18n } from "@/lib/i18n/useI18n";
import type { I18nContextValue } from "@/lib/i18n/context";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { renderMarkdownBlocks } from "@/pages/extensions/extension-markdown";
import "@/pages/extensions/extensions.css";
import type { CardContent, SystemManifest } from "@/pages/knowledge-base/api";
import { CardSources } from "@/pages/knowledge-base/card-sources";
import { changedLines } from "@/pages/knowledge-base/changed-lines";
import { valueText } from "@/pages/knowledge-base/card-fields-model";
import { absentLabel, relationLabel, sourcePlace, workflowName } from "@/pages/knowledge-base/labels";
import { standardType, type Fielded } from "@/pages/knowledge-base/standard-model";

export function CardText({ text }: Readonly<{ text: string }>) {
  return <div className="fs-knowledge-text">{renderMarkdownBlocks(text)}</div>;
}

/** The facts beside the text; only what is filled in. */
export function CardFacts({ baseId, content, children }: Readonly<{ baseId: string; content: Omit<CardContent, "relations" | "fields" | "workflows" | "standard">; children?: ReactNode }>) {
  const { t } = useI18n();
  const facts: [string, ReactNode][] = [
    [t("react.knowledge.category", "Category"), content.categories.join(", ")],
    [t("react.knowledge.tags", "Tags"), content.tags.join(", ")],
    [t("react.knowledge.entity_type", "Type"), content.entity_type],
    [t("react.knowledge.review_by", "Check by"), content.review_by ? formatCalendarDay(content.review_by) : ""],
    [t("react.knowledge.valid_from", "Valid from"), content.valid_from ? formatCalendarDay(content.valid_from) : ""],
    [t("react.knowledge.valid_to", "Valid until"), content.valid_to ? formatCalendarDay(content.valid_to) : ""],
    [t("react.knowledge.right_for", "Right for"), content.applies_to],
    [t("react.knowledge.checked_on", "Checked on"), content.verified_on ? formatCalendarDay(content.verified_on) : ""],
    [t("react.knowledge.sources", "Sources"), content.sources.length ? <CardSources baseId={baseId} sources={content.sources} /> : ""],
  ];
  return (
    <dl className="fs-kv">
      {children}
      {facts.filter(([, value]) => Boolean(value)).map(([term, value]) => <CatalogFact key={term} term={term}>{value}</CatalogFact>)}
    </dl>
  );
}

/** What was studied, by the names of its parts. */
function manifestParts(manifest: Partial<SystemManifest>, t: I18nContextValue["t"]): [string, string[]][] {
  return [
    [t("react.knowledge.environment", "Environment"), [manifest.environment ?? ""]],
    [t("react.knowledge.revision_studied", "Revision studied"), [manifest.revision ?? ""]],
    [t("react.knowledge.studied_on", "Studied on"), [manifest.studied_on ? formatCalendarDay(manifest.studied_on) : ""]],
    [t("react.knowledge.covered", "What was studied"), manifest.covered ?? []],
    [t("react.knowledge.not_covered", "What was not studied"), manifest.not_covered ?? []],
    [t("react.knowledge.studied_from", "Where to look for changes"), (manifest.studied_from ?? []).map((source) => {
      const seen = source.seen_on ? t("react.knowledge.seen_on", "seen on {date}", { date: formatCalendarDay(source.seen_on) }) : "";
      return [source.place, source.kind, source.version, seen].filter(Boolean).join(" · ");
    })],
    [t("react.knowledge.standard", "Standard"), [manifest.standard ?? ""]],
  ];
}

export function ManifestFacts({ manifest }: Readonly<{ manifest: Partial<SystemManifest> }>) {
  const { t } = useI18n();
  return (
    <>
      {manifestParts(manifest, t).filter(([, lines]) => lines.some(Boolean)).map(([term, lines]) => (
        <CatalogFact key={term} term={term}>{lines.map((line) => <div key={line}>{line}</div>)}</CatalogFact>
      ))}
    </>
  );
}

type Change = { label: string; before: string; after: string };

/** The card as named plain-text fields, which is what a comparison is made of. */
function asText(content: CardContent, base: Fielded | undefined, t: I18nContextValue["t"]): Map<string, string> {
  const type = base?.types.find((item) => item.id === content.type_id);
  const described = standardType(base, content.standard);
  return new Map([
    [t("react.knowledge.in_the_system", "In the system"), absentLabel(content.standard?.absent, t)],
    ...(described?.fields ?? []).map((field): [string, string] => [field.label, valueText(field, content.standard?.fields[field.key], t)]),
    ...manifestParts(content.standard?.manifest ?? {}, t).map(([term, lines]): [string, string] => [term, lines.join("\n")]),
    ...(type?.fields ?? []).map((field): [string, string] => [`${type?.name}: ${field.label}`, valueText(field, content.fields[field.key], t)]),
    [t("react.knowledge.card_title", "Title"), content.title],
    [t("react.knowledge.card_text", "Text"), content.description],
    [t("react.knowledge.sources", "Sources"), content.sources.map((source) => [source.title, source.url || sourcePlace(source, t)].filter(Boolean).join(" — ")).join("\n")],
    [t("react.knowledge.category", "Category"), content.categories.join(", ")],
    [t("react.knowledge.tags", "Tags"), content.tags.join(", ")],
    [t("react.knowledge.entity_type", "Type"), content.entity_type],
    [t("react.knowledge.review_by", "Check by"), content.review_by],
    [t("react.knowledge.valid_from", "Valid from"), content.valid_from],
    [t("react.knowledge.valid_to", "Valid until"), content.valid_to],
    [t("react.knowledge.right_for", "Right for"), content.applies_to ?? ""],
    [t("react.knowledge.checked_on", "Checked on"), content.verified_on ?? ""],
    [t("react.knowledge.links", "Links to other cards"), content.relations.map((item) => `${relationLabel(item.relation ?? item.kind, t)}: ${item.title ?? item.card_id}`).join("\n")],
    [t("react.knowledge.about_workflow", "Workflow it explains"), content.workflows.map((item) => workflowName(item, t)).join(", ")],
  ]);
}

function changesBetween(before: CardContent, after: CardContent, base: Fielded | undefined, t: I18nContextValue["t"]): Change[] {
  const [old, next] = [asText(before, base, t), asText(after, base, t)];
  return [...new Set([...old.keys(), ...next.keys()])]
    .map((label) => ({ label, before: old.get(label) ?? "", after: next.get(label) ?? "" }))
    .filter((change) => change.before !== change.after);
}

/** What differs between two versions of a card, field by field. */
export function CardComparison({ before, after, base }: Readonly<{ before: CardContent; after: CardContent; base: Fielded | undefined }>) {
  const { t } = useI18n();
  const changes = changesBetween(before, after, base, t);
  if (!changes.length) return <p>{t("react.knowledge.no_differences", "There are no differences.")}</p>;
  return (
    <dl aria-label={t("react.knowledge.differences", "Differences")} className="fs-knowledge-diff">
      {changes.map((change) => (
        <div key={change.label}>
          <dt>{change.label}</dt>
          <dd>
            {changedLines(change.before, change.after).map((line, index) => {
              if (line.kind === "del") return <del key={index}><span className="fs-sr-only">{t("react.knowledge.removed", "Removed:")} </span>{line.text || " "}</del>;
              if (line.kind === "ins") return <ins key={index}><strong aria-hidden="true">+ </strong><span className="fs-sr-only">{t("react.knowledge.added", "Added:")} </span>{line.text || " "}</ins>;
              return <span key={index}>{line.text || " "}</span>;
            })}
          </dd>
        </div>
      ))}
    </dl>
  );
}
