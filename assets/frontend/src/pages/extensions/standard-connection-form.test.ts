import { describe, expect, it } from "vitest";

import { prepareConnectionSave } from "@/pages/extensions/connection-save";
import { listFromUnknown } from "@/pages/extensions/extension-manifest-utils";
import { withStandardConnectionPage } from "@/pages/extensions/standard-connection-form";

type Entity = Record<string, unknown>;

const ABOUT = { page_id: "about", title: "About", components: [] };
const SUPPORT = { page_id: "support", title: "Support", components: [] };

// The shapes published extensions really declare.
const AIRTABLE = {
  connection_type_id: "airtable",
  display_name: "Airtable",
  description: "Fixed HTTPS provider origin.",
  config_schema: {
    type: "object",
    required: ["base_id"],
    properties: {
      base_id: { type: "string", pattern: "^app[A-Za-z0-9]{14}$" },
      request_timeout_seconds: { type: "integer", minimum: 1, maximum: 30, default: 15 },
    },
  },
  secret_schema: {
    type: "object",
    required: ["personal_access_token"],
    properties: { personal_access_token: { type: "string", minLength: 1 } },
  },
};
const CLICKHOUSE = {
  connection_type_id: "toolbox_sql_writer",
  display_name: "ClickHouse connection",
  config_schema: {
    type: "object",
    required: ["prebuilt", "host"],
    properties: {
      prebuilt: { type: "string", enum: ["clickhouse"], const: "clickhouse", readOnly: true },
      host: { type: "string", title: "Host" },
      protocol: { type: "string", title: "Protocol", enum: ["https", "http"], default: "https" },
    },
  },
  secret_schema: { type: "object", properties: { password: { type: "string", title: "Password" } } },
};
const when = (profile: string, required: string[]) => ({
  if: { properties: { prebuilt: { const: profile } }, required: ["prebuilt"] },
  then: { required },
});
const MYSQL = {
  connection_type_id: "toolbox_sql_writer",
  display_name: "MySQL & MariaDB",
  config_schema: {
    type: "object",
    required: ["prebuilt"],
    properties: {
      prebuilt: { type: "string", title: "Connection profile", enum: ["mysql", "mariadb", "cloud-sql-mysql"] },
      host: { type: "string", title: "Host" },
      region: { type: "string", title: "Cloud region" },
    },
    allOf: [when("mysql", ["host"]), when("mariadb", ["host"]), when("cloud-sql-mysql", ["region"])],
  },
  secret_schema: {
    type: "object",
    properties: {
      password: { type: "string", title: "Password" },
      env: { type: "object", properties: { MYSQL_PASSWORD: { type: "string" } } },
    },
  },
};
const ELASTICSEARCH = {
  connection_type_id: "elasticsearch",
  display_name: "Elasticsearch",
  config_schema: {
    type: "object",
    required: ["origin", "indices"],
    properties: {
      origin: { type: "string", title: "Elasticsearch origin" },
      indices: { type: "array", items: { type: "string" }, title: "Concrete allowed indices" },
    },
  },
  secret_schema: { type: "object", properties: { api_key: { type: "string", title: "Api Key" } } },
};

function pagesFor(type: Entity, pages: Entity[] = [ABOUT, SUPPORT], manifest: Entity = {}): Entity[] {
  return withStandardConnectionPage(pages, { connection_types: [type], ...manifest });
}

function formFor(type: Entity): Entity {
  const [form] = listFromUnknown(pagesFor(type)[1].components);
  return form;
}

function save(form: Entity, values: Entity) {
  return prepareConnectionSave({
    component: form,
    connectionMatchesCurrentInstall: () => true,
    oauthConnectionTypes: [],
    projectConnections: [],
    values,
  });
}

