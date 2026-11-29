const CARD_TYPE = "atomberg-metrics-card";
const MONTH_MINUTES = 30 * 24 * 60;

class AtombergMetricsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }

  static getStubConfig() {
    return {};
  }

  static formatRuntime(value) {
    const seconds = Number(value);
    if (!Number.isFinite(seconds) || seconds < 0) {
      return "Unavailable";
    }

    const totalMinutes = Math.floor(seconds / 60);
    const months = Math.floor(totalMinutes / MONTH_MINUTES);
    let remainder = totalMinutes % MONTH_MINUTES;
    const days = Math.floor(remainder / (24 * 60));
    remainder %= 24 * 60;
    const hoursRemainder = Math.floor(remainder / 60);
    const minutes = remainder % 60;
    return `${months} mo ${days} days ${hoursRemainder} hr ${minutes} min`;
  }

  setConfig(config) {
    this._config = config;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  getCardSize() {
    return 2;
  }

  _render() {
    if (!this._hass || !this.shadowRoot) {
      return;
    }

    const card = document.createElement("ha-card");
    card.setAttribute("header", this._config?.title || "Atomberg fan metrics");

    const style = document.createElement("style");
    style.textContent = `
      .content { padding: 16px; }
      .description { color: var(--secondary-text-color); margin-bottom: 16px; }
      .metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 16px; }
      .metric-label { color: var(--secondary-text-color); font-size: 0.9em; }
      .metric-value { font-size: 1.35em; margin-top: 4px; }
      .status { color: var(--secondary-text-color); font-size: 0.85em; margin-top: 16px; }
    `;

    const content = document.createElement("div");
    content.className = "content";

    const description = document.createElement("div");
    description.className = "description";
    description.textContent =
      "Totals use each fan's last-known value. Runtime months are 30 days.";
    content.append(description);

    const metrics = document.createElement("div");
    metrics.className = "metrics";
    const aggregateStates = Object.values(this._hass.states).filter(
      (candidate) => candidate.attributes?.atomberg_scope === "aggregate",
    );
    const definitions = [
      [
        "runtime",
        "Total runtime",
        (state) =>
          AtombergMetricsCard.formatRuntime(
            state.attributes?.runtime_seconds ?? Number(state.state) * 3600,
          ),
      ],
      ["energy", "Energy used", (state) => formatQuantity(state, "kWh")],
      ["co2_saved", "Estimated CO2 saved", (state) => formatQuantity(state, "kg")],
    ];

    for (const [metricKey, label, formatter] of definitions) {
      const state = aggregateStates.find(
        (candidate) => candidate.attributes?.atomberg_metric === metricKey,
      );
      const item = document.createElement("div");
      const metricLabel = document.createElement("div");
      metricLabel.className = "metric-label";
      metricLabel.textContent = label;
      const value = document.createElement("div");
      value.className = "metric-value";
      value.textContent =
        state && state.state !== "unavailable"
          ? formatter(state)
          : "Waiting for data";
      item.append(metricLabel, value);
      metrics.append(item);
    }
    content.append(metrics);

    const runtimeState = aggregateStates.find(
      (candidate) => candidate.attributes?.atomberg_metric === "runtime",
    );
    const status = document.createElement("div");
    status.className = "status";
    if (runtimeState) {
      status.textContent =
        `Runtime fans with data: ${Number(runtimeState.attributes?.fans_with_data) || 0}` +
        ` · stale: ${Number(runtimeState.attributes?.stale_fans) || 0}`;
      content.append(status);
    }

    card.append(style, content);
    this.shadowRoot.replaceChildren(card);
  }
}

function formatQuantity(state, defaultUnit) {
  const value = Number(state.state);
  if (!Number.isFinite(value)) {
    return "Unavailable";
  }
  const unit = state.attributes?.unit_of_measurement || defaultUnit;
  return `${value.toFixed(2)} ${unit}`;
}

if (!customElements.get(CARD_TYPE)) {
  customElements.define(CARD_TYPE, AtombergMetricsCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: CARD_TYPE,
  name: "Atomberg fan metrics",
  description:
    "Show aggregate runtime, energy use, and estimated CO2 savings for Atomberg fans.",
  preview: true,
});
