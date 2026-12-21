import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { connectionFormTypes } from "@/pages/extensions/connection-form-support";
import { sourceDeclaration } from "@/pages/extensions/extension-locale";
import { listFromUnknown, objectOrEmpty, stringFrom, stringListFromUnknown } from "@/pages/extensions/extension-manifest-utils";
import { humanize } from "@/pages/extensions/extension-oauth-setup-model";
import { schemaFields } from "@/pages/registry/data-connections/data-connection-helpers";

type Entity = Record<string, unknown>;
type SchemaField = ReturnType<typeof schemaFields>[number];
type Choice = { path: string; in: string[] };

const PAGE_ID = "connection";
/** The operation of an extension's own settings form that also creates its connection. */
const OWN_FORM_OPERATION = "project_connection_secrets_save"; // pragma: allowlist secret

const WIDGET_BY_TYPE: Record<string, string> = {
  boolean: "boolean",
  integer: "integer",
  number: "number",
  string: "text",
};

/** Connection types the extension already lets a person create on one of its pages. */
function typesWithOwnForm(manifest: Entity, pages: readonly Entity[]): { all: boolean; types: Set<string> } {
  const forms = pages.flatMap((page) => listFromUnknown(page.components))
    .filter((component) => stringFrom(component.type) === "connection_form")
    .map(connectionFormTypes);
  const actions = listFromUnknown(manifest.action_definitions)
    .map((action) => objectOrEmpty(action.handler))
    .filter((handler) => stringFrom(handler.operation) === OWN_FORM_OPERATION)
    .map((handler) => stringFrom(objectOrEmpty(handler.config).connection_type_id));
  // A form that names no type lists and creates connections of any type.
  return { all: forms.some((types) => !types.length), types: new Set([...forms.flat(), ...actions]) };
}

/** The single choice a schema branch depends on, e.g. `prebuilt` is `mysql` or `mariadb`. */
function branchChoice(condition: unknown): Choice | null {
  const entries = Object.entries(objectOrEmpty(objectOrEmpty(condition).properties));
  if (entries.length !== 1) return null;
  const [path, value] = entries[0];
  const assertion = objectOrEmpty(value);
  const values = "const" in assertion ? [assertion.const] : assertion.enum;
  return Array.isArray(values) && values.length ? { path, in: values.map(String) } : null;
}

/** Field → the choices that make it required. */
function conditionalRequirements(schema: Entity): Map<string, Choice> {
  const requirements = new Map<string, Choice>();
  for (const branch of listFromUnknown(schema.allOf)) {
    const choice = branchChoice(branch.if);
    if (!choice) continue;
    for (const name of stringListFromUnknown(objectOrEmpty(branch.then).required)) {
      const known = requirements.get(name);
      // Two different deciding fields cannot be shown as one; the server still checks them.
      if (known && known.path !== choice.path) continue;
      requirements.set(name, { path: choice.path, in: [...(known?.in ?? []), ...choice.in] });
    }
  }
  return requirements;
}

function fieldWidget(field: SchemaField, property: Entity): string {
  if (field.type === "array") {
    return stringFrom(objectOrEmpty(property.items).type) === "string" ? "tag_picker" : "";
  }
  // A select always shows a value, so a choice nobody has to make is typed instead.
  if (field.enum_values.length && (field.required || field.default_value !== undefined)) return "select";
  return WIDGET_BY_TYPE[field.type] ?? "";
}

type FormPart = { defaults: Entity; fields: Entity[]; paths: string[]; complete: boolean };

