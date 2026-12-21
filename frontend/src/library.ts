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
