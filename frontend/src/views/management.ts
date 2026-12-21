import { PAGE_SIZE } from "../library";
import { episodePrimaryAction } from "../presentation";
import { t, localeTag, localizeMessage, countText } from "../i18n";
import { html, nothing } from "lit";
import { repeat } from "lit/directives/repeat.js";
import type { PlayPodApp } from "../main";
import type { Episode, Feed } from "../types";
import { fmt, date, icon, randomExclusionButton } from "../ui";
export function renderManagement(this: PlayPodApp) {
  const selected = this.feeds.find((f) => f.id === this.feedFilter);
  const ready = this.libraryReady;
  const queued = new Set(this.state?.queue.map((e) => e.id));
  const filters = [
    ["all", t("Alle")],
    ["marked", t("Für später")],
    ["new", t("Ungehört")],
    ["started", t("Angespielt")],
    ["completed", t("Gehört")],
    ["local", t("Lokale Medien")],
    ["downloaded", t("Heruntergeladen")],
    ["hidden", t("Ausgeblendet")],
  ];
  const reset = () =>
    this.changeLibrary({ query: "", filter: "all", feedFilter: null });
  const choose = async (id: number | null) => {
    const picker =
      this.renderRoot.querySelector<HTMLDetailsElement>(".podcast-picker");
    if (picker?.open) {
      picker.open = false;
      picker.querySelector("summary")?.focus();
    }
    this.changeLibrary({ feedFilter: id });
  };
  const podcasts = () =>
    html`<nav class="podcast-list" aria-label=${t("Sammlungen")}>
      <button
        class=${this.feedFilter === null ? "selected" : ""}
        aria-pressed=${this.feedFilter === null}
        @click=${() => void choose(null)}
      >
        ${t("Alle Sammlungen")}
      </button>
      ${this.feeds.map(
        (f) =>
          html`<button
            class=${this.feedFilter === f.id ? "selected" : ""}
            aria-pressed=${this.feedFilter === f.id}
            @click=${() => void choose(f.id)}
          >
            ${this.cover(f)}<span class="podcast-name"
              ><strong>${f.title}</strong><small>${collectionType(f)} · </small
              ><small
                >${countText(f.episode_count, "{count} Episode", "{count} Episoden")}${f.error ? html` · <span class="error-tag">${t("Fehler")}</span>` : nothing}</small
              ></span
            >${f.favorite ? icon("star") : nothing}
          </button>`,
      )}
    </nav>`;
  return html`<section aria-label=${t("Bibliothek")}>
    <div class="library-tools">
      <input
        type="search"
        placeholder=${t("Sammlung oder Episode suchen …")}
        aria-label=${t("Sammlung oder Episode suchen")}
        .value=${this.query}
        @input=${(ev: Event) => {
          this.changeLibrary(
            { query: (ev.target as HTMLInputElement).value, feedFilter: null },
            true,
          );
        }}
      />
      <button
        class="ghost"
        data-action="link-add"
        ?disabled=${!this.downloads.enabled || !this.downloads.ytdlp_enabled}
      >
        <span class="desktop-label">${t("Link importieren")}</span
        ><span class="mobile-label">${t("Import")}</span>
      </button>
      <button class="primary" data-action="feed-add">
        ${icon("plus")}<span class="desktop-label"
          >${t("Podcast hinzufügen")}</span
        ><span class="mobile-label">${t("Podcast")}</span>
      </button>
    </div>
    ${this.jobsError ? html`<p class="notice error-tag" role="alert">${this.jobsError}</p>` : nothing}
    ${this.downloads.error ? html`<p class="notice error-tag" role="alert">${localizeMessage(this.downloads.error)}</p>` : nothing}
    ${this.jobs.filter((j) => j.state === "running").map((j) => html`<p class="notice" role="status">${j.kind === "refresh" ? t("Feedaktualisierung") : j.kind === "media" ? t("Lokale Verzeichnisse") : t("URL-Prüfung")} · ${j.progress}/${j.total}</p>`)}
    <div class="library-layout">
      <aside class="podcast-sidebar">
        <div class="panel-head">
          <h2>${t("Sammlungen")}</h2>
          ${this.button("refresh", t("Alle aktualisieren"), "refresh")}
        </div>
        ${podcasts()}
        <div class="mobile-collection-tools">
          <details class="podcast-picker">
            <summary>
              ${selected ? this.cover(selected) : icon("library")}
              <span class="podcast-name"
                ><small>${t("Sammlung auswählen")}</small
                ><strong
                  >${selected?.title || t("Alle Sammlungen")}</strong
                ></span
              >
              <span class="picker-chevron" aria-hidden="true">⌄</span>
            </summary>
            ${podcasts()}
          </details>
          ${this.button("refresh", t("Alle aktualisieren"), "refresh")}
        </div>
      </aside>
      <article
        class="library-episodes anchored-section"
        id="episode-list"
        tabindex="-1"
      >
        <div class="library-heading">
          <div>
            <h2>${selected?.title || t("Episoden")}</h2>
            <p class="muted small">
              ${ready ? countText(this.total, "{count} Episode", "{count} Episoden") : nothing}
            </p>
          </div>
          ${selected ? feedActions.call(this, selected) : html`<button class="ghost small" data-action="cleanup">${t("Quellen prüfen")}</button>`}
        </div>
        ${selected?.error ? html`<p class="notice error-tag">${localizeMessage(selected.error)}</p>` : nothing}
        ${selected?.import_status && !selected.error && !selected.episode_count ? html`<p class="notice" role="status">${t("YouTube-Abgleich: {found} Einträge gefunden · {excluded} Shorts/aktive oder geplante Livestreams ausgeschlossen · {unavailable} nicht verfügbar · {initial_limit_skipped} durch Importgrenze ausgelassen.", selected.import_status)}</p>` : nothing}
        <div class="library-context">
          <span class="muted small"
            >${t("Wiedergabeziel")}:
            <strong
              >${this.target === null ? t("Verbindung wird aufgebaut") : this.target === "browser" ? t("Dieser Browser") : "MPD"}</strong
            ></span
          >
          ${this.query || this.feedFilter !== null || this.filter !== "all" ? html`<button class="ghost small" @click=${reset}>${t("Filter zurücksetzen")}</button>` : nothing}
        </div>
        <div class="tabs" aria-label=${t("Episoden filtern")}>
          ${filters.map(
            ([value, label]) =>
              html`<button
                class=${this.filter === value ? "active" : ""}
                aria-pressed=${this.filter === value}
                @click=${() => {
                  this.changeLibrary({ filter: value });
                }}
              >
                ${label}
              </button>`,
          )}
        </div>
        <label class="mobile-filter"
          >${t("Filter")}<select
            .value=${this.filter}
            @change=${(ev: Event) => {
              this.changeLibrary({
                filter: (ev.target as HTMLSelectElement).value,
              });
            }}
          >
            ${filters.map(
              ([value, label]) =>
                html`<option value=${value} .selected=${this.filter === value}>
                  ${label}
                </option>`,
            )}
          </select></label
        >
        ${
          this.managementError
            ? html`<div class="notice library-error" role="alert">
                <span
                  >${t("Bibliothek konnte nicht geladen werden.")}
                  ${this.managementError}</span
                >
                <button
                  class="ghost small"
                  @click=${() => void this.loadManagement()}
                >
                  ${t("Erneut versuchen")}
                </button>
              </div>`
            : nothing
        }
        <div
          class="library-results"
          aria-busy=${this.managementLoading && !ready}
        >
          ${!ready && !this.managementError ? html`<p class="notice" role="status">${t("Katalog wird geladen …")}</p>` : nothing}
          ${repeat(
            ready ? this.episodes : [],
            (e) => e.id,
            (e) => {
              const download = this.downloadFor(e.id);
              const primary = episodePrimaryAction(e, download);
              const needsDownload =
                primary === "download" || primary === "pending";
              const pending = primary === "pending";
              const inQueue = queued.has(e.id);
              return html`<article
                class="episode-row anchored-section ${this.highlightedEpisode === e.id ? "episode-highlight" : ""}"
                id=${`episode-${e.id}`}
                tabindex="-1"
              >
                ${this.cover(e)}
                <div class="item-text">
                  <p>
                    ${e.source_type === "web" ? html`<span class="source-label">YouTube</span> · ` : nothing}${e.podcast}
                    · ${date(e.published)} ·
                    ${e.duration ? fmt(e.duration) : t("Dauer unbekannt")}
                  </p>
                  <h3>
                    <button
                      class="episode-title"
                      data-action="details"
                      data-id=${e.id}
                    >
                      ${e.title}
                    </button>
                  </h3>
                  ${downloadInfo.call(this, e)}
                  <span class="episode-status"
                    >${e.completed ? t("Gehört") : e.last_started ? t("Angespielt · ") + fmt(e.position) : t("Ungehört")}${inQueue ? html` · ${t("In Warteschlange")}` : nothing}${e.availability === "unreachable" ? html` · <span class="error-tag">${t("Quelle nicht erreichbar")}</span>` : nothing}${e.local_source && !e.source_present ? html` · <span class="error-tag">${t("Datei fehlt")}</span>` : nothing}</span
                  >
                </div>
                <div class="episode-actions">
                  <button
                    class=${"icon ghost " + (e.bookmarked ? "on" : "")}
                    data-action="bookmark"
                    data-id=${e.id}
                    aria-label=${e.bookmarked ? t("Merker entfernen") : t("Für später merken")}
                    aria-pressed=${!!e.bookmarked}
                    ?disabled=${this.busy}
                  >
                    ${icon("bookmark")}
                  </button>
                  ${randomExclusionButton(e.id, e.title, e.random_excluded, this.busy)}
                  <button
                    class="ghost"
                    data-action="enqueue"
                    data-id=${e.id}
                    ?disabled=${this.busy || inQueue || !this.state}
                    title=${inQueue ? t("In Warteschlange") : t("Anhängen")}
                  >
                    ${icon(inQueue ? "check" : "plus")}<span
                      >${inQueue ? t("Angehängt") : t("Anhängen")}</span
                    >
                  </button>
                  <button
                    class="primary"
                    data-action=${needsDownload ? "download" : "play"}
                    data-id=${e.id}
                    ?disabled=${this.busy || !this.state || (needsDownload && (!this.downloads.enabled || !this.downloads.ytdlp_enabled || pending))}
                  >
                    ${icon(needsDownload ? "download" : "play")}<span
                      >${needsDownload ? (pending ? (download?.state === "running" ? t("Download läuft") : download?.state === "cancel_requested" ? t("Download wird abgebrochen …") : t("Download wartet")) : t("Herunterladen")) : primary === "resume" ? t("Fortsetzen") : t("Abspielen")}</span
                    >
                  </button>
                  <details class="action-menu">
                    <summary aria-label=${t("Weitere Aktionen")}>
                      ${icon("more")}
                    </summary>
                    <div class="menu-items">
                      <button
                        class="ghost"
                        data-action="details"
                        data-id=${e.id}
                      >
                        ${t("Beschreibung ansehen")}
                      </button>
                      ${primary === "download" ? nothing : downloadButton.call(this, e)}
                      ${e.feed_kind === "links" ? html`<button class="ghost danger" data-action="import-remove" data-id=${e.id}>${t("Import entfernen")}</button>` : nothing}
                      ${e.feed_kind?.startsWith("yt_") ? html`<button class="ghost" data-action="hide-episode" data-id=${e.id}>${e.hidden ? t("Wieder einblenden") : t("Ausblenden")}</button>` : nothing}
                      ${e.local_source && !e.url ? html`<button class="ghost danger" data-action="remove-local" data-id=${e.id}>${t("Aus Katalog entfernen")}</button>` : nothing}
                    </div>
                  </details>
                </div>
              </article>`;
            },
          )}
          ${
            ready && !this.episodes.length
              ? html`<div class="empty library-empty">
                  <p>
                    ${this.query ? t("Keine Podcasts oder Episoden zur Suche gefunden.") : !this.feeds.length && this.filter === "all" ? t("Deine Bibliothek ist noch leer.") : t("Keine Episoden für diesen Filter.")}
                  </p>
                  ${this.query || this.filter !== "all" || this.feedFilter !== null ? html`<button class="ghost" @click=${reset}>${t("Filter zurücksetzen")}</button>` : !this.feeds.length ? html`<button class="primary" data-action="feed-add">${icon("plus")}${t("Podcast hinzufügen")}</button>` : nothing}
                </div>`
              : nothing
          }
        </div>
        ${
          ready && this.total > PAGE_SIZE
            ? html`<div class="row spread pagination">
                <button
                  class="ghost"
                  ?disabled=${this.offset === 0}
                  @click=${() => void this.changeLibraryPage(Math.max(0, this.offset - PAGE_SIZE))}
                >
                  ${t("Zurück")}</button
                ><span class="muted small"
                  >${this.total ? this.offset + 1 : 0}–${Math.min(this.offset + PAGE_SIZE, this.total)}
                  ${t("von")} ${this.total}</span
                ><button
                  class="ghost"
                  ?disabled=${this.offset + PAGE_SIZE >= this.total}
                  @click=${() => void this.changeLibraryPage(this.offset + PAGE_SIZE)}
                >
                  ${t("Weitere")}
                </button>
              </div>`
            : nothing
        }
      </article>
    </div>
  </section>`;
}
function feedActions(this: PlayPodApp, f: Feed) {
  return html`<div class="feed-actions">
    ${f.kind === "rss" && this.downloads.enabled ? html`<button class="ghost small" data-action="feed-download" data-id=${f.id} ?disabled=${this.busy}>${t("Ungehörte herunterladen")}</button>` : nothing}${f.kind !== "local" ? html`<button class="ghost small" data-action="feed-delete-heard" data-id=${f.id} ?disabled=${this.busy}>${t("Gehörte Downloads löschen")}</button>` : nothing}
    <details class="action-menu">
      <summary aria-label=${t("Sammlungsaktionen")}>${icon("more")}</summary>
      <div class="menu-items">
        <button class="ghost" data-action="favorite" data-id=${f.id}>
          ${f.favorite ? t("Favorit entfernen") : t("Favorisieren")}
        </button>
        ${f.kind !== "links" ? html`<button class="ghost" data-action="refresh" data-id=${f.id}>${t("Aktualisieren")}</button>` : nothing}
        ${f.kind === "rss" ? html`<button class="ghost" data-action="feed-edit" data-id=${f.id}>${t("Podcast bearbeiten")}</button>` : nothing}
        <button class="ghost" data-action="cleanup">
          ${t("Quellen prüfen")}
        </button>
        ${f.kind !== "local" ? html`<button class="ghost danger" data-action="feed-delete" data-id=${f.id}>${t("Sammlung löschen")}</button>` : nothing}
      </div>
    </details>
  </div>`;
}
export function downloadInfo(this: PlayPodApp, e: Episode) {
  const d = this.downloadFor(e.id);
  if (!d) return nothing;
  const amount = `${(d.received / 1048576).toLocaleString(localeTag(), { maximumFractionDigits: 1 })} MB`;
  const text =
    d.state === "ready"
      ? this.downloads.online
        ? t("Heruntergeladen · ") + amount
        : t("Heruntergeladen")
      : d.state === "running"
        ? (d.phase === "processing"
            ? t("Audio wird vorbereitet · ")
            : t("Download · ")) +
          (d.total
            ? `${Math.min(100, Math.floor((d.received / d.total) * 100))} % · `
            : "") +
          amount
        : d.state === "queued"
          ? t("Download wartet")
          : d.state === "cancel_requested"
            ? t("Download wird abgebrochen …")
            : d.state === "deleted"
              ? t("Lokale Kopie gelöscht")
              : d.state === "cancelled"
                ? t("Download abgebrochen")
                : localizeMessage(d.error) || t("Download fehlgeschlagen");
  return html`<p
    class=${d.state === "error" || d.state === "missing" ? "error-tag small" : "muted small"}
  >
    ${text}
  </p>`;
}

