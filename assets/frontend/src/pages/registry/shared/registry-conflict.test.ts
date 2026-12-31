import { describe, expect, it } from "vitest";

import { HttpError } from "@/lib/http/errors";
import { fallbackContext } from "@/lib/i18n/context";
import { registryConflictFromError, registryDeleteErrorMessage } from "@/pages/registry/shared/registry-conflict";

function conflictError(detail: unknown, status = 409) {
  return new HttpError({ status, url: "/api/agents", payload: { detail } });
}

describe("registryConflictFromError", () => {
  it("reads the matches and suggestions of a taken name", () => {
    const conflict = registryConflictFromError(
      conflictError({
        code: "registry_name_conflict",
        message: "Agent name 'Writer' is already used. Choose another name.",
        matches: [
          {
            id: "writer",
            display_name: "Writer",
            enabled: true,
            used_by: [{ entity_type: "workflow", id: "digest", display_name: "Digest" }],
          },
        ],
        suggested_display_name: "Writer 2",
      }),
    );

    expect(conflict).toEqual({
      code: "registry_name_conflict",
      matches: [
        {
          id: "writer",
          display_name: "Writer",
          enabled: true,
          usedBy: [{ entity_type: "workflow", id: "digest", display_name: "Digest" }],
        },
      ],
      suggestedDisplayName: "Writer 2",
      suggestedId: "",
    });
  });

  it("ignores every other failure", () => {
    expect(registryConflictFromError(new Error("offline"))).toBeNull();
    expect(registryConflictFromError(conflictError({ code: "workflow_revision_conflict" }))).toBeNull();
    expect(registryConflictFromError(conflictError("Workflow 'x' already exists"))).toBeNull();
    expect(
      registryConflictFromError(conflictError({ code: "registry_id_conflict", matches: [] }, 400)),
    ).toBeNull();
  });
});

describe("registryDeleteErrorMessage", () => {
  const refusal = {
    error: "registry_dependency_conflict",
    entity_type: "registry_skill",
    entity_id: "document_check",
    action: "Remove or replace every listed dependency before trashing the skill.",
  };

  it("names what still uses the entry and leaves out the agent's own block", () => {
    const message = registryDeleteErrorMessage(
      conflictError({
        ...refusal,
        dependent_ids: ["agent:checker", "published_block:agent.checker.document_check", "workflow_step:intake/check"],
      }),
      fallbackContext.t,
    );

    expect(message).toContain("document_check can’t be deleted");
    expect(message).toContain("still used by: agent checker, workflow step intake/check.");
    expect(message).not.toContain("published block");
  });

  it("names the block of an agent that is not listed itself", () => {
    const message = registryDeleteErrorMessage(
      conflictError({
        ...refusal,
        dependent_ids: [
          "agent:a",
          "published_block:agent.a.document_check",
          "published_block:agent.b.document_check",
          "workflow_step:intake/check",
        ],
      }),
      fallbackContext.t,
    );

    expect(message).toContain(
      "still used by: agent a, published block agent.b.document_check, workflow step intake/check.",
    );
  });

  it("names a block when nothing else holds the entry, and marks a cut list", () => {
    const message = registryDeleteErrorMessage(
      conflictError({ ...refusal, dependent_ids: ["published_block:agent.a.b"], dependent_ids_truncated: true }),
      fallbackContext.t,
    );
    expect(message).toContain("still used by: published block agent.a.b, ….");
  });

  it("keeps the message of every other failure", () => {
    expect(registryDeleteErrorMessage(new Error("offline"), fallbackContext.t)).toBe("offline");
    expect(registryDeleteErrorMessage(conflictError("Remove associations first."), fallbackContext.t)).toBe(
      "Remove associations first.",
    );
    expect(registryDeleteErrorMessage(null, fallbackContext.t)).toBe("Failed to delete entity.");
  });
});
