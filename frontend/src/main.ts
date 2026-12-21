import {
  t,
  localeTag,
  applyLanguage,
  setLanguage,
  getLanguagePreference,
  getLocale,
  localizeMessage,
} from "./i18n";
import type {
  DownloadStatus,
  Episode,
  Feed,
  PlayerState,
  Config,
  Job,
  DialogState,
  ActivityEvent,
  ActivityPage,
} from "./types";
import { icon } from "./ui";
import { requestApi } from "./api";
import {
  MpdController,
  type PlaybackController,
  type PlaybackCommand,
} from "./playback";
import { libraryKey, loadLibraryPage, type LibraryQuery } from "./library";
import { BrowserPlayer } from "./browser-player";
import { DisplayClock } from "./display-clock";
import { Polling } from "./polling";
import { shortcut } from "./keyboard";
import { renderPlayer, queueItem, mini } from "./views/player";
import { renderManagement } from "./views/management";
import { renderActivity } from "./views/activity";
import { managementTarget } from "./activity";
import { renderConfig } from "./views/config";
import { renderDialog, feedForm, cleanupDialog } from "./views/dialogs";
import { LitElement, html, nothing, type PropertyValues } from "lit";
import { keyed } from "lit/directives/keyed.js";
import { registerPwa } from "./pwa";
import "./styles.css";

