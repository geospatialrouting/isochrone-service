"""The zero-build map UI.

One HTML document, no npm, no bundler, no CDN: a small slippy map written
against the DOM directly, with the isochrone drawn as an SVG overlay. The whole
thing is under 20 kB and is served inline from ``GET /``.

Writing the map by hand rather than pulling in a mapping library is a deliberate
trade. A tile layer plus an SVG overlay is roughly two hundred lines of
Web Mercator arithmetic, and in exchange the service has no front-end build
step, no third-party JavaScript to audit or update, and works on an air-gapped
network as long as the configured tile server is reachable.

Runtime configuration (tile URL, attribution, defaults) is injected as a JSON
blob rather than templated into the JavaScript, so an operator-supplied
attribution string cannot break the script or inject markup.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, types only
    from .settings import Settings

__all__ = ["render_map_page"]

CREDIT_URL = "https://www.geospatialrouting.com"


def render_map_page(settings: Settings) -> str:
    """Return the complete HTML document for the map UI.

    ``settings`` supplies the tile template, its attribution and the service
    defaults so the controls start on the same values the API would use.
    """
    config = {
        "tileUrl": settings.tile_url,
        "attribution": settings.tile_attribution,
        "engine": settings.engine,
        "resolution": settings.default_resolution,
        "maxBudgets": settings.max_budgets,
        "maxBudgetSeconds": settings.max_budget_seconds,
    }
    return _PAGE.replace("__CONFIG__", json.dumps(config))


_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Isochrone service</title>
<style>
:root {
  color-scheme: light dark;
  --bg: #f6f7f9; --panel: #ffffff; --ink: #16181d; --muted: #5b6270;
  --line: #d9dde4; --accent: #1f6feb; --shadow: 0 1px 3px rgba(0,0,0,.12);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --panel: #161b22; --ink: #e6edf3; --muted: #8b949e;
    --line: #30363d; --accent: #4c8dff; --shadow: 0 1px 3px rgba(0,0,0,.5);
  }
}
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body {
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  background: var(--bg); color: var(--ink);
  display: grid; grid-template-columns: 320px 1fr; height: 100vh;
}
@media (max-width: 820px) {
  body { grid-template-columns: 1fr; grid-template-rows: auto 1fr; height: auto; min-height: 100vh; }
  #panel { max-height: 46vh; }
  #map { min-height: 54vh; }
}
#panel {
  background: var(--panel); border-right: 1px solid var(--line);
  padding: 18px; overflow-y: auto; display: flex; flex-direction: column; gap: 14px;
}
h1 { font-size: 16px; margin: 0; letter-spacing: -.01em; }
h1 span { color: var(--muted); font-weight: 400; }
label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; text-transform: uppercase; letter-spacing: .04em; }
input, select, button, textarea {
  font: inherit; color: var(--ink); background: var(--bg);
  border: 1px solid var(--line); border-radius: 6px; padding: 7px 9px; width: 100%;
}
button { cursor: pointer; background: var(--accent); color: #fff; border-color: transparent; font-weight: 600; }
button.secondary { background: var(--bg); color: var(--ink); border-color: var(--line); font-weight: 500; }
button:disabled { opacity: .55; cursor: progress; }
.row { display: flex; gap: 8px; }
.field { flex: 1; min-width: 0; }
#legend { display: flex; flex-direction: column; gap: 6px; }
.legend-item { display: flex; align-items: center; gap: 8px; font-variant-numeric: tabular-nums; }
.swatch { width: 14px; height: 14px; border-radius: 3px; flex: none; border: 1px solid rgba(0,0,0,.25); }
.legend-item small { color: var(--muted); margin-left: auto; }
#status { font-size: 12px; color: var(--muted); min-height: 1.4em; }
#status.error { color: #d1242f; }
#map { position: relative; overflow: hidden; background: var(--bg); touch-action: none; cursor: grab; }
#map.dragging { cursor: grabbing; }
#tiles, #overlay, #marker-layer { position: absolute; inset: 0; }
#tiles img { position: absolute; width: 256px; height: 256px; user-select: none; -webkit-user-drag: none; }
#overlay { pointer-events: none; }
#marker { position: absolute; width: 14px; height: 14px; margin: -7px 0 0 -7px; border-radius: 50%;
  background: var(--accent); border: 2px solid #fff; box-shadow: var(--shadow); }
.map-btns { position: absolute; top: 10px; right: 10px; display: flex; flex-direction: column; gap: 6px; z-index: 5; }
.map-btns button { width: 34px; height: 34px; padding: 0; font-size: 18px; line-height: 1; box-shadow: var(--shadow); }
#attr { position: absolute; bottom: 0; right: 0; z-index: 5; font-size: 11px; padding: 2px 6px;
  background: color-mix(in srgb, var(--panel) 82%, transparent); color: var(--muted); }
#attr a { color: inherit; }
footer { font-size: 12px; color: var(--muted); border-top: 1px solid var(--line); padding-top: 10px; margin-top: auto; }
footer a { color: var(--accent); }
</style>
</head>
<body>
<div id="panel">
  <h1>Isochrone service <span id="engine"></span></h1>

  <div>
    <label for="origin">Origin (lat, lon)</label>
    <input id="origin" value="52.3702, 4.8952" spellcheck="false">
  </div>

  <div class="row">
    <div class="field">
      <label for="mode">Mode</label>
      <select id="mode">
        <option value="car">Car</option>
        <option value="bike">Bike</option>
        <option value="foot">Foot</option>
      </select>
    </div>
    <div class="field">
      <label for="output">Output</label>
      <select id="output">
        <option value="cumulative">Cumulative</option>
        <option value="bands">Bands</option>
      </select>
    </div>
  </div>

  <div>
    <label for="budgets">Time budgets (minutes, comma separated)</label>
    <input id="budgets" value="5, 10, 15" spellcheck="false">
  </div>

  <div class="row">
    <div class="field">
      <label for="resolution">Resolution</label>
      <input id="resolution" type="number" min="4" max="80" step="1">
    </div>
    <div class="field">
      <label for="alpha">Concavity (alpha)</label>
      <input id="alpha" type="number" min="0.5" max="8" step="0.1" value="2">
    </div>
  </div>

  <button id="run">Compute isochrone</button>
  <div id="status">Click the map to move the origin.</div>
  <div id="legend"></div>

  <div class="row">
    <button class="secondary" id="copy">Copy GeoJSON</button>
    <button class="secondary" id="download">Download</button>
  </div>

  <footer>
    Built by <a href="https://www.geospatialrouting.com" rel="noopener">geospatialrouting.com</a>
  </footer>
</div>

<div id="map">
  <div id="tiles"></div>
  <svg id="overlay" xmlns="http://www.w3.org/2000/svg"></svg>
  <div id="marker-layer"><div id="marker" hidden></div></div>
  <div class="map-btns">
    <button id="zoom-in" title="Zoom in">+</button>
    <button id="zoom-out" title="Zoom out">&minus;</button>
  </div>
  <div id="attr"></div>
</div>

<script>
(function () {
  "use strict";
  var CONFIG = __CONFIG__;
  var TILE = 256;
  var PALETTE = ["#1f6feb", "#2da44e", "#bf8700", "#cf222e", "#8250df", "#0f7c8a", "#a5493c", "#57606a"];

  var $ = function (id) { return document.getElementById(id); };
  var map = $("map"), tiles = $("tiles"), overlay = $("overlay"), marker = $("marker");
  var state = { lon: 4.8952, lat: 52.3702, zoom: 12, geojson: null };
  var tileCache = new Map();

  /* ---- Web Mercator: lon/lat <-> world pixels at the current zoom ---- */
  function worldSize(z) { return TILE * Math.pow(2, z); }
  function lonToX(lon, z) { return (lon + 180) / 360 * worldSize(z); }
  function latToY(lat, z) {
    var s = Math.sin(Math.max(-85.05112878, Math.min(85.05112878, lat)) * Math.PI / 180);
    return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * worldSize(z);
  }
  function xToLon(x, z) { return x / worldSize(z) * 360 - 180; }
  function yToLat(y, z) {
    var n = Math.PI - 2 * Math.PI * y / worldSize(z);
    return 180 / Math.PI * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  }
  function viewOrigin() {
    return {
      x: lonToX(state.lon, state.zoom) - map.clientWidth / 2,
      y: latToY(state.lat, state.zoom) - map.clientHeight / 2
    };
  }
  function project(lon, lat) {
    var o = viewOrigin();
    return [lonToX(lon, state.zoom) - o.x, latToY(lat, state.zoom) - o.y];
  }
  function unproject(px, py) {
    var o = viewOrigin();
    return [xToLon(px + o.x, state.zoom), yToLat(py + o.y, state.zoom)];
  }

  /* ---- Tile layer: reuse <img> nodes across renders, drop off-screen ones ---- */
  function drawTiles() {
    var o = viewOrigin(), z = state.zoom, n = Math.pow(2, z);
    var x0 = Math.floor(o.x / TILE), x1 = Math.floor((o.x + map.clientWidth) / TILE);
    var y0 = Math.floor(o.y / TILE), y1 = Math.floor((o.y + map.clientHeight) / TILE);
    var live = new Set();
    for (var x = x0; x <= x1; x++) {
      for (var y = y0; y <= y1; y++) {
        if (y < 0 || y >= n) continue;
        var tx = ((x % n) + n) % n, key = z + "/" + tx + "/" + y;
        live.add(key);
        var img = tileCache.get(key);
        if (!img) {
          img = new Image();
          img.alt = "";
          img.loading = "lazy";
          img.src = CONFIG.tileUrl.replace("{z}", z).replace("{x}", tx).replace("{y}", y);
          tileCache.set(key, img);
          tiles.appendChild(img);
        }
        img.style.left = (x * TILE - o.x) + "px";
        img.style.top = (y * TILE - o.y) + "px";
      }
    }
    tileCache.forEach(function (img, key) {
      if (!live.has(key)) { img.remove(); tileCache.delete(key); }
    });
  }

  /* ---- Isochrone overlay: one <path> per feature, even-odd fill for holes ---- */
  function ringToPath(ring) {
    var d = "";
    for (var i = 0; i < ring.length; i++) {
      var p = project(ring[i][0], ring[i][1]);
      d += (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1);
    }
    return d + "Z";
  }
  function geometryToPath(geometry) {
    if (!geometry) return "";
    var polys = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
    return polys.map(function (rings) { return rings.map(ringToPath).join(""); }).join("");
  }
  function drawOverlay() {
    overlay.setAttribute("width", map.clientWidth);
    overlay.setAttribute("height", map.clientHeight);
    while (overlay.firstChild) overlay.removeChild(overlay.firstChild);
    if (!state.geojson) return;
    state.geojson.features.forEach(function (feature, i) {
      var d = geometryToPath(feature.geometry);
      if (!d) return;
      var path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", d);
      path.setAttribute("fill", PALETTE[i % PALETTE.length]);
      path.setAttribute("fill-opacity", "0.28");
      path.setAttribute("fill-rule", "evenodd");
      path.setAttribute("stroke", PALETTE[i % PALETTE.length]);
      path.setAttribute("stroke-width", "1.5");
      overlay.appendChild(path);
    });
  }
  function drawMarker() {
    var p = project(state.lon, state.lat);
    marker.hidden = false;
    marker.style.left = p[0] + "px";
    marker.style.top = p[1] + "px";
  }
  function render() { drawTiles(); drawOverlay(); drawMarker(); }

  /* ---- Interaction ---- */
  var drag = null;
  map.addEventListener("pointerdown", function (e) {
    if (e.target.closest(".map-btns")) return;
    drag = { x: e.clientX, y: e.clientY, moved: 0 };
    map.classList.add("dragging");
    map.setPointerCapture(e.pointerId);
  });
  map.addEventListener("pointermove", function (e) {
    if (!drag) return;
    var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    drag.moved += Math.abs(dx) + Math.abs(dy);
    drag.x = e.clientX; drag.y = e.clientY;
    var o = viewOrigin();
    state.lon = xToLon(o.x - dx + map.clientWidth / 2, state.zoom);
    state.lat = yToLat(o.y - dy + map.clientHeight / 2, state.zoom);
    render();
  });
  map.addEventListener("pointerup", function (e) {
    map.classList.remove("dragging");
    var wasClick = drag && drag.moved < 5;
    drag = null;
    if (!wasClick) return;
    var rect = map.getBoundingClientRect();
    var ll = unproject(e.clientX - rect.left, e.clientY - rect.top);
    setOrigin(ll[1], ll[0]);
    compute();
  });
  map.addEventListener("wheel", function (e) {
    e.preventDefault();
    zoomBy(e.deltaY < 0 ? 1 : -1, e.clientX, e.clientY);
  }, { passive: false });
  $("zoom-in").addEventListener("click", function () { zoomBy(1); });
  $("zoom-out").addEventListener("click", function () { zoomBy(-1); });

  function zoomBy(delta, clientX, clientY) {
    var next = Math.max(2, Math.min(18, state.zoom + delta));
    if (next === state.zoom) return;
    var rect = map.getBoundingClientRect();
    var anchor = clientX === undefined
      ? [state.lon, state.lat]
      : unproject(clientX - rect.left, clientY - rect.top);
    var offX = clientX === undefined ? 0 : (clientX - rect.left) - map.clientWidth / 2;
    var offY = clientY === undefined ? 0 : (clientY - rect.top) - map.clientHeight / 2;
    state.zoom = next;
    state.lon = xToLon(lonToX(anchor[0], next) - offX, next);
    state.lat = yToLat(latToY(anchor[1], next) - offY, next);
    render();
  }

  function setOrigin(lat, lon) {
    state.lat = lat; state.lon = lon;
    $("origin").value = lat.toFixed(5) + ", " + lon.toFixed(5);
    render();
  }

  /* ---- API ---- */
  function parseOrigin() {
    var parts = $("origin").value.split(",").map(function (s) { return parseFloat(s.trim()); });
    if (parts.length !== 2 || !isFinite(parts[0]) || !isFinite(parts[1])) return null;
    if (Math.abs(parts[0]) > 90 || Math.abs(parts[1]) > 180) return null;
    return { lat: parts[0], lon: parts[1] };
  }
  function parseBudgets() {
    return $("budgets").value.split(",")
      .map(function (s) { return Math.round(parseFloat(s.trim()) * 60); })
      .filter(function (v) { return isFinite(v) && v > 0; });
  }
  function status(text, isError) {
    var el = $("status");
    el.textContent = text;
    el.className = isError ? "error" : "";
  }

  function compute() {
    var origin = parseOrigin();
    if (!origin) { status("Origin must be 'lat, lon' within valid ranges.", true); return; }
    var budgets = parseBudgets();
    if (!budgets.length) { status("Enter at least one positive time budget.", true); return; }
    if (budgets.length > CONFIG.maxBudgets) {
      status("At most " + CONFIG.maxBudgets + " budgets are allowed.", true); return;
    }
    setOrigin(origin.lat, origin.lon);
    var body = {
      lon: origin.lon, lat: origin.lat, budgets: budgets,
      mode: $("mode").value, output: $("output").value,
      resolution: parseInt($("resolution").value, 10),
      alpha_factor: parseFloat($("alpha").value)
    };
    $("run").disabled = true;
    status("Computing…");
    fetch("isochrone", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) throw new Error(detailOf(data) || ("HTTP " + response.status));
        return data;
      });
    }).then(function (data) {
      state.geojson = data;
      render();
      renderLegend(data);
      var meta = data.metadata || {};
      status(meta.samples_routed + "/" + meta.samples_requested + " samples routed in "
        + Math.round(meta.elapsed_ms) + " ms");
    }).catch(function (err) {
      status(err.message, true);
    }).then(function () {
      $("run").disabled = false;
    });
  }

  function detailOf(data) {
    if (!data || !data.detail) return "";
    if (typeof data.detail === "string") return data.detail;
    return data.detail.map(function (d) { return d.msg || JSON.stringify(d); }).join("; ");
  }

  function renderLegend(data) {
    var legend = $("legend");
    legend.innerHTML = "";
    data.features.forEach(function (feature, i) {
      var p = feature.properties;
      var row = document.createElement("div");
      row.className = "legend-item";
      var swatch = document.createElement("span");
      swatch.className = "swatch";
      swatch.style.background = PALETTE[i % PALETTE.length];
      var label = document.createElement("span");
      label.textContent = p.budget_minutes + " min";
      var area = document.createElement("small");
      area.textContent = p.area_km2.toFixed(2) + " km²"
        + (p.holes ? " · " + p.holes + " hole" + (p.holes > 1 ? "s" : "") : "");
      row.appendChild(swatch); row.appendChild(label); row.appendChild(area);
      legend.appendChild(row);
    });
  }

  $("run").addEventListener("click", compute);
  $("origin").addEventListener("change", function () {
    var o = parseOrigin();
    if (o) setOrigin(o.lat, o.lon);
  });
  $("copy").addEventListener("click", function () {
    if (!state.geojson) { status("Nothing to copy yet.", true); return; }
    var text = JSON.stringify(state.geojson, null, 2);
    var done = function () { status("GeoJSON copied to the clipboard."); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { status("Clipboard blocked.", true); });
    } else {
      var ta = document.createElement("textarea");
      ta.value = text; document.body.appendChild(ta); ta.select();
      document.execCommand("copy"); ta.remove(); done();
    }
  });
  $("download").addEventListener("click", function () {
    if (!state.geojson) { status("Nothing to download yet.", true); return; }
    var blob = new Blob([JSON.stringify(state.geojson, null, 2)], { type: "application/geo+json" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "isochrone.geojson";
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
    status("Downloaded isochrone.geojson");
  });

  window.addEventListener("resize", render);

  $("engine").textContent = "· " + CONFIG.engine;
  $("resolution").value = CONFIG.resolution;
  var attr = $("attr");
  attr.textContent = CONFIG.attribution;
  render();
  compute();
})();
</script>
</body>
</html>
"""
