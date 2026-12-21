import type { PlayerState, Episode, Download } from "./types.ts";

/** Display-only status, using the authoritative player snapshot. */
export function playbackStatus(state: PlayerState | null) {
  if (!state) return "connecting";
  if (state.state === "error") return "error";
  if (state.waiting_download) return "waiting";
  if (state.phase === "announcement")
    return state.state === "pause" ? "announcementPaused" : "announcement";
  if (state.state === "play") return "playing";
  if (state.current?.completed) return "finished";
  if (state.state === "pause") return "paused";
  return "idle";
}

export function timerStatus(state: PlayerState | null) {
  if (!state?.timer.enabled) return "off";
  if (state.waiting_download) return "waiting";
  if (state.timer.suspended) return "suspended";
  if (state.phase === "announcement" && !state.timer.run_active)
    return "afterAnnouncement";
  if (state.state === "play") return "running";
  if (state.timer.remaining <= 0) return "expired";
  return state.timer.run_active ? "paused" : "ready";
}

/** Move to the original target index, in either drag direction. */
export function moveQueueItem(ids: number[], id: number, targetId: number) {
  const from = ids.indexOf(id);
  const to = ids.indexOf(targetId);
  if (from < 0 || to < 0 || from === to) return null;
  const next = [...ids];
  next.splice(from, 1);
  next.splice(to, 0, id);
  return next;
}

/** A web import needs a local copy; a queued download must not be submitted again. */
export function episodePrimaryAction(
  episode: Pick<Episode, "source_type" | "last_started" | "completed">,
  download?: Pick<Download, "state">,
) {
  if (episode.source_type === "web" && download?.state !== "ready") {
    if (
      download &&
      ["queued", "running", "cancel_requested"].includes(download.state)
    )
      return "pending";
    return "download";
  }
  return episode.last_started && !episode.completed ? "resume" : "play";
}
