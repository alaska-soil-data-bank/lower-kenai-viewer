const API_BASE = window.VIEWER_CONFIG.API_BASE;

let layerMetadata = {};
const geeLayers = {}; // layerId -> L.tileLayer, created on first use

// -----------------------------
// Map, basemaps, boundary
// -----------------------------

const basemaps = {
  "OpenStreetMap": L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors"
  }),
  "Satellite imagery": L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    {
      maxZoom: 19,
      attribution: "Tiles &copy; Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
    }
  )
};

const map = L.map("map", {
  center: [60.0, -151.42],
  zoom: 9,
  layers: [basemaps["OpenStreetMap"]]
});
L.control.scale().addTo(map);

for (const name of Object.keys(basemaps)) {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = "radio";
  input.name = "basemap";
  input.checked = name === "OpenStreetMap";
  input.addEventListener("change", () => {
    Object.values(basemaps).forEach((layer) => map.removeLayer(layer));
    basemaps[name].addTo(map);
  });
  label.append(input, ` ${name}`);
  document.getElementById("basemaps").append(label);
}

async function loadBoundary() {
  const boundary = L.geoJSON(await fetchJson("boundary.json"), {
    interactive: false,
    style: { color: "#111", weight: 2.5, fill: false }
  }).addTo(map);
  map.fitBounds(boundary.getBounds());

  document.getElementById("boundary-toggle").addEventListener("change", (e) => {
    if (e.target.checked) boundary.addTo(map);
    else map.removeLayer(boundary);
  });
}

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

// -----------------------------
// Grouped layer panel
// -----------------------------

function visibleLayerIds() {
  return Object.keys(layerMetadata).filter(
    (id) => geeLayers[id] && map.hasLayer(geeLayers[id])
  );
}

async function loadLayers() {
  const container = document.getElementById("groups");

  try {
    layerMetadata = await fetchJson(`${API_BASE}/layers`);
  } catch (error) {
    container.innerHTML = `<p class="error">Could not reach the layer service. Reload to try again.</p>`;
    return;
  }

  container.innerHTML = "";
  const groups = {};

  // Catalog order = panel order = draw order (first entry on top).
  const ids = Object.keys(layerMetadata);
  ids.forEach((id, index) => {
    const layer = layerMetadata[id];
    layer.zIndex = 100 + ids.length - index;

    if (!groups[layer.group]) {
      const details = document.createElement("details");
      details.className = "group";
      details.open = true;
      details.innerHTML = `<summary>${layer.group} <span class="count"></span></summary>`;
      container.append(details);
      groups[layer.group] = details;
    }
    groups[layer.group].append(buildLayerRow(id, layer));
  });

  updateCounts();
}

function buildLayerRow(id, layer) {
  const wrapper = document.createElement("div");
  wrapper.innerHTML = `
    <label class="row"><input type="checkbox" data-layer="${id}"> <span>${layer.name}</span></label>
    <div class="layer-body" hidden>
      <input type="range" min="0" max="1" step="0.05" value="${layer.opacity}"
             title="Opacity" aria-label="Opacity: ${layer.name}">
      <p class="error" hidden>Could not load this layer. Untick and tick it to retry.</p>
      ${legendHtml(layer)}
    </div>`;

  const checkbox = wrapper.querySelector("input[type=checkbox]");
  const body = wrapper.querySelector(".layer-body");
  const slider = wrapper.querySelector("input[type=range]");
  const error = wrapper.querySelector(".error");

  async function update() {
    body.hidden = !checkbox.checked;
    error.hidden = true;

    if (!checkbox.checked) {
      if (geeLayers[id]) map.removeLayer(geeLayers[id]);
      updateCounts();
      return;
    }

    try {
      if (!geeLayers[id]) {
        const data = await fetchJson(`${API_BASE}/tiles/${id}`);
        geeLayers[id] ??= L.tileLayer(data.tile_url, {
          zIndex: layer.zIndex,
          maxZoom: 19,
          attribution: "Google Earth Engine"
        });
      }
      // The box may have been unticked while the request was in flight.
      if (checkbox.checked) {
        geeLayers[id].setOpacity(Number(slider.value)).addTo(map);
      }
    } catch (e) {
      console.error(id, e);
      error.hidden = false;
    }
    updateCounts();
  }

  checkbox.addEventListener("change", update);
  slider.addEventListener("input", () => geeLayers[id]?.setOpacity(Number(slider.value)));

  if (layer.default_visible) {
    checkbox.checked = true;
    update();
  }
  return wrapper;
}

