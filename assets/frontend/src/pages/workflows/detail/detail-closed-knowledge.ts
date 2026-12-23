import { listFromUnknown, objectOrEmpty, textOrEmpty } from "@/pages/workflows/detail/detail-helpers";

/** Steps that hand what they are given to a model, another system or another workflow. */
const RECEIVERS = new Set(["agent", "connector", "http_request", "invoke_workflow"]);
/** Steps that only put a value under another name. */
const COPIES = new Set(["set_variable", "transform"]);

const rootOf = (path: unknown) => textOrEmpty(path).trim().replace(/^state\./, "").split(/[.[]/)[0];

/** The names a copying step writes, each with what it is made from. */
function copied(kind: string, config: Record<string, unknown>): Array<[string, unknown]> {
  if (kind === "transform") return [[rootOf(config.result_target), config]];
  const assignments = Object.entries(objectOrEmpty(config.assignments));
  return (assignments.length ? assignments : [[textOrEmpty(config.target), config.value] as [string, unknown]])
    .map(([target, value]) => [rootOf(target), value]);
}

/**
 * Where the result of a step goes, as far as the settings of the other steps say it: the
 * steps that pass it on, and the declared outputs that are the result itself or a copy of it.
 */
export function usesOfResult(steps: unknown, outputs: unknown, resultTarget: unknown) {
  const names = new Set([rootOf(resultTarget)].filter(Boolean));
  const mentions = (value: unknown) => {
    const text = JSON.stringify(value ?? "");
    return [...names].some((name) => new RegExp(`\\bstate\\.${name}(?![A-Za-z0-9_])`).test(text));
  };
  // A step that is being edited comes again after the saved one.
  const rows = [...new Map(listFromUnknown(steps).map((row) => [textOrEmpty(row.step_id || row.id), row])).entries()].map(([id, row]) => {
    const given = Object.entries(row).filter(([part]) => !part.startsWith("output_mapping"));
    const kind = textOrEmpty(row.step_kind);
    return { config: objectOrEmpty(objectOrEmpty(row.override)[kind]), given, id, kind, name: textOrEmpty(row.display_name) || id };
  });
  for (let known = -1; known !== names.size;) {
    known = names.size;
    for (const row of rows) {
      if (!COPIES.has(row.kind)) continue;
      for (const [target, value] of copied(row.kind, row.config)) if (target && mentions(value)) names.add(target);
    }
  }
  return {
    outputs: listFromUnknown(outputs).map((row) => textOrEmpty(row.name)).filter((name) => names.has(name)),
    receivers: rows.filter((row) => RECEIVERS.has(row.kind) && mentions(row.given)).map((row) => row.name),
  };
}