export class PlayPodApp extends LitElement {
  static properties = {
    linkKind: { state: true },
    linkAll: { state: true },
    state: { state: true },
    target: { state: true },
    savingSleep: { state: true },
    downloads: { state: true },
    feeds: { state: true },
    episodes: { state: true },
    total: { state: true },
    managementKey: { state: true },
    managementError: { state: true },
    managementLoading: { state: true },
    view: { state: true },
    filter: { state: true },
    feedFilter: { state: true },
    query: { state: true },
    config: { state: true },
    jobs: { state: true },
    dialog: { state: true },
    job: { state: true },
    message: { state: true },
    connectionError: { state: true },
    configError: { state: true },
    jobsError: { state: true },
    busy: { state: true },
    pendingCommands: { state: true },
    seekDraft: { state: true },
    volumeDraft: { state: true },
    offset: { state: true },
    activityItems: { state: true },
    activityFilter: { state: true },
    activityCursor: { state: true },
    activityLoaded: { state: true },
    activityLoading: { state: true },
    activityError: { state: true },
    highlightedEpisode: { state: true },
    activityUnseen: { state: true },
  };
  linkKind = "single";
  linkAll = false;
  state: PlayerState | null = null;
  target: "mpd" | "browser" | null = null;
  browser: BrowserPlayer | null = null;
  private mpdController = new MpdController((path, method, body) =>
    this.api(path, method, body),
  );
  browserReady: Promise<void> | null = null;
  downloads: DownloadStatus = {
    enabled: false,
    ytdlp_enabled: false,
    storage: { count: 0, bytes: 0, free_bytes: 0, orphan_bytes: 0 },
    online: false,
    error: "",
    items: [],
  };
  feeds: Feed[] = [];
  episodes: Episode[] = [];
  total = 0;
  managementKey = "";
  managementError = "";
  managementLoading = false;
  view = "player";
  filter = "all";
  feedFilter: number | null = null;
  query = "";
  config: Config | null = null;
  jobs: Job[] = [];
  dialog: DialogState | null = null;
  job: Job | null = null;
  message = "";
  connectionError = "";
  configError = "";
  jobsError = "";
  busy = false;
  seekDraft: number | null = null;
  volumeDraft: number | null = null;
  offset = 0;
  activityItems: ActivityEvent[] = [];
  activityFilter = "all";
  activityCursor: number | null = null;
  activityLoaded = false;
  activityLoading = false;
  activityError = "";
  activitySequence = 0;
  highlightedEpisode: number | null = null;
  routeSequence = 0;
  activityUnseen = 0;
  activityLatest = 0;
  activitySeen = 0;
  displayClock = new DisplayClock();
  polling = new Polling();
  private browserMetadataAt = -Infinity;
  private indexedDownloads?: DownloadStatus;
  private downloadsByEpisode = new Map<
    number,
    DownloadStatus["items"][number]
  >();
  downloadFor(id: number) {
    if (this.indexedDownloads !== this.downloads) {
      this.indexedDownloads = this.downloads;
      this.downloadsByEpisode = new Map(
        this.downloads.items.map((item) => [item.episode_id, item]),
      );
    }
    return this.downloadsByEpisode.get(id);
  }
  commandStates = new WeakSet<object>();
  poll?: number;
  searchTimer?: number;
  messageTimer?: number;
  sequence = 0;
  savingSleep = false;
  pendingCommands = 0;
  commandEpoch = 0;
  commandQueue: Promise<void> = Promise.resolve();
  dragId: number | null = null;
  createRenderRoot() {
    return this;
  }
  willUpdate(changed: PropertyValues) {
    if (changed.has("state") && this.state)
      this.displayClock.sync(
        this.state,
        performance.now(),
        this.commandStates.has(this.state),
      );
  }
  get announcementLabel() {
    return this.state?.announcement_kind === "mode"
      ? t("Modusansage")
      : this.state?.announcement_kind === "custom"
        ? t("Ansage")
        : t("Titelansage");
  }
  get nextLabel() {
    return this.state?.announcement_kind === "mode"
      ? t("Modusansage beenden und nächste Episode starten")
      : this.state?.announcement_kind === "custom"
        ? t("Ansage beenden und nächste Episode starten")
        : this.state?.phase === "announcement"
          ? t("Ansage überspringen und Episode starten")
          : this.state?.when_queue_empty === "stop"
            ? t("Nächste Episode aus der Warteschlange")
            : t("Nächste Episode: Warteschlange zuerst, sonst zufällig");
  }
  get canPlay() {
    return (
      !!this.state &&
      (this.state.phase === "announcement" ||
        !!this.state.current ||
        this.state.queue.length > 0 ||
        this.state.when_queue_empty !== "stop")
    );
  }
  get canNext() {
    return (
      !!this.state &&
      (this.state.phase === "announcement" ||
        this.state.queue.length > 0 ||
        this.state.when_queue_empty !== "stop")
    );
  }
  get displayElapsed() {
    return this.target === "browser" && this.browser
      ? this.browser.snapshot().elapsed
      : this.displayClock.read(performance.now()).elapsed;
  }
  get displayRemaining() {
    return this.target === "browser" && this.browser
      ? this.browser.left
      : this.displayClock.read(performance.now()).remaining;
  }
  connectedCallback() {
    super.connectedCallback();
    applyLanguage();
    this.readActivitySeen();
    window.addEventListener("playpod-language", this.onLanguage);
    window.addEventListener("languagechange", this.onSystemLanguage);
    registerPwa();
    this.view = this.route();
    void this.openManagementTarget();
    window.addEventListener("hashchange", this.onRoute);
    window.addEventListener("keydown", this.onKey);
    window.addEventListener("pagehide", this.onHide);
    void this.refresh();
    if (location.hash === "#config/sleep")
      void this.focusSection("sleep-config");
    if (location.hash === "#sleep")
      void this.updateComplete.then(() =>
        this.querySelector<HTMLButtonElement>('[data-action="sleep"]')?.focus(),
      );
    this.poll = window.setInterval(() => void this.refresh(), 2000);
  }
  disconnectedCallback() {
    super.disconnectedCallback();
    window.removeEventListener("playpod-language", this.onLanguage);
    window.removeEventListener("languagechange", this.onSystemLanguage);
    this.commandEpoch++;
    this.browser?.dispose();
    window.removeEventListener("pagehide", this.onHide);
    window.clearInterval(this.poll);
    window.clearTimeout(this.searchTimer);
    window.clearTimeout(this.messageTimer);
    window.removeEventListener("hashchange", this.onRoute);
    window.removeEventListener("keydown", this.onKey);
  }
  onLanguage = () => {
    this.requestUpdate();
    if (this.view === "management") void this.loadManagement();
    if (this.dialog?.kind === "details")
      void this.loadEpisodeDetails(this.dialog);
  };
  onSystemLanguage = () => {
    if (getLanguagePreference() === "auto") setLanguage("auto");
  };
  route() {
    return ["management", "activity", "config"].includes(
      location.hash.slice(1).split("/")[0],
    )
      ? location.hash.slice(1).split("/")[0]
      : "player";
  }
  onRoute = () => {
    this.view = this.route();
    clearTimeout(this.searchTimer);
    this.sequence++;
    this.managementLoading = false;
    this.managementError = "";
    this.offset = 0;
    this.highlightedEpisode = null;
    void this.openManagementTarget();
    if (!managementTarget(location.hash)) void this.loadManagement();
    if (this.view === "activity") void this.loadActivity();
    window.scrollTo({ top: 0 });
    if (location.hash === "#config/sleep")
      void this.focusSection("sleep-config");
    if (location.hash === "#sleep")
      void this.updateComplete.then(() =>
        this.querySelector<HTMLButtonElement>('[data-action="sleep"]')?.focus(),
      );
  };
  onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape" && !this.dialog) {
      const menus =
        this.querySelectorAll<HTMLDetailsElement>(".action-menu[open]");
      if (menus.length) {
        e.preventDefault();
        menus.forEach((menu) => {
          menu.open = false;
          menu.querySelector<HTMLElement>("summary")?.focus();
        });
        return;
      }
    }
    const target = e.target instanceof Element ? e.target : null;
    const action = shortcut(
      e,
      !!target?.closest(
        "input,textarea,select,[contenteditable]:not([contenteditable=false]),[role=textbox]",
      ),
      !!target?.closest("button,a,summary,[role=button]"),
      !!this.dialog,
    );
    if (action === "player") {
      e.preventDefault();
      this.view = "player";
      this.navigate("player");
      void this.updateComplete.then(() =>
        this.querySelector<HTMLElement>("main h1")?.focus(),
      );
      return;
    }
    if (action) {
      e.preventDefault();
      // Holding a volume key must not build up seconds of delayed commands.
      if (e.repeat && this.pendingCommands >= 2) return;
      void this.perform(() => this.action(action), true);
    }
  };
  onHide = () => {
    if (this.target === "browser") this.browser?.pause();
  };
  async ensureBrowser() {
    if (!this.browser) {
      this.browser = new BrowserPlayer(
        (path, method, body) => this.api(path, method, body),
        () => {
          if (this.target === "browser" && this.browser)
            this.state = this.browser.snapshot();
        },
      );
      this.browserReady = this.browser.init();
    }
    await this.browserReady;
  }
  async selectTarget(target: "mpd" | "browser") {
    if (target === "mpd" && !this.config?.mpd_configured) return;
    if (this.target === "browser") this.browser?.pause();
    if (target === "browser") await this.ensureBrowser();
    this.target = target;
    if (this.browser) {
      this.browser.active = target === "browser";
      this.browser.report();
    }
    try {
      localStorage.setItem("playpod.target", target);
    } catch {}
    this.state =
      target === "browser"
        ? this.browser!.snapshot()
        : await this.mpdController.getState();
    this.seekDraft = this.volumeDraft = null;
  }
  async api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    const result = await requestApi<T>(path, method, body);
    if (method !== "GET" && result && typeof result === "object")
      this.commandStates.add(result);
    return result;
  }
  private async playbackController(): Promise<PlaybackController> {
    if (this.target === "browser") {
      await this.ensureBrowser();
      return this.browser!;
    }
    return this.mpdController;
  }
  async executePlayback(command: PlaybackCommand) {
    const result = await (await this.playbackController()).execute(command);
    this.commandStates.add(result);
    return result;
  }
  async enqueuePlayback(id: number) {
    const result = await (await this.playbackController()).enqueue(id);
    this.commandStates.add(result.state);
    return result;
  }
  notify(text: string) {
    this.message = localizeMessage(text);
    clearTimeout(this.messageTimer);
    this.messageTimer = window.setTimeout(() => (this.message = ""), 4500);
  }
  async refresh(force = false) {
    if (this.pendingCommands) return;
    const epoch = this.commandEpoch;
    const current = () => epoch === this.commandEpoch && this.isConnected;
    const run = (key: string, interval: number, task: () => Promise<void>) =>
      this.polling.run(key, interval, epoch, task, force);
    const playerStatus = () =>
      run("player", 2000, async () => {
        try {
          const target = this.target;
          if (target === "browser") {
            await this.ensureBrowser();
            if (!current()) return;
            const metadataDue =
              force || performance.now() - this.browserMetadataAt >= 30000;
            if (metadataDue) this.browserMetadataAt = performance.now();
            await this.browser!.refreshCurrent(metadataDue);
            if (current()) this.state = this.browser!.snapshot();
          } else {
            const state = await this.mpdController.getState();
            if (current() && this.target === target) this.state = state;
          }
          if (current()) this.connectionError = "";
        } catch {
          if (current())
            this.connectionError = t(
              "Verbindung zu PlayPod unterbrochen. Status wird erneut abgefragt.",
            );
        }
      });

    const activeDownloads = this.downloads.items.some((d) =>
      ["queued", "running", "cancel_requested"].includes(d.state),
    );
    const activeJobs = this.jobs.some((j) => j.state === "running");
    await Promise.allSettled([
      playerStatus(),
      run("config", this.config ? 60000 : 2000, async () => {
        try {
          const config = await this.api<Config>("config");
          if (!current()) return;
          this.config = config;
          this.configError = "";
          if (this.target === null) {
            let saved = "";
            try {
              saved = localStorage.getItem("playpod.target") || "";
            } catch {}
            this.target =
              !config.mpd_configured || saved === "browser" ? "browser" : "mpd";
          }
          if (!config.mpd_configured && this.target === "mpd")
            this.target = "browser";
          if (this.target === "browser") {
            await this.ensureBrowser();
            if (!current()) return;
            this.browser!.sleepDefaults = config.sleep_defaults;
            this.state = this.browser!.snapshot();
          }
        } catch {
          if (current())
            this.configError = t("Einstellungen konnten nicht geladen werden");
        }
      }),
      run(
        "downloads",
        activeDownloads || !this.downloads.enabled || !this.downloads.online
          ? 2000
          : 30000,
        async () => {
          try {
            const status = await this.api<DownloadStatus>("downloads");
            if (current()) this.downloads = status;
          } catch {
            if (current())
              this.downloads = {
                ...this.downloads,
                online: false,
                error: t("Anfrage fehlgeschlagen"),
              };
          }
        },
      ),
      run("jobs", activeJobs ? 2000 : 20000, async () => {
        try {
          const jobs = await this.api<Job[]>("jobs");
          if (current()) {
            this.jobs = jobs;
            this.jobsError = "";
          }
        } catch {
          if (current())
            this.jobsError = t(
              "Hintergrundaufträge konnten nicht geladen werden",
            );
        }
      }),
      ...(this.view === "management"
        ? [
            run("library", 30000, async () => {
              await this.loadManagement();
            }),
          ]
        : []),
      run("activity-status", 30000, () => this.loadActivityStatus()),
      ...(this.view === "activity"
        ? [run("activity", 30000, () => this.loadActivity())]
        : []),
      ...(this.dialog?.kind === "cleanup" && this.job
        ? [
            run("cleanup", 2000, async () => {
              const job = await this.api<Job>("jobs/" + this.job!.id);
              if (
                current() &&
                this.dialog?.kind === "cleanup" &&
                this.job?.id === job.id
              )
                this.job = job;
            }),
          ]
        : []),
    ]);
  }
  get libraryQuery(): LibraryQuery {
    return {
      query: this.query,
      filter: this.filter,
      offset: this.offset,
      feedId: this.feedFilter,
      language: getLocale(),
    };
  }
  get libraryReady() {
    return this.managementKey === libraryKey(this.libraryQuery);
  }
  changeLibrary(
    patch: Partial<
      Pick<PlayPodApp, "query" | "filter" | "feedFilter" | "offset">
    >,
    debounce = false,
  ) {
    clearTimeout(this.searchTimer);
    this.sequence++;
    Object.assign(this, { offset: 0, highlightedEpisode: null, ...patch });
    this.managementError = "";
    this.managementLoading = true;
    if (debounce) {
      this.searchTimer = window.setTimeout(
        () => void this.loadManagement(),
        200,
      );
      return;
    }
    void this.loadManagement();
  }
  async changeLibraryPage(offset: number) {
    clearTimeout(this.searchTimer);
    this.offset = offset;
    this.highlightedEpisode = null;
    if (await this.loadManagement()) await this.focusSection("episode-list");
  }
  async loadManagement(): Promise<boolean> {
    if (this.view !== "management") return false;
    clearTimeout(this.searchTimer);
    const seq = ++this.sequence;
    const epoch = this.commandEpoch;
    const query = this.libraryQuery;
    const key = libraryKey(query);
    const current = () =>
      seq === this.sequence &&
      epoch === this.commandEpoch &&
      this.view === "management" &&
      key === libraryKey(this.libraryQuery);
    this.managementLoading = true;
    this.managementError = "";
    try {
      const result = await loadLibraryPage(
        (path, method, body) => this.api(path, method, body),
        query,
        current,
      );
      if (!current()) return false;
      this.offset = result.offset;
      this.feeds = result.feeds;
      this.episodes = result.items;
      this.total = result.total;
      this.managementKey = result.key;
      return true;
    } catch (e) {
      if (current())
        this.managementError = localizeMessage((e as Error).message);
      return false;
    } finally {
      if (seq === this.sequence) this.managementLoading = false;
    }
  }
  setActivityFilter(value: string) {
    this.activitySequence++;
    this.activityFilter = value;
    this.activityItems = [];
    this.activityCursor = null;
    this.activityLoaded = false;
    this.activityLoading = false;
    void this.loadActivity();
  }
  readActivitySeen() {
    try {
      const saved = Number(localStorage.getItem("playpod.activity.seen"));
      if (Number.isSafeInteger(saved) && saved >= 0) this.activitySeen = saved;
    } catch {}
  }
  async loadActivityStatus() {
    const epoch = this.commandEpoch;
    try {
      this.readActivitySeen();
      const status = await this.api<{ latest: number; unseen: number }>(
        `activity/status?after=${this.activitySeen}`,
      );
      if (epoch !== this.commandEpoch || !this.isConnected) return;
      this.activityLatest = status.latest;
      this.activityUnseen = status.unseen;
    } catch {
      /* Activity availability must not disrupt playback. */
    }
  }
  markActivitySeen() {
    if (this.view !== "activity" || document.visibilityState !== "visible")
      return;
    this.activitySeen = Math.max(
      this.activitySeen,
      this.activityLatest,
      ...this.activityItems.map((event) => event.id),
    );
    this.activityUnseen = 0;
    try {
      localStorage.setItem("playpod.activity.seen", String(this.activitySeen));
    } catch {}
  }
  async loadActivity(more = false) {
    if (this.view !== "activity" || this.activityLoading) return;
    const seq = ++this.activitySequence;
    const epoch = this.commandEpoch;
    this.activityLoading = true;
    const args = new URLSearchParams({ kind: this.activityFilter });
    if (more && this.activityCursor)
      args.set("before", String(this.activityCursor));
    try {
      const page = await this.api<ActivityPage>("activity?" + args);
      if (seq !== this.activitySequence || epoch !== this.commandEpoch) return;
      const overlaps = page.items.some((event) =>
        this.activityItems.some((old) => old.id === event.id),
      );
      const old =
        more || (overlaps && this.activityItems.length > 50)
          ? this.activityItems
          : [];
      const merged = new Map(
        [...old, ...page.items].map((event) => [event.id, event]),
      );
      this.activityItems = [...merged.values()]
        .filter((event) => event.created >= Date.now() / 1000 - 90 * 86400)
        .sort((a, b) => b.id - a.id);
      if (more || !old.length) this.activityCursor = page.next_cursor;
      this.activityLoaded = true;
      this.activityError = "";
      this.markActivitySeen();
    } catch (error) {
      if (seq === this.activitySequence) {
        this.activityError = (error as Error).message;
        this.activityLoaded = true;
      }
    } finally {
      if (seq === this.activitySequence) this.activityLoading = false;
    }
  }
  async openManagementTarget() {
    const seq = ++this.routeSequence;
    const target = managementTarget(location.hash);
    if (!target) return;
    // Invalidate any outgoing list request before resolving the target page.
    this.sequence++;
    try {
      const locationInfo =
        target.kind === "episodes"
          ? await this.api<{
              feed_id: number;
              offset: number;
              hidden?: boolean;
            }>(`episodes/${target.id}/location`)
          : { feed_id: target.id, offset: 0 };
      if (seq !== this.routeSequence || this.view !== "management") return;
      this.query = "";
      this.filter =
        "hidden" in locationInfo && locationInfo.hidden ? "hidden" : "all";
      this.feedFilter = locationInfo.feed_id;
      this.offset = locationInfo.offset;
      this.highlightedEpisode = target.kind === "episodes" ? target.id : null;
      await this.loadManagement();
      if (seq !== this.routeSequence) return;
      await this.focusSection(
        this.highlightedEpisode
          ? `episode-${this.highlightedEpisode}`
          : "episode-list",
      );
    } catch (error) {
      if (seq !== this.routeSequence) return;
      this.query = "";
      this.filter = "all";
      this.feedFilter = null;
      await this.loadManagement();
      this.notify((error as Error).message);
    }
  }
  perform(fn: () => Promise<unknown>, quiet = false): Promise<void> {
    this.pendingCommands++;
    this.commandEpoch++;
    const run = async () => {
      this.busy = !quiet;
      try {
        await fn();
      } catch (e) {
        this.notify((e as Error).message);
      } finally {
        this.busy = false;
        this.pendingCommands--;
        if (!this.pendingCommands) void this.refresh(true);
      }
    };
    this.commandQueue = this.commandQueue.then(run);
    return this.commandQueue;
  }
  navigate(view: string) {
    location.hash = view;
  }
  async focusSection(id: string) {
    await this.updateComplete;
    const section = this.querySelector<HTMLElement>("#" + id);
    section?.scrollIntoView({ block: "start", behavior: "instant" });
    section?.focus({ preventScroll: true });
  }
  async selectFeed(id: number) {
    this.feedFilter = id;
    this.offset = 0;
    await this.loadManagement();
    await this.focusSection("episode-list");
  }
  async open(d: DialogState) {
    this.dialog = d;
    await this.updateComplete;
    this.querySelector("dialog")?.showModal();
  }
  async loadEpisodeDetails(d: DialogState) {
    if (d.episode?.source_type !== "web") return;
    const language = getLocale();
    const pending = { ...d, loading: true, detailsError: "" };
    this.dialog = pending;
    try {
      const episode = await this.api<Episode>(
        `episodes/${d.episode.id}?language=${language}`,
      );
      if (this.dialog === pending && getLocale() === language) {
        this.dialog = {
          ...pending,
          episode,
          loading: false,
          detailsError: episode.metadata_error || "",
        };
        if (this.view === "management") void this.loadManagement();
      }
    } catch {
      if (this.dialog === pending && getLocale() === language)
        this.dialog = {
          ...pending,
          loading: false,
          detailsError: "YouTube-Details konnten nicht geladen werden.",
        };
    }
  }
  close() {
    this.querySelector("dialog")?.close();
    this.dialog = null;
    this.job = null;
  }
  confirm(title: string, body: string, confirm: () => Promise<void>) {
    void this.open({ kind: "confirm", title, body, confirm });
  }
  cover(ep: Episode | Feed | null, big = false) {
    let cover = ep
      ? "feed_cover" in ep
        ? ep.cover || ep.feed_cover
        : ep.cover
      : "";
    if (cover && !/^https?:\/\//i.test(cover)) cover = "";
    const text = ep ? ("podcast" in ep ? ep.podcast : ep.title) : "PLAYPOD";
    const color = ["sage", "rust", "blue", "violet"][(ep?.id || 0) % 4];
    return html`<div
      class="art ${big ? "big" : "mini"} ${color}"
      aria-hidden="true"
    >
      <strong
        >${text
          .split(/\s+/)
          .filter(Boolean)
          .slice(0, 2)
          .map((word) => word[0].toLocaleUpperCase())
          .join("")}</strong
      >${cover ? keyed(cover, html`<img src=${cover} alt="" loading=${big ? "eager" : "lazy"} @error=${(e: Event) => ((e.currentTarget as HTMLImageElement).hidden = true)} />`) : nothing}
    </div>`;
  }
  async action(action: string, id?: number) {
    const state = this.state;
    if (!state) return;
    switch (action) {
      case "volume-up":
      case "volume-down": {
        this.state = await this.executePlayback({
          kind: "volumeBy",
          delta: action === "volume-up" ? 5 : -5,
        });
        break;
      }
      case "sleep":
        this.state = await this.executePlayback(
          this.state?.sleep_mode
            ? { kind: "toggle", timer: "preserve" }
            : { kind: "sleep" },
        );
        break;
      case "normal":
        this.state = await this.executePlayback({ kind: "normal" });
        break;
      case "toggle":
        this.state = await this.executePlayback({
          kind: "toggle",
          timer: "preserve",
        });
        break;
      case "next":
      case "undo":
        this.state = await this.executePlayback({ kind: action });
        break;
      case "rewind":
      case "forward":
        this.state = await this.executePlayback({
          kind: "seekBy",
          offset: action === "forward" ? 30 : -30,
        });
        break;
      case "mode":
        this.state = await this.executePlayback({ kind: "toggleFavorites" });
        break;
      case "extend":
        this.state = await this.executePlayback({ kind: "extend", minutes: 5 });
        break;
      case "play":
        this.state = await this.executePlayback({
          kind: "playEpisode",
          episodeId: id!,
        });
        this.notify(
          this.state?.phase === "announcement"
            ? t("Titelansage gestartet.")
            : t("Wiedergabe gestartet."),
        );
        break;
      case "enqueue": {
        const r = await this.enqueuePlayback(id!);
        this.state = r.state;
        this.notify(
          r.added
            ? t("An Warteschlange angehängt.")
            : t("Bereits in der Warteschlange."),
        );
        break;
      }
      case "download":
        await this.api(`episodes/${id}/download`, "POST");
        this.notify(t("Download vorgemerkt."));
        break;
      case "download-cancel":
        await this.api(`episodes/${id}/download`, "DELETE");
        this.notify(t("Download wird abgebrochen."));
        break;
      case "bookmark": {
        const ep =
          state.current?.id === id
            ? state.current
            : this.episodes.find((e) => e.id === id);
        if (ep) {
          await this.api(`episodes/${id}/bookmark`, "PUT", {
            value: !ep.bookmarked,
          });
          this.notify(
            ep.bookmarked ? t("Merker entfernt.") : t("Für später gemerkt."),
          );
        }
        break;
      }
      case "queue-remove":
        this.state = await this.executePlayback({
          kind: "remove",
          episodeId: id!,
        });
        break;
      case "retry":
        this.state = await this.executePlayback({
          kind: "retry",
          episodeId: id!,
        });
        break;
      case "up":
      case "down":
      case "first": {
        const ids = state.queue.map((e) => e.id),
          index = ids.indexOf(id!);
        if (index < 0) return;
        const target =
          action === "first" ? 0 : index + (action === "up" ? -1 : 1);
        if (target < 0 || target >= ids.length) return;
        ids.splice(index, 1);
        ids.splice(target, 0, id!);
        await this.order(ids);
        break;
      }
      case "details": {
        const ep = await this.api<Episode>("episodes/" + id);
        await this.open({ kind: "details", episode: ep });
        void this.loadEpisodeDetails(this.dialog!);
        break;
      }
      case "favorite": {
        const f = this.feeds.find((f) => f.id === id);
        if (f)
          await this.api("feeds/" + id, "PUT", {
            url: f.url,
            favorite: !f.favorite,
          });
        break;
      }
      case "refresh": {
        const job = await this.api<{ job_id: string }>(
          id ? "feeds/" + id + "/refresh" : "feeds/refresh",
          "POST",
        );
        this.notify(
          this.feeds.find((f) => f.id === id)?.kind === "local"
            ? t("Lokaler Verzeichnisscan gestartet.")
            : t("Feedaktualisierung gestartet."),
        );
        void job;
        break;
      }
      case "scan-media":
        await this.api("media/scan", "POST");
        this.notify(t("Lokale Verzeichnisse werden eingelesen."));
        break;
    }
  }
  async order(ids: number[]) {
    if (this.state)
      this.state = await this.executePlayback({
        kind: "reorder",
        ids,
        revision: this.state.revision,
      });
  }
  onAction = (e: Event) => {
    if (
      e.target instanceof HTMLDetailsElement &&
      e.target.classList.contains("action-menu")
    )
      e.target.open = false;
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>(
      "button[data-action]",
    );
    this.querySelectorAll<HTMLDetailsElement>(".action-menu[open]").forEach(
      (menu) => {
        if (!menu.contains(e.target as Node)) menu.open = false;
      },
    );
    if (!b || b.disabled) return;
    const menu = b.closest<HTMLDetailsElement>(".action-menu");
    if (menu) {
      menu.open = false;
      menu.querySelector<HTMLElement>("summary")?.focus();
    }
    const action = b.dataset.action!,
      id = Number(b.dataset.id) || undefined;
    if (action === "random-excluded" && id) {
      const excluded = b.dataset.value === "true";
      void this.perform(async () => {
        await this.api(`episodes/${id}/random-excluded`, "PUT", {
          value: excluded,
        });
        this.episodes = this.episodes.map((episode) =>
          episode.id === id
            ? { ...episode, random_excluded: excluded }
            : episode,
        );
        this.activityItems = this.activityItems.map((event) =>
          event.episode_id === id
            ? { ...event, random_excluded: excluded }
            : event,
        );
      });
      return;
    }
    if (action === "link-add") {
      this.linkKind = "single";
      this.linkAll = false;
      void this.open({ kind: "link" });
      return;
    }
    if (action === "import-remove") {
      this.confirm(
        t("Import entfernen?"),
        t("Eintrag und heruntergeladene Audiodatei endgültig löschen?"),
        async () => {
          await this.api(`episodes/${id}`, "DELETE");
          this.close();
        },
      );
      return;
    }
    if (action === "hide-episode") {
      const ep = this.episodes.find((e) => e.id === id);
      void this.perform(async () => {
        await this.api(`episodes/${id}/hidden`, "PUT", { value: !ep?.hidden });
        await this.loadManagement();
      });
      return;
    }
    if (action === "download-delete") {
      const d = this.downloadFor(id!);
      this.confirm(
        t("Lokale Kopie löschen?"),
        t(
          "Die Audiodatei von „{title}“ wird gelöscht. Episode, Merker und Hörfortschritt bleiben erhalten.",
          { title: d?.title || t("Episode") },
        ) +
          " " +
          (this.episodes.find((e) => e.id === id)?.source_type === "web"
            ? t(
                "Zum erneuten Abspielen muss der Seitenlink wieder heruntergeladen werden.",
              )
            : t("Feedepisoden werden anschließend wieder gestreamt.")),
        async () => {
          await this.api(`episodes/${id}/download/file`, "DELETE");
          this.close();
          this.notify(t("Lokale Kopie gelöscht."));
        },
      );
      return;
    }
    if (action === "downloads-cleanup") {
      this.confirm(
        t("Verwaiste Downloads löschen?"),
        t(
          "Es werden nur nicht mehr zugeordnete Dateien im PlayPod-Downloadordner entfernt. Externe Medienverzeichnisse bleiben unverändert.",
        ),
        async () => {
          await this.api("downloads/cleanup", "POST");
          this.close();
        },
      );
      return;
    }
    if (action === "feed-delete-heard") {
      void this.perform(async () => {
        const preview = await this.api<{ count: number }>(
          `feeds/${id}/downloads/completed`,
        );
        if (!preview.count) {
          this.notify(t("Keine gehörten Downloads vorhanden."));
          return;
        }
        this.confirm(
          t("Gehörte Downloads löschen?"),
          t(
            "{count} lokale Kopien löschen? Episoden, Merker und Hörfortschritt bleiben erhalten. Verwendete Dateien werden ausgelassen.",
            { count: preview.count },
          ),
          async () => {
            const result = await this.api<{
              deleted: number;
              skipped: number;
              failed: number;
            }>(`feeds/${id}/downloads/completed`, "DELETE");
            this.close();
            this.notify(
              t(
                "{deleted} Kopien gelöscht · {skipped} verwendet · {failed} fehlgeschlagen",
                result,
              ),
            );
          },
        );
      });
      return;
    }
    if (action === "feed-download") {
      void this.perform(async () => {
        const preview = await this.api<{ count: number; ids: number[] }>(
          `feeds/${id}/downloads/preview`,
        );
        if (!preview.count) {
          this.notify(t("Keine ungehörten Episoden ohne Download vorhanden."));
          return;
        }
        this.confirm(
          t("Feedepisoden herunterladen?"),
          t(
            "{count} ungehörte Episoden werden nacheinander heruntergeladen. Bereits geladene oder vorgemerkte Folgen werden übersprungen. Die Gesamtgröße ist vorher nicht bekannt.",
            { count: preview.ids.length },
          ) +
            (preview.count > preview.ids.length
              ? t(" Pro Start werden höchstens 1000 Episoden vorgemerkt.")
              : ""),
          async () => {
            const r = await this.api<{ added: number }>(
              `feeds/${id}/downloads`,
              "POST",
              { ids: preview.ids },
            );
            this.close();
            this.notify(t("{count} Downloads vorgemerkt.", { count: r.added }));
          },
        );
      });
      return;
    }
    if (action === "clear") {
      this.confirm(
        t("Warteschlange leeren?"),
        t(
          "Die wartenden Einträge werden entfernt. Die aktuelle Wiedergabe läuft weiter.",
        ),
        async () => {
          this.state = await this.executePlayback({ kind: "clearQueue" });
          this.close();
        },
      );
      return;
    }
    if (action === "feed-add" || action === "feed-edit") {
      void this.open({
        kind: "feed",
        feed: this.feeds.find((f) => f.id === id),
      });
      return;
    }
    if (action === "link-clear") {
      const f = this.feeds.find((f) => f.id === id);
      if (f)
        this.confirm(
          t("Importliste leeren?"),
          t(
            "Alle Einträge aus „{title}“ samt Merkern, Hörfortschritt und Warteschlangeneinträgen entfernen? Eine zugehörige Wiedergabe stoppt. Die Sammlung und ihr Favoritenstatus bleiben erhalten. Audiodateien bleiben auf dem Datenträger und können unter Einstellungen als verwaiste Dateien aufgeräumt werden.",
            { title: f.title },
          ),
          async () => {
            await this.api("feeds/" + id + "/episodes", "DELETE");
            this.close();
          },
        );
      return;
    }
    if (action === "feed-delete") {
      const f = this.feeds.find((f) => f.id === id);
      if (f)
        this.confirm(
          t("Sammlung endgültig löschen?"),
          f.kind === "links" || f.kind.startsWith("yt_")
            ? t(
                "„{title}“ mit allen Einträgen und heruntergeladenen Audiodateien endgültig löschen?",
                { title: f.title },
              )
            : t(
                "„{title}“ samt Episoden, Merkern und Warteschlangeneinträgen löschen? Eine zugehörige Wiedergabe stoppt. Heruntergeladene Audiodateien bleiben bis zum Aufräumen verwaister Dateien erhalten.",
                { title: f.title },
              ),
          async () => {
            await this.api("feeds/" + id, "DELETE");
            if (this.feedFilter === id) this.feedFilter = null;
            this.close();
          },
        );
      return;
    }
    if (action === "remove-local") {
      this.confirm(
        t("Aus Katalog entfernen?"),
        t(
          "Die Audiodatei bleibt unverändert auf dem Datenträger. Ein erneuter Scan nimmt sie wieder auf. Merker und Fortschritt dieses Eintrags werden entfernt; eine zugehörige Wiedergabe stoppt.",
        ),
        async () => {
          await this.api("episodes/" + id, "DELETE");
          this.close();
        },
      );
      return;
    }
    if (action === "cleanup") {
      this.job = null;
      void this.open({ kind: "cleanup" });
      return;
    }
    if (action === "close") {
      this.close();
      return;
    }
    void this.perform(
      () => this.action(action, id),
      [
        "toggle",
        "sleep",
        "normal",
        "next",
        "undo",
        "rewind",
        "forward",
        "mode",
        "extend",
        "play",
        "bookmark",
      ].includes(action),
    );
  };
  button(
    action: string,
    label: string,
    iconName: string,
    id?: number,
    disabled = false,
  ) {
    return html`<button
      class="icon ghost"
      data-action=${action}
      data-id=${id || ""}
      aria-label=${label}
      title=${label}
      ?disabled=${disabled || this.busy}
    >
      ${icon(iconName)}
    </button>`;
  }
  nav(mobile = false) {
    return html`<nav
      class=${mobile ? "mobile-nav" : ""}
      aria-label=${mobile ? t("Hauptnavigation mobil") : t("Hauptnavigation")}
    >
      ${[
        ["player", t("Player"), "player"],
        ["management", t("Bibliothek"), "library"],
        ["activity", t("Aktivität"), "activity"],
        ["config", t("Einstellungen"), "config"],
      ].map(
        ([v, label, i]) =>
          html`<button
            class=${v === this.view ? "active" : ""}
            aria-current=${v === this.view ? "page" : nothing}
            aria-keyshortcuts=${v === "player" ? "P" : nothing}
            @click=${() => this.navigate(v)}
          >
            ${icon(i)}<span
              >${label}${v === "activity" && this.activityUnseen > 0 ? html`<span class="nav-count" aria-label=${t("{count} ungesehene Ereignisse", { count: this.activityUnseen })}>${this.activityUnseen > 99 ? "99+" : this.activityUnseen}</span>` : nothing}</span
            >
          </button>`,
      )}
    </nav>`;
  }
  render() {
    const state = this.state;
    return html`<div @click=${this.onAction}>
      <aside class="sidebar">
        <div class="brand">
          <a
            class="brand-mark"
            href="https://github.com/desirevolution/playpod"
            target="_blank"
            rel="noopener noreferrer"
            aria-label=${t("PlayPod auf GitHub öffnen (neuer Tab)")}
            title=${t("PlayPod auf GitHub öffnen (neuer Tab)")}
            >${icon("logo")}</a
          >PlayPod
        </div>
        ${this.nav()}
        <div class="sidebar-bottom">
          <p class="muted small">
            ${this.config?.version || t("Verbindung wird aufgebaut")}
          </p>
        </div>
      </aside>
      <main data-view=${this.view}>
        <header class="top">
          <div>
            <h1 tabindex="-1">
              ${{ player: t("Player"), management: t("Bibliothek"), activity: t("Aktivität"), config: t("Einstellungen") }[this.view]}
            </h1>
          </div>
        </header>
        ${this.connectionError ? html`<div class="error-banner" role="alert">${localizeMessage(this.connectionError)}</div>` : nothing}${state?.error ? html`<div class="error-banner" role="alert">${localizeMessage(state.error)}</div>` : nothing}${this.view === "player" ? this.renderPlayer() : this.view === "management" ? this.renderManagement() : this.view === "activity" ? renderActivity.call(this) : this.renderConfig()}
      </main>
      ${this.view !== "player" && state && (state.current || state.phase === "announcement" || state.waiting_download || state.queue.length || state.timer.enabled) ? this.mini() : nothing}${this.nav(true)}${this.message ? html`<div class="toast" role="status">${localizeMessage(this.message)}</div>` : nothing}${this.renderDialog()}
    </div>`;
  }
  renderPlayer() {
    return renderPlayer.call(this);
  }
  queueItem(e: Episode, i: number) {
    return queueItem.call(this, e, i);
  }
  mini() {
    return mini.call(this);
  }
  renderManagement() {
    return renderManagement.call(this);
  }
  renderConfig() {
    return renderConfig.call(this);
  }
  renderDialog() {
    return renderDialog.call(this);
  }
  feedForm(feed?: Feed) {
    return feedForm.call(this, feed);
  }
  cleanupDialog() {
    return cleanupDialog.call(this);
  }
}
customElements.define("playpod-app", PlayPodApp);