function updateCounts() {
  document.querySelectorAll("details.group").forEach((group) => {
    const on = group.querySelectorAll("input[data-layer]:checked").length;
    group.querySelector(".count").textContent = on ? `(${on} on)` : "";
  });
}

function legendHtml(layer) {
  if (layer.legend_type === "categorical") {
    // `legend` lets many classes share one legend row (e.g. 88 NWI codes).
    const rows = new Map();
    for (const cls of layer.classes) {
      const label = cls.legend || cls.label;
      // Optional `alpha` (0-1) becomes the last two digits of #RRGGBBAA.
      const alpha = Math.round((cls.alpha ?? 1) * 255).toString(16).padStart(2, "0");
      const color = cls.color + alpha;
      rows.set(`${label}|${color}`, { label, color });
    }
    return `<div class="legend-classes">${[...rows.values()]
      .map(
        (row) => `<div class="legend-row">
          <span class="legend-swatch" style="background:#${row.color}"></span>
          <span>${row.label}</span></div>`
      )
      .join("")}</div>`;
  }

  const { min, max, palette } = layer.vis;
  return `
    <div class="legend-gradient" style="background:linear-gradient(to right, ${palette
      .map((color) => `#${color}`)
      .join(", ")})"></div>
    <div class="legend-labels"><span>${min}${layer.unit}</span><span>${max}${layer.unit}</span></div>`;
}

// -----------------------------
// Click-to-query (all visible layers)
// -----------------------------

function formatValue(value, layer) {
  if (value === null || value === undefined) return "No data";

  if (layer.legend_type === "categorical") {
    const match = layer.classes.find((cls) => cls.value === value);
    if (match) return match.label;
    if (value === 0 && layer.absent_label) return layer.absent_label;
    return `Class ${value}`;
  }
  return `${value.toFixed(1)}${layer.unit}`;
}

map.on("click", async (e) => {
  const { lat, lng } = e.latlng.wrap();
  const ids = visibleLayerIds();
  const where = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
  const popup = L.popup({ maxWidth: 340 })
    .setLatLng(e.latlng)
    .setContent(ids.length ? "Querying visible layers…" : "Turn on a layer to query its value.")
    .openOn(map);

  if (!ids.length) return;

  const rows = await Promise.all(
    ids.map(async (id) => {
      const layer = layerMetadata[id];
      let text;
      try {
        let url = `${API_BASE}/value/${id}?lat=${lat}&lon=${lng}`;
        if (layer.click_radius_px) {
          // Point layers: find the nearest point within a few screen pixels.
          const edge = map.containerPointToLatLng(
            map.latLngToContainerPoint(e.latlng).add([layer.click_radius_px, 0])
          );
          url += `&radius_m=${Math.min(e.latlng.distanceTo(edge), 20000)}`;
        }
        const data = await fetchJson(url);
        text = data.text ?? formatValue(data.value, layer);
      } catch (error) {
        text = "Query failed";
      }
      return `<tr><td>${layer.group}<br>${layer.name}</td><td><strong>${text}</strong></td></tr>`;
    })
  );
  popup.setContent(`<table class="values">${rows.join("")}</table>${where}`);
});

// -----------------------------
// Locate me
// -----------------------------

const LocateControl = L.Control.extend({
  options: { position: "topleft" },
  onAdd() {
    const button = L.DomUtil.create("button", "locate-button");
    button.textContent = "📍 Locate me";
    button.title = "Zoom to my current location";
    L.DomEvent.disableClickPropagation(button);
    L.DomEvent.on(button, "click", () =>
      map.locate({ setView: true, maxZoom: 14, enableHighAccuracy: true })
    );
    return button;
  }
});
map.addControl(new LocateControl());

const locationMarker = L.layerGroup().addTo(map);

map.on("locationfound", (e) => {
  locationMarker.clearLayers();
  L.circle(e.latlng, { radius: e.accuracy, interactive: false }).addTo(locationMarker);
  L.marker(e.latlng)
    .addTo(locationMarker)
    .bindPopup(`You are here (±${Math.round(e.accuracy)} m)`)
    .openPopup();
});
map.on("locationerror", (e) => alert("Location unavailable: " + e.message));

// -----------------------------
// Start
// -----------------------------

const toggle = document.getElementById("panel-toggle");
toggle.addEventListener("click", () => {
  const closed = document.getElementById("panel").classList.toggle("closed");
  toggle.setAttribute("aria-expanded", String(!closed));
});
if (window.innerWidth <= 600) toggle.click();

loadBoundary().catch((e) => console.error("Boundary failed to load", e));
loadLayers();
