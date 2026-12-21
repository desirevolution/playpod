import type { ApiRequest } from "./api.ts";
import type { PlayerState } from "./types.ts";

type TimerPolicy = "keep" | "default" | "preserve";

export type PlaybackCommand =
  | { kind: "play" | "toggle"; timer?: TimerPolicy }
  | { kind: "next"; timer?: Exclude<TimerPolicy, "preserve"> }
  | {
      kind:
        | "pause"
        | "sleep"
        | "normal"
        | "undo"
        | "toggleFavorites"
        | "clearQueue";
    }
  | { kind: "playEpisode"; episodeId: number; fromStart?: boolean }
  | { kind: "random"; enabled: boolean }
  | { kind: "seek"; position: number }
  | { kind: "seekBy"; offset: number }
  | { kind: "volume"; value: number }
  | { kind: "volumeBy"; delta: number }
  | { kind: "timer"; minutes: number }
  | { kind: "extend"; minutes: number }
  | { kind: "favorites"; enabled: boolean }
  | { kind: "reorder"; ids: number[]; revision: number }
  | { kind: "remove" | "retry"; episodeId: number };

export type QueueAdded = { added: boolean; state: PlayerState };

export interface PlaybackController {
  getState(): Promise<PlayerState>;
  execute(command: PlaybackCommand): Promise<PlayerState>;
  enqueue(episodeId: number): Promise<QueueAdded>;
}

/** The REST wire contract is only known here, not by the browser player/UI. */
export class MpdController implements PlaybackController {
  private request: ApiRequest;

  constructor(request: ApiRequest) {
    this.request = request;
  }

  getState() {
    return this.request<PlayerState>("state");
  }

  enqueue(episodeId: number) {
    return this.request<QueueAdded>("queue", "POST", { episode_id: episodeId });
  }

  execute(c: PlaybackCommand): Promise<PlayerState> {
    const request = (path: string, method = "POST", body?: unknown) =>
      this.request<PlayerState>(path, method, body);
    switch (c.kind) {
      case "play":
      case "toggle":
      case "next":
        return request(
          "playback/" + c.kind,
          "POST",
          c.timer === undefined ? undefined : { timer: c.timer },
        );
      case "pause":
      case "sleep":
      case "normal":
      case "undo":
        return request("playback/" + c.kind);
      case "playEpisode":
        return request("episodes/play", "POST", {
          episode_id: c.episodeId,
          ...(c.fromStart === undefined ? {} : { from_start: c.fromStart }),
        });
      case "random":
        return request("playback/random", "PUT", { value: c.enabled });
      case "seek":
        return request("seek", "POST", { position_seconds: c.position });
      case "seekBy":
        return request("seek", "POST", { offset_seconds: c.offset });
      case "volume":
        return request("volume", "PUT", { value: c.value });
      case "volumeBy":
        return request("volume/adjust", "POST", { delta: c.delta });
      case "timer":
        return request("timer", "PUT", { minutes: c.minutes });
      case "extend":
        return request("timer/extend", "POST", { minutes: c.minutes });
      case "favorites":
        return request("mode", "PUT", { favorites_only: c.enabled });
      case "toggleFavorites":
        return request("mode/toggle");
      case "reorder":
        return request("queue/order", "PUT", {
          ids: c.ids,
          revision: c.revision,
        });
      case "clearQueue":
        return request("queue", "DELETE");
      case "remove":
        return request("queue/" + c.episodeId, "DELETE");
      case "retry":
        return request("queue/" + c.episodeId + "/retry");
    }
  }
}
