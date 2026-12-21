import type { ApiRequest } from "./api.ts";
import type { Feed, Episode } from "./types.ts";

export const PAGE_SIZE = 50;

export type LibraryQuery = {
  query: string;
  filter: string;
  offset: number;
  feedId: number | null;
  language: string;
};

export async function loadLibrary(request: ApiRequest, query: LibraryQuery) {
  const args = new URLSearchParams({
    q: query.query,
    filter: query.filter,
    offset: String(query.offset),
    limit: String(PAGE_SIZE),
    language: query.language,
  });
  if (query.feedId) args.set("feed_id", String(query.feedId));
  const [feeds, result] = await Promise.all([
    request<Feed[]>(
      "feeds?" +
        new URLSearchParams({ q: query.query, language: query.language }),
    ),
    request<{ items: Episode[]; total: number }>("episodes?" + args),
  ]);
  return { feeds, ...result };
}

/** Identity of the displayed results, including the language. */
export function libraryKey(query: LibraryQuery): string {
  return JSON.stringify([
    query.query,
    query.filter,
    query.offset,
    query.feedId,
    query.language,
  ]);
}

export function validPageOffset(offset: number, total: number): number {
  return Math.min(
    offset,
    Math.max(0, Math.floor((total - 1) / PAGE_SIZE) * PAGE_SIZE),
  );
}

/** A deleted last-page item must not leave the user on an empty page. */
export async function loadLibraryPage(
  request: ApiRequest,
  query: LibraryQuery,
  current: () => boolean,
) {
  let page = query;
  let result = await loadLibrary(request, page);
  const offset = validPageOffset(page.offset, result.total);
  if (offset !== page.offset && current()) {
    page = { ...page, offset };
    result = await loadLibrary(request, page);
  }
  return { ...result, offset: page.offset, key: libraryKey(page) };
}
