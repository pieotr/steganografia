'use strict';

// Window scan for sequential LSB/JSteg. Transport, validation and drawing only;
// all scores come from the shared Python model (/api/v1/steganalysis/windows).
const StegoWindows = (() => {
  const endpoint = '/api/v1/steganalysis/windows';
  const ALARM = [239, 68, 68];
  const ownObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
  const count = (value) => Number.isInteger(value) && value >= 0;

  function discover(document) {
    const item = document?.paths?.['/steganalysis/windows'];
    const post = item?.post;
    if (!post) return null;
    const schema = post.requestBody?.content?.['multipart/form-data']?.schema;
    if (schema?.type !== 'object' || schema.properties?.file?.format !== 'binary' || !post.responses?.['200']?.content?.['application/json']) return null;
    return { endpoint };
  }

  function validate(data) {
    const ok = ownObject(data) && ['PNG', 'JPEG'].includes(data.format) && ['pixel', 'block'].includes(data.unit) &&
      count(data.window) && data.window > 0 && count(data.total_units) && data.total_units > 0 &&
      typeof data.detected === 'boolean' && count(data.estimated_payload_end) && data.estimated_payload_end <= data.total_units &&
      typeof data.score === 'number' && Number.isFinite(data.score) && typeof data.model_version === 'string' &&
      ownObject(data.image) && count(data.image.width) && count(data.image.height) &&
      Array.isArray(data.windows) && data.windows.every((w) => ownObject(w) && count(w.start) && count(w.end) && w.end > w.start &&
        w.end <= data.total_units && typeof w.valid === 'boolean' && typeof w.log_ratio === 'number' && Number.isFinite(w.log_ratio));
    if (!ok) throw new Error('The window analysis API returned an invalid result.');
    if (data.unit === 'block' && !(ownObject(data.component_ranges) && Array.isArray(data.component_ranges.Y))) {
      throw new Error('The window analysis API returned an invalid result.');
    }
    return data;
  }

  const percent = (value) => `${(value * 100).toFixed(value < .1 ? 1 : 0)}%`;

  function presentation(data) {
    validate(data);
    const unit = data.unit === 'pixel' ? 'pixels' : '8×8 blocks';
    const alarms = data.windows.filter((w) => w.log_ratio > 0).length;
    const summary = data.detected
      ? `Sequential payload likely in the first ${percent(data.estimated_payload_end / data.total_units)} of the embedding stream (≈ ${data.estimated_payload_end.toLocaleString('en-US')} of ${data.total_units.toLocaleString('en-US')} ${unit}).`
      : 'No sequential LSB/JSteg payload prefix detected.';
    const order = data.unit === 'pixel' ? 'RGB samples, row by row' : 'Y blocks, then Cb, then Cr';
    return {
      summary,
      meta: `${data.format} · ${data.model_version} · window ${data.window.toLocaleString('en-US')} ${unit} · ${data.windows.length} windows, ${alarms} above zero · score ${data.score.toFixed(2)} (threshold ${Number(data.image_threshold).toFixed(2)})`,
      legend: `Red = window looks like embedded data (calibrated log-ratio > 0); grey = too few samples. Stream order: ${order}. The white marker shows the estimated payload end; it is usually within one or two windows and tends to be early. Isolated red windows outside the marked prefix also occur in clean images and do not affect the decision.`,
      scope: 'Only for methods that write from the start of the image (this project’s LSB and JSteg). F5, nsF5 and OutGuess scatter changes and are not localized. The score is not a probability; a clear result does not prove absence.',
    };
  }

  function errorMessage(data, status) {
    if (status === 404 || status === 405) return 'Window analysis is unavailable on this API.';
    if (status === 413) return 'The upload is too large for window analysis.';
    if (status >= 500) return 'A server error prevented window analysis.';
    const error = typeof data?.error === 'string' ? data.error : '';
    if (/baseline|4:2:0|restart|skan JPEG/.test(error)) return 'Window analysis requires baseline 8-bit JPEG with YCbCr 4:2:0.';
    if (/głębi|tryb PNG|APNG/.test(error)) return 'Use a static PNG with up to 8-bit channels for window analysis.';
    return 'Could not run window analysis on this image.';
  }

  async function analyze(file, operation, fetcher = fetch) {
    if (operation?.endpoint !== endpoint) throw new Error('Window analysis is unavailable on this API.');
    const body = new FormData();
    body.append('file', file);
    const response = await fetcher(endpoint, { method: 'POST', body, signal: AbortSignal.timeout(120000), redirect: 'error' });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(errorMessage(data, response.status));
    return validate(data);
  }

  // Window → image rectangles in source pixels. PNG windows are row-major pixel
  // ranges; JPEG windows are drawn for Y blocks only (chroma appears in the strip).
  function rectangles(data, windowEntry) {
    const width = data.image.width;
    const height = data.image.height;
    const rects = [];
    if (data.unit === 'pixel') {
      const first = windowEntry.start;
      const last = windowEntry.end - 1;
      const r0 = Math.floor(first / width); const c0 = first % width;
      const r1 = Math.floor(last / width); const c1 = last % width;
      if (r0 === r1) rects.push([c0, r0, c1 - c0 + 1, 1]);
      else {
        rects.push([c0, r0, width - c0, 1]);
        if (r1 - r0 > 1) rects.push([0, r0 + 1, width, r1 - r0 - 1]);
        rects.push([0, r1, c1 + 1, 1]);
      }
      return rects;
    }
    const [yStart, yEnd] = data.component_ranges.Y;
    const blocksX = Math.ceil(width / 8);
    const from = Math.max(windowEntry.start, yStart);
    const to = Math.min(windowEntry.end, yEnd);
    // Merge each run of blocks on one block row into one rectangle.
    let index = from;
    while (index < to) {
      const row = Math.floor((index - yStart) / blocksX);
      const rowEnd = Math.min(to, yStart + (row + 1) * blocksX);
      const column = (index - yStart) % blocksX;
      const x = column * 8;
      const y = row * 8;
      rects.push([x, y, Math.min((rowEnd - index) * 8, width - x), Math.min(8, height - y)]);
      index = rowEnd;
    }
    return rects;
  }

  function fill(windowEntry, peak) {
    if (!windowEntry.valid) return 'rgba(150, 150, 150, 0.35)';
    if (windowEntry.log_ratio <= 0) return null;
    const alpha = 0.2 + 0.5 * Math.min(1, windowEntry.log_ratio / peak);
    return `rgba(${ALARM.join(', ')}, ${alpha.toFixed(3)})`;
  }

  function peakOf(data) {
    return Math.max(1e-9, ...data.windows.map((w) => w.log_ratio));
  }

  function fitCanvas(canvas, cssWidth, cssHeight) {
    const ratio = (typeof window !== 'undefined' && window.devicePixelRatio) || 1;
    canvas.style.width = `${cssWidth}px`;
    canvas.style.height = `${cssHeight}px`;
    canvas.width = Math.max(1, Math.round(cssWidth * ratio));
    canvas.height = Math.max(1, Math.round(cssHeight * ratio));
    const context = canvas.getContext('2d');
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    return context;
  }

  function drawOverlay(canvas, bitmap, data, maxWidth) {
    const scale = Math.min(1, maxWidth / data.image.width);
    const cssWidth = Math.max(1, Math.round(data.image.width * scale));
    const cssHeight = Math.max(1, Math.round(data.image.height * scale));
    const context = fitCanvas(canvas, cssWidth, cssHeight);
    if (bitmap) context.drawImage(bitmap, 0, 0, cssWidth, cssHeight);
    else { context.fillStyle = '#171717'; context.fillRect(0, 0, cssWidth, cssHeight); }
    const peak = peakOf(data);
    for (const entry of data.windows) {
      const color = fill(entry, peak);
      if (!color) continue;
      context.fillStyle = color;
      for (const [x, y, w, h] of rectangles(data, entry)) {
        // Keep 1-pixel source rows visible after downscaling.
        context.fillRect(x * scale, y * scale, w * scale, Math.max(h * scale, 1));
      }
    }
    canvas.setAttribute('aria-label', presentation(data).summary);
  }

  function drawStrip(canvas, data, cssWidth) {
    const cssHeight = 28;
    const context = fitCanvas(canvas, cssWidth, cssHeight);
    const total = data.total_units;
    const x = (unit) => (unit / total) * cssWidth;
    context.fillStyle = '#171717';
    context.fillRect(0, 0, cssWidth, cssHeight);
    const peak = peakOf(data);
    for (const entry of data.windows) {
      const color = fill(entry, peak);
      if (!color) continue;
      context.fillStyle = color;
      context.fillRect(x(entry.start), 6, Math.max(1, x(entry.end) - x(entry.start)), cssHeight - 12);
    }
    context.fillStyle = '#a3a3a3';
    context.font = '10px system-ui, sans-serif';
    if (data.unit === 'block') {
      for (const [name, range] of Object.entries(data.component_ranges)) {
        context.fillRect(x(range[0]), 0, 1, cssHeight);
        context.fillText(name, x(range[0]) + 3, 10);
      }
    }
    if (data.detected) {
      context.fillStyle = '#f7f7f7';
      context.fillRect(Math.min(cssWidth - 2, x(data.estimated_payload_end)), 0, 2, cssHeight);
    }
    canvas.setAttribute('aria-label', `Embedding stream with ${data.windows.length} windows. ${presentation(data).summary}`);
  }

  return { discover, validate, presentation, errorMessage, analyze, rectangles, drawOverlay, drawStrip };
})();
if (typeof module !== 'undefined') module.exports = StegoWindows;