function formPart(schemaValue: unknown, secret: boolean, t: I18nContextValue["t"]): FormPart {
  const schema = objectOrEmpty(schemaValue);
  const properties = objectOrEmpty(schema.properties);
  const requirements = conditionalRequirements(schema);
  const part: FormPart = { defaults: {}, fields: [], paths: [], complete: true };
  for (const field of schemaFields(schema)) {
    const property = objectOrEmpty(properties[field.key]);
    if (!secret && property.const !== undefined) {
      part.defaults[field.key] = property.const;
      part.paths.push(field.key);
      continue;
    }
    const widget = fieldWidget(field, property);
    if (!widget || (secret && field.type !== "string")) {
      part.complete &&= !field.required;
      continue;
    }
    part.paths.push(field.key);
    if (!secret && field.default_value !== undefined) part.defaults[field.key] = field.default_value;
    else if (widget === "select") part.defaults[field.key] = field.enum_values[0];
    else if (widget === "boolean" && field.required) part.defaults[field.key] = false;
    const typedChoice = widget !== "select" && field.enum_values.length
      ? t("react.extensions.allowed_values", "Allowed values: {values}.", { values: field.enum_values.join(", ") })
      : "";
    const declared = {
      path: field.key,
      label: field.label === field.key ? humanize(field.key) : field.label,
      description: [field.description, typedChoice].filter(Boolean).join(" "),
      widget: secret ? "secret" : widget, // pragma: allowlist secret
      required: field.required,
      ...(widget === "select" ? { options: field.enum_values.map((value) => ({ label: value, value })) } : {}),
      ...(field.minimum === undefined ? {} : { minimum: field.minimum }),
      ...(field.maximum === undefined ? {} : { maximum: field.maximum }),
    };
    const requirement = field.required || secret ? undefined : requirements.get(field.key);
    part.fields.push(...(requirement
      ? [
        { ...declared, required: true, visible_if: [requirement] },
        { ...declared, visible_if: [{ path: requirement.path, not_in: requirement.in }] },
      ]
      : [declared]));
  }
  return part;
}

function standardConnectionForm(type: Entity, t: I18nContextValue["t"]): Entity | null {
  const typeId = stringFrom(type.connection_type_id);
  const config = formPart(type.config_schema, false, t);
  const secrets = formPart(type.secret_schema, true, t);
  // A form that cannot hold a required value could never save a working connection.
  if (!config.complete || !secrets.complete) return null;
  const name = stringFrom(type.display_name, humanize(typeId));
  return {
    component_id: `standard-connection-${typeId}`,
    type: "connection_form",
    title: name,
    description: stringFrom(type.description),
    data: { connection_type: typeId, config_fields: config.paths, secret_fields: secrets.paths },
    // The stored name is the declaration's own, never a translation of it.
    defaults: { display_name: stringFrom(sourceDeclaration(type).display_name, name), ...config.defaults },
    fields: [
      { path: "display_name", label: t("react.projects.display_name", "Display name"), required: true },
      ...config.fields,
      ...secrets.fields,
    ],
  };
}

/**
 * The extension's pages, plus a "Connection" page for every connection type it
 * declares but gives no way to create. The form is the same `connection_form` an
 * extension would ship, drawn from the type's own schemas. OAuth types are left
 * out: how an account signs in is the extension's to declare.
 */
export function withStandardConnectionPage(
  pages: Entity[],
  manifestValue: unknown,
  t: I18nContextValue["t"] = fallbackContext.t,
): Entity[] {
  const manifest = objectOrEmpty(manifestValue);
  const own = typesWithOwnForm(manifest, pages);
  if (own.all) return pages;
  const components = listFromUnknown(manifest.connection_types)
    .filter((type) => {
      const typeId = stringFrom(type.connection_type_id);
      return typeId && !own.types.has(typeId) && stringFrom(objectOrEmpty(type.auth).type).toLowerCase() !== "oauth2";
    })
    .map((type) => standardConnectionForm(type, t))
    .filter((form): form is Entity => form !== null);
  if (!components.length) return pages;
  const taken = pages.some((page) => stringFrom(page.page_id || page.id || page.key) === PAGE_ID);
  const page = {
    page_id: taken ? `standard-${PAGE_ID}` : PAGE_ID,
    title: t("react.extensions.page_connection.label", "Connection"),
    description: t("react.extensions.standard_connection_page", "Add the accounts or servers this extension works with. Workflow steps then choose one of them."),
    requires_project: true,
    components,
  };
  return [...pages.slice(0, 1), page, ...pages.slice(1)];
}
