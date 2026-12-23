/** Core's page of one person: "Edit user", or "Edit user and access" with a module's access block. */
export function userPagePath(userId: string): string {
  return `/settings/users/${encodeURIComponent(userId)}`;
}