function downloadButton(this: PlayPodApp, e: Episode) {
  if (!this.downloads.enabled || !e.url || e.local_source) return nothing;
  const d = this.downloadFor(e.id);
  if (d?.state === "ready" || d?.state === "missing")
    return html`<button
        class="ghost danger"
        data-action="download-delete"
        data-id=${e.id}
        ?disabled=${this.busy || d.in_use}
      >
        ${t("Lokale Kopie löschen")}</button
      >${d.in_use ? html`<span class="small muted">${t("Wird gerade verwendet")}</span>` : nothing}`;
  const pending =
    d && ["queued", "running", "cancel_requested"].includes(d.state);
  return html`<button
    class="ghost"
    data-action=${pending ? "download-cancel" : "download"}
    data-id=${e.id}
    ?disabled=${this.busy || d?.state === "cancel_requested"}
  >
    ${pending ? t("Download abbrechen") : t("Herunterladen")}
  </button>`;
}

function collectionType(f: Feed) {
  return f.kind === "yt_playlist"
    ? t("YT-Playlist")
    : f.kind === "yt_channel"
      ? t("YT-Kanal")
      : f.kind === "links"
        ? t("Einzelimporte")
        : f.kind === "local"
          ? t("Lokale Medien")
          : t("Podcast");
}
