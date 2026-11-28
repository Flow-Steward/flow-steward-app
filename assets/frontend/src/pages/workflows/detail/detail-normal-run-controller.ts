import { useLayoutEffect, useRef, useState } from "react";
import { useI18n } from "@/lib/i18n/useI18n";
import { exceedsRunUploadLimits, useRunUploadLimits } from "@/lib/auth/run-upload-limits";
import { isFileFieldType, objectOrEmpty, testRunPayloadFromInputs, textOrEmpty } from "./detail-helpers";
import { workflowTestRunInputRow } from "./detail-test-run-controller";
import { readWorkflowRunFile, runBuilderWorkflow } from "../shared/run-api";

type RunOptions = {
  workflowId: string; projectId: string; revision: number | null; enabled: boolean; canRun: boolean;
  blockedReason: string; contract: unknown; contractReady: boolean; summary: string;
  inputs: Record<string, string>; fieldErrors: Record<string, string>; testBusy: boolean;
  open: boolean; launchLock: { current: symbol | null };
  /** The run started: the builder follows it on the canvas like a Test Run. */
  onStarted?: (jobId: string) => void;
};

/** Ordinary jobs never enter the test controller, history, samples or result cache. */
export function useWorkflowNormalRunController(options: RunOptions) {
  const { t } = useI18n();
  const [acknowledged, setAcknowledged] = useState(false);
  const [files, setFiles] = useState(() => new Map<string, File[]>());
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [jobId, setJobId] = useState("");
  const generation = useRef(0);
  const mounted = useRef(false);
  const owner = JSON.stringify([options.workflowId, options.projectId, options.revision, options.open]);
  const committed = useRef(options);
  const contract = objectOrEmpty(objectOrEmpty(options.contract).interface);
  const fields = Array.isArray(contract.expected_inputs) ? contract.expected_inputs.map(objectOrEmpty) : [];
  const fileFields = fields.filter((field) => isFileFieldType(field.type, objectOrEmpty(field.items).type)).map((field) => ({
    name: textOrEmpty(field.name),
    label: textOrEmpty(field.label) || textOrEmpty(field.name),
    required: Boolean(field.required),
    multiple: field.type === "array",
    min: typeof field.min_items === "number" ? field.min_items : 0,
    max: typeof field.max_items === "number" ? field.max_items : Number.POSITIVE_INFINITY,
  }));
  const uploadLimits = useRunUploadLimits();
  const fileErrors = new Map<string, string>();
  for (const field of fileFields) {
    const count = files.get(field.name)?.length || 0;
    if (!count && field.required) {
      fileErrors.set(field.name, t("extensions.repeater.field_required", "{field} is required.", { field: field.label }));
    } else if (field.multiple && count > 0 && count < field.min) {
      fileErrors.set(field.name, t("react.workflows.normal_run_min_files", "Add at least {count} files.", { count: field.min }));
    } else if (field.multiple && count > field.max) {
      fileErrors.set(field.name, t("react.workflows.normal_run_max_files", "Choose at most {count} files.", { count: field.max }));
    }
  }
  const sizes = [...files.values()].flatMap((selection) => selection.map((file) => file.size));
  const uploadError = sizes.includes(0) || exceedsRunUploadLimits(sizes, uploadLimits)
    ? t("react.operator.files_too_large", "A file is empty, or the files are more or larger than this installation accepts.")
    : "";
  // Blocked by the run's own settings; a sibling test run that is starting
  // blocks it too, but only as an ignored press, never as a disabled look.
  const blockedAtRest = !options.canRun || !options.enabled || !options.projectId || !Number.isSafeInteger(options.revision) || Number(options.revision) < 1 ||
    contract.enabled !== true || !options.contractReady || Boolean(options.blockedReason) || !options.summary.trim() ||
    !Array.isArray(contract.trigger_channels) || !contract.trigger_channels.includes("ui") ||
    Object.keys(options.fieldErrors).some((path) => !fileFields.some((field) => path === `inputs.${field.name}`)) ||
    Boolean(fileErrors.size || uploadError);
  const blocked = blockedAtRest || options.testBusy;
  const live = useRef({ blocked, acknowledged, files, owner });
  useLayoutEffect(() => { committed.current = options; live.current = { blocked, acknowledged, files, owner }; });
  useLayoutEffect(() => {
    generation.current += 1;
    setAcknowledged(false); setFiles(new Map()); setMessage(""); setJobId("");
  }, [owner]);
  useLayoutEffect(() => { mounted.current = true; return () => { mounted.current = false; generation.current += 1; }; }, []);
  async function start() {
    const current = live.current;
    const draft = committed.current;
    if (!mounted.current || current.blocked || !current.acknowledged || draft.launchLock.current) return;
    const token = Symbol("ordinary-workflow-run");
    const capturedGeneration = generation.current;
    const isCurrent = () => mounted.current && generation.current === capturedGeneration && live.current.owner === current.owner;
    draft.launchLock.current = token;
    setBusy(true); setMessage("");
    try {
      const failureMessage = t("react.workflows.normal_run_failed", "Workflow could not start.");
      const uploads = await Promise.all([...current.files].flatMap(([name, selection]) =>
        selection.map((file) => readWorkflowRunFile(name, file, failureMessage))));
      if (!isCurrent() || live.current.blocked) return;
      const interfaceFields = objectOrEmpty(objectOrEmpty(draft.contract).interface).expected_inputs;
      const rows = (Array.isArray(interfaceFields) ? interfaceFields : []).map(objectOrEmpty)
        .map((field) => workflowTestRunInputRow(field, t)).filter((row) => !row.fixed);
      const response = await runBuilderWorkflow(draft.workflowId, {
        project_id: draft.projectId, expected_revision: draft.revision!, acknowledged: true,
        summary: draft.summary.trim(), inputs: testRunPayloadFromInputs(rows, draft.inputs), files: uploads,
      }, crypto.randomUUID());
      if (!isCurrent()) return;
      setJobId(response.job_id); setAcknowledged(false); setFiles(new Map());
      draft.onStarted?.(response.job_id);
    } catch (error) {
      if (isCurrent()) setMessage(error instanceof Error && error.message ? error.message : t("react.workflows.normal_run_failed", "Workflow could not start."));
    } finally {
      if (draft.launchLock.current === token) draft.launchLock.current = null;
      if (mounted.current) setBusy(false);
    }
  }
  return { acknowledged, setAcknowledged, busy, message, jobId, blocked, blockedAtRest, start, fileFields, files, fileErrors, uploadError, fileOwner: owner,
    setFileSelection: (name: string, selection: File[]) => setFiles((previous) => {
      const next = new Map(previous);
      if (selection.length) {
        next.set(name, selection);
      } else {
        next.delete(name);
      }
      return next;
    }) };
}
export type WorkflowNormalRunController = ReturnType<typeof useWorkflowNormalRunController>;
