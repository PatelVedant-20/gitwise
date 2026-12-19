export type RepoUrlResult =
  { ok: true; url: string } | { ok: false; message: string };

const OWNER = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;
const NAME = /^[A-Za-z0-9._-]{1,100}$/;

/**
 * Checks a repository address for quick feedback. Only `https://github.com/owner/name` is
 * accepted; a `.git` suffix, a trailing slash and `/tree/...` are dropped. The backend has the
 * final say, so this only catches obvious mistakes before a request is made.
 */
export function parseRepoUrl(input: string): RepoUrlResult {
  const raw = input.trim();
  if (!raw) return { ok: false, message: "Enter a GitHub repository URL." };

  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return {
      ok: false,
      message: "Enter a full URL, like https://github.com/owner/repo.",
    };
  }
  if (url.protocol !== "https:")
    return { ok: false, message: "The URL must start with https://." };
  if (
    url.hostname !== "github.com" ||
    url.port ||
    url.username ||
    url.password
  ) {
    return {
      ok: false,
      message: "Only github.com repositories are supported.",
    };
  }

  const [owner, rawName] = url.pathname.split("/").filter(Boolean);
  const name = rawName?.replace(/\.git$/, "");
  if (!owner || !name) {
    return {
      ok: false,
      message: "The URL must look like https://github.com/owner/repo.",
    };
  }
  if (!OWNER.test(owner) || !NAME.test(name) || name === "." || name === "..") {
    return { ok: false, message: "The owner or repository name is not valid." };
  }
  return { ok: true, url: `https://github.com/${owner}/${name}` };
}
