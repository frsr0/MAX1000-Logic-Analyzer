/**
 * Which build of the app made something: its version and the commit it was
 * built from. The backend reports a commit as the full hash, with "-dirty"
 * when the build had uncommitted changes, or "" when it is unknown (and
 * sessions saved before it was recorded have none).
 */

/** "50ea400", "50ea400-dirty", or "" for an unknown commit. */
export function shortCommit(commit: string | null | undefined): string {
  if (!commit) return '';
  const dirty = commit.endsWith('-dirty');
  const hash = dirty ? commit.slice(0, -'-dirty'.length) : commit;
  return hash.slice(0, 7) + (dirty ? '-dirty' : '');
}

/** "v3.0.0 · 50ea400", "v3.0.0" without a commit, "" without either. */
export function buildLabel(version: string | null | undefined,
  commit: string | null | undefined): string {
  const short = shortCommit(commit);
  const parts = [version ? `v${version}` : '', short].filter(Boolean);
  return parts.join(' · ');
}

/** The full commit for a tooltip, and when the build was made if known. */
export function buildTitle(commit: string | null | undefined,
  builtAt?: string | null): string {
  if (!commit) return 'Commit unknown';
  const dirty = commit.endsWith('-dirty');
  const hash = dirty ? commit.slice(0, -'-dirty'.length) : commit;
  return `Commit ${hash}${dirty ? ', with uncommitted changes' : ''}`
    + (builtAt ? `, built ${builtAt}` : '');
}
