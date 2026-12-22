import { FolderKanban } from "lucide-react";

import { buildProjectSectionNavigation } from "@/components/layout/project-section-navigation";

const SECTIONS = [
  { project_id: "p1", project_name: "Acme", workflow_id: "wf.a", title: "Invoices" },
  { project_id: "p2", project_name: "Beta", workflow_id: "wf.b", title: "Orders" },
] as never;

it("adds the project page after a project's sections where the entry allows it", () => {
  const nav = buildProjectSectionNavigation(SECTIONS, {
    singleLabel: "Sections",
    projectEntry: (projectId) => (projectId === "p1" ? { key: `project-page:${projectId}`, to: `/projects/${projectId}`, label: "Project", icon: FolderKanban } : null),
  });

  expect(nav.map((section) => section.items.map((item) => item.to))).toEqual([
    ["/projects/p1/workflows/wf.a/work", "/projects/p1"],
    ["/projects/p2/workflows/wf.b/work"],
  ]);
});
