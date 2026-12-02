import { LitElement, css, html, nothing, type PropertyValues } from "lit";
import {
  LAYER_NAMES,
  asWsError,
  getStage,
  saveLayer,
  subscribeLayers,
  type HomeAssistant,
  type LayerEvent,
  type Layers,
} from "./api";

type Status =
  | { kind: "idle" }
  | { kind: "saved"; hash: string }
  | { kind: "stale" }
  | { kind: "conflict"; hash: string | null }
  | { kind: "error"; message: string };

const short = (hash: string | null | undefined): string =>
  hash ? hash.slice(0, 12) : "missing";

export class FloormapCard extends LitElement {
  static properties = {
    hass: { attribute: false },
    _layers: { state: true },
    _selected: { state: true },
    _draft: { state: true },
    _dirty: { state: true },
    _saving: { state: true },
    _status: { state: true },
  };

  hass?: HomeAssistant;
  private _layers?: Layers;
  private _selected = "devices.usda";
  private _draft = "";
  private _baseHash: string | null = null;
  private _dirty = false;
  private _saving = false;
  private _status: Status = { kind: "idle" };
  private _eventDuringSave?: string | null;
  private _unsubscribe?: Promise<() => Promise<void>>;

  setConfig(_config: Record<string, unknown>): void {}

  getCardSize(): number {
    return 8;
  }

  static getStubConfig(): Record<string, unknown> {
    return {};
  }

  connectedCallback(): void {
    super.connectedCallback();
    if (this.hass) this._connect();
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    const unsubscribe = this._unsubscribe;
    this._unsubscribe = undefined;
    unsubscribe?.then((unsub) => unsub()).catch(() => undefined);
  }

  protected updated(changed: PropertyValues): void {
    if (changed.has("hass") && this.hass && !this._unsubscribe && this.isConnected) {
      this._connect();
    }
  }

  private _connect(): void {
    if (!this.hass || this._unsubscribe) return;
    this._unsubscribe = subscribeLayers(this.hass, (event) => this._onEvent(event));
    this._unsubscribe.catch((error) => {
      this._unsubscribe = undefined;
      this._status = { kind: "error", message: asWsError(error).message };
    });
    void this._load();
  }

  private async _load(): Promise<void> {
    if (!this.hass) return;
    try {
      this._layers = await getStage(this.hass);
      if (!this._dirty) this._takeLayer();
    } catch (error) {
      this._status = { kind: "error", message: asWsError(error).message };
    }
  }

  private _takeLayer(): void {
    const layer = this._layers?.[this._selected];
    this._draft = layer?.text ?? "";
    this._baseHash = layer?.hash ?? null;
    this._dirty = false;
  }

  private _onEvent(event: LayerEvent): void {
    if (this._saving && event.name === this._selected) {
      this._eventDuringSave = event.hash;
      return;
    }
    const layer = this._layers?.[event.name];
    if (!this._layers || !layer || layer.hash === event.hash) return;
    this._layers = { ...this._layers, [event.name]: { ...layer, hash: event.hash } };
    if (event.name === this._selected && this._dirty && event.hash !== this._baseHash) {
      this._status = { kind: "stale" };
    }
    void this._load();
  }

  private async _save(): Promise<void> {
    if (!this.hass || this._saving) return;
    const name = this._selected;
    const text = this._draft;
    this._saving = true;
    this._eventDuringSave = undefined;
    try {
      const hash = await saveLayer(this.hass, name, text, this._baseHash);
      this._baseHash = hash;
      this._dirty = this._draft !== text;
      this._layers = { ...this._layers, [name]: { text, hash } };
      this._status = { kind: "saved", hash };
      if (this._eventDuringSave !== undefined && this._eventDuringSave !== hash) {
        void this._load();
      }
    } catch (error) {
      const wsError = asWsError(error);
      this._status =
        wsError.code === "conflict"
          ? { kind: "conflict", hash: wsError.hash ?? null }
          : { kind: "error", message: wsError.message };
    } finally {
      this._saving = false;
    }
  }

  private async _loadFromDisk(): Promise<void> {
    this._dirty = false;
    this._status = { kind: "idle" };
    await this._load();
  }

  private async _overwrite(hash: string | null): Promise<void> {
    this._baseHash = hash;
    await this._save();
  }