describe("withStandardConnectionPage", () => {
  it("adds one connection page after the first page", () => {
    const pages = pagesFor(AIRTABLE);

    expect(pages.map((page) => page.page_id)).toEqual(["about", "connection", "support"]);
    expect(pages[1]).toMatchObject({ title: "Connection", requires_project: true });
    expect(listFromUnknown(pages[1].components)).toHaveLength(1);
  });

  it("works for an extension with no pages and keeps an extension's own page id", () => {
    expect(pagesFor(AIRTABLE, []).map((page) => page.page_id)).toEqual(["connection"]);
    expect(pagesFor(AIRTABLE, [{ page_id: "connection", components: [] }]).map((page) => page.page_id))
      .toEqual(["connection", "standard-connection"]);
  });

  it("adds nothing when the extension ships its own form", () => {
    const own = (data: Entity) => [{ page_id: "account", components: [{ type: "connection_form", data }] }];

    for (const data of [
      { connection_type: "airtable" },
      { connection_types: { airtable: {} } },
      { connection_types: { preset: { connection_type: "airtable" } } },
      {},
    ]) {
      const pages = own(data);
      expect(pagesFor(AIRTABLE, pages)).toBe(pages);
    }
    expect(pagesFor(AIRTABLE, own({ connection_type: "other" }))).toHaveLength(2);
  });

  it("adds nothing when the extension's own settings form creates the connection", () => {
    const manifest = {
      action_definitions: [{
        action_id: "save_secrets",
        handler: {
          mode: "platform",
          operation: "project_connection_secrets_save",
          config: { connection_type_id: "airtable" },
        },
      }],
    };

    expect(pagesFor(AIRTABLE, [ABOUT], manifest)).toEqual([ABOUT]);
  });

  it("leaves out OAuth types and types whose required value no field can hold", () => {
    expect(pagesFor({ ...AIRTABLE, auth: { type: "oauth2" } }, [ABOUT])).toEqual([ABOUT]);
    const nested = {
      ...AIRTABLE,
      config_schema: { required: ["routes"], properties: { routes: { type: "array", items: { type: "object" } } } },
    };
    expect(pagesFor(nested, [ABOUT])).toEqual([ABOUT]);
    expect(withStandardConnectionPage([ABOUT], undefined)).toEqual([ABOUT]);
  });
});

describe("the standard connection form", () => {
  it("saves settings and the credential apart, with the declared defaults", () => {
    const form = formFor(AIRTABLE);
    const saved = save(form, { base_id: "appABCDEFGHIJKLMN", personal_access_token: "token-1" });

    expect(form).toMatchObject({ title: "Airtable", defaults: { display_name: "Airtable" } });
    expect(saved.config).toEqual({ base_id: "appABCDEFGHIJKLMN", request_timeout_seconds: 15 });
    expect(saved.secrets).toEqual({ personal_access_token: "token-1" });
    expect(() => save(form, { base_id: "appABCDEFGHIJKLMN" })).toThrow("Personal access token is required.");
  });

  it("stores a fixed setting without asking for it", () => {
    const form = formFor(CLICKHOUSE);

    expect(listFromUnknown(form.fields).map((field) => field.path))
      .toEqual(["display_name", "host", "protocol", "password"]);
    expect(save(form, { host: "db.example" }).config)
      .toEqual({ prebuilt: "clickhouse", host: "db.example", protocol: "https" });
  });

  it("requires what the chosen profile requires", () => {
    const form = formFor(MYSQL);

    expect(() => save(form, {})).toThrow("Host is required.");
    expect(save(form, { host: "db.example" }).config).toEqual({ prebuilt: "mysql", host: "db.example" });
    expect(() => save(form, { prebuilt: "cloud-sql-mysql" })).toThrow("Cloud region is required.");
    expect(save(form, { prebuilt: "cloud-sql-mysql", region: "eu" }).config)
      .toEqual({ prebuilt: "cloud-sql-mysql", region: "eu" });
  });

  it("takes a list of values and requires at least one", () => {
    const form = formFor(ELASTICSEARCH);
    const origin = "https://search.example";

    expect(() => save(form, { origin, indices: [] })).toThrow("Concrete allowed indices is required.");
    expect(save(form, { origin, indices: ["orders"] }).config).toEqual({ origin, indices: ["orders"] });
  });

  it("lets a person type a choice nobody has to make", () => {
    const form = formFor({
      ...AIRTABLE,
      config_schema: { properties: { region: { type: "string", enum: ["eu", "us"] } } },
    });

    expect(listFromUnknown(form.fields)[1])
      .toMatchObject({ path: "region", widget: "text", description: "Allowed values: eu, us." });
  });
});
