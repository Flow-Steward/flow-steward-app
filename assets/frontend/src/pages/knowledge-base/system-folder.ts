import type { SystemFolder } from "@/pages/knowledge-base/api";

const MANIFEST = "system-knowledge.yaml";

/** What a person chose, and what is sent of it. */
export type ChosenFolder = { name: string; count: number; folder: SystemFolder };

/** The description inside a chosen folder. Only its own files are read and sent, also when the
 * folder around it is a whole repository. */
export async function readFolder(files: readonly File[]): Promise<ChosenFolder> {
  const paths = files.map((file) => ({ file, path: (file.webkitRelativePath || file.name).split("/") }));
  // The manifest nearest to the top; a folder may hold copies deeper down.
  const [manifest] = paths.filter(({ path }) => path[path.length - 1] === MANIFEST).sort((a, b) => a.path.length - b.path.length);
  const name = paths[0]?.path[0] ?? "";
  if (!manifest) return { name, count: 0, folder: { files: {} } };
  const root = manifest.path.slice(0, -1);
  const own = paths
    .filter(({ path }) => root.every((part, at) => path[at] === part))
    .map(({ file, path }) => ({ file, path: path.slice(root.length).join("/") }))
    .filter(({ path }) => path === MANIFEST || /^cards\/[^/]+\.md$/.test(path));
  const texts = await Promise.all(own.map(async ({ file, path }): Promise<[string, string]> => [path, await file.text()]));
  return { name: root[root.length - 1] ?? name, count: own.length - 1, folder: { files: Object.fromEntries(texts) } };
}

/** Originals an assistant reads. They hold no prepared cards, whatever is inside. */
const DOCUMENT = /\.(xlsx?|xlsm|ods|csv|tsv|pdf|docx?|odt|rtf|pptx?|png|jpe?g|webp|tiff?|heic)$/i;

/** What a dropped file is: the ZIP file of a description, an original document, or cards. */
export function fileUse(file: File): "archive" | "document" | "cards" {
  if (/\.zip$/i.test(file.name)) return "archive";
  return DOCUMENT.test(file.name) ? "document" : "cards";
}

export async function readArchive(file: File): Promise<ChosenFolder> {
  const url = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error("The file cannot be read"));
    reader.readAsDataURL(file);
  });
  return { name: file.name, count: 0, folder: { archive: url.slice(url.indexOf(",") + 1) } };
}