  private _revert(): void {
    this._takeLayer();
    this._status = { kind: "idle" };
  }

  private _select(event: Event): void {
    const select = event.target as HTMLSelectElement;
    if (this._dirty && !confirm(`Discard unsaved changes to ${this._selected}?`)) {
      select.value = this._selected;
      return;
    }
    this._selected = select.value;
    this._takeLayer();
    this._status = { kind: "idle" };
  }

  private _input(event: Event): void {
    this._draft = (event.target as HTMLTextAreaElement).value;
    this._dirty = true;
  }

  protected render() {
    const isAdmin = this.hass?.user?.is_admin ?? false;
    return html`
      <ha-card header="floormap">
        <div class="card-content">
          ${this._layers
            ? html`<table>
                <tbody>
                  ${LAYER_NAMES.map(
                    (name) => html`<tr class=${name === this._selected ? "selected" : ""}>
                      <td>${name}</td>
                      <td class="hash" title=${this._layers?.[name]?.hash ?? ""}>
                        ${short(this._layers?.[name]?.hash)}
                      </td>
                    </tr>`,
                  )}
                </tbody>
              </table>`
            : html`<p>Loading layers…</p>`}
          <label>
            Layer
            <select @change=${this._select}>
              ${LAYER_NAMES.map(
                (name) =>
                  html`<option value=${name} ?selected=${name === this._selected}>${name}</option>`,
              )}
            </select>
          </label>
          <textarea
            spellcheck="false"
            .value=${this._draft}
            @input=${this._input}
          ></textarea>
          <div class="actions">
            <button
              ?disabled=${!this._dirty || this._saving || !isAdmin}
              @click=${this._save}
            >
              Save
            </button>
            <button ?disabled=${!this._dirty || this._saving} @click=${this._revert}>
              Revert
            </button>
            <span class="base">base ${short(this._baseHash)}</span>
          </div>
          ${isAdmin ? nothing : html`<p class="note">Saving needs an admin user.</p>`}
          ${this._renderStatus()}
        </div>
      </ha-card>
    `;
  }

  private _renderStatus() {
    const status = this._status;
    switch (status.kind) {
      case "idle":
        return nothing;
      case "saved":
        return html`<p class="note">Saved as ${short(status.hash)}.</p>`;
      case "stale":
        return html`<p class="warning">
          ${this._selected} changed outside this editor. Saving will report a conflict.
        </p>`;
      case "conflict":
        return html`<div class="warning">
          <p>
            Conflict: ${this._selected} changed since ${short(this._baseHash)}. It is now
            ${short(status.hash)}.
          </p>
          <button @click=${this._loadFromDisk}>Load the current file</button>
          <button @click=${() => this._overwrite(status.hash)}>Overwrite with mine</button>
        </div>`;
      case "error":
        return html`<p class="warning">${status.message}</p>`;
    }
  }

  static styles = css`
    .card-content {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    table {
      border-collapse: collapse;
      font-size: 0.9em;
    }
    td {
      padding: 2px 12px 2px 0;
    }
    tr.selected td {
      font-weight: bold;
    }
    .hash,
    .base {
      font-family: var(--code-font-family, monospace);
    }
    textarea {
      min-height: 240px;
      font-family: var(--code-font-family, monospace);
      font-size: 0.85em;
      resize: vertical;
      color: var(--primary-text-color);
      background: var(--code-editor-background-color, var(--card-background-color));
      border: 1px solid var(--divider-color);
    }
    .actions {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .base {
      color: var(--secondary-text-color);
      font-size: 0.85em;
    }
    .note {
      color: var(--secondary-text-color);
      margin: 0;
    }
    .warning {
      color: var(--error-color);
      margin: 0;
    }
  `;
}

if (!customElements.get("floormap-card")) {
  customElements.define("floormap-card", FloormapCard);
}

declare global {
  interface Window {
    customCards?: Array<{ type: string; name: string; description: string }>;
  }
}

window.customCards ??= [];
if (!window.customCards.some((card) => card.type === "floormap-card")) {
  window.customCards.push({
    type: "floormap-card",
    name: "floormap",
    description: "Lists the floormap USD layers and edits one as text.",
  });
}
