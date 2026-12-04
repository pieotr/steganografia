'use strict';

// Presentation and transport only. All estimates come from the shared Python model.
const StegoProbability = (() => {
  const endpoint = '/api/v1/steganalysis/probability';
  const ownObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
  function discover(document) {
    const item = document?.paths?.['/steganalysis/probability'];
    const post = item?.post;
    if (!post) return null;
    const servers = post.servers || item.servers || document.servers;
    if (servers && (!Array.isArray(servers) || !servers.length || servers.some((server) => !['/api/v1', '/api/v1/'].includes(server?.url)))) return null;
    const schema = post.requestBody?.content?.['multipart/form-data']?.schema;
    if (schema?.type !== 'object' || !Array.isArray(schema.required) || !schema.required.includes('file') || schema.required.some((name) => name !== 'file') ||
        schema.properties?.file?.type !== 'string' || schema.properties.file.format !== 'binary' || schema.properties?.prior_stego?.type !== 'number' ||
        !post.responses?.['200']?.content?.['application/json']) return null;
    return { endpoint };
  }
  function parsePrior(value) {
    if ((typeof value !== 'string' && typeof value !== 'number') || String(value).trim() === '') throw new Error('Enter an assumed prior strictly between 0 and 100%.');
    const prior = Number(value) / 100;
    if (!Number.isFinite(prior) || prior <= 0 || prior >= 1) throw new Error('Enter an assumed prior strictly between 0 and 100%.');
    return prior;
  }
  function presentation(data) {
    if (!ownObject(data) || typeof data.probability_percent !== 'number' || !Number.isFinite(data.probability_percent) || data.probability_percent <= 0 || data.probability_percent >= 100 ||
        !['PNG', 'JPEG'].includes(data.format) || typeof data.model_version !== 'string' || !data.model_version ||
        typeof data.assumed_prior !== 'number' || !Number.isFinite(data.assumed_prior) || data.assumed_prior <= 0 || data.assumed_prior >= 1 ||
        !ownObject(data.scope) || !Array.isArray(data.scope.methods) || !data.scope.methods.length || data.scope.methods.some((method) => typeof method !== 'string') ||
        typeof data.scope.dataset !== 'string' || !data.scope.dataset || !Array.isArray(data.domain_notes) || data.domain_notes.some((note) => typeof note !== 'string')) {
      throw new Error('The analysis API returned an invalid result.');
    }
    const notes = {
      image_size_outside_measured_range: 'This image size is outside the measured training range.',
      png_mode_outside_training_domain: 'The PNG color mode or bit depth differs from the RGB 8-bit training data.',
      jpeg_quantization_outside_training_domain: 'JPEG quantization differs from the training data.',
    };
    const p = data.probability_percent;
    return {
      percent: p < .01 ? '<0.01%' : p > 99.99 ? '>99.99%' : `${p.toFixed(2)}%`,
      meta: `${data.format} · ${data.model_version} · assumed prior ${Number((data.assumed_prior * 100).toPrecision(8))}%`,
      notes: data.domain_notes.map((note) => notes[note] || 'Additional conditions fall outside the model’s measured domain.'),
      scope: `Calibrated on ${data.scope.dataset}, full-capacity ${data.scope.methods.join(' / ')}. This conditional estimate is not proof of hidden content; a low value does not prove its absence.`,
    };
  }
  function errorMessage(data, status) {
    if (status === 404 || status === 405) return 'Image analysis is unavailable on this API. Reload after the backend has been updated.';
    if (status === 413) return 'The upload is too large. Choose a smaller image and try again.';
    if (status === 429) return 'The server is busy. Wait a moment and try again.';
    if (status >= 500) return 'A server error prevented image analysis. Please try again later.';
    const error = typeof data?.error === 'string' ? data.error : '';
    if (/prior_stego/.test(error)) return 'Enter an assumed prior strictly between 0 and 100%.';
    if (/Za mało/.test(error)) return 'There are not enough usable samples to estimate a probability. Choose a larger or more detailed image.';
    if (/baseline|4:2:0|restart|skan JPEG/.test(error)) return 'This model requires baseline 8-bit JPEG with YCbCr 4:2:0. Progressive, grayscale and other JPEG encodings are unsupported; no estimate was produced.';
    if (/głębi|tryb PNG|APNG/.test(error)) return 'Use a static PNG with up to 8-bit channels; animated and 16-bit PNG are unsupported.';
    if (/limit|przekracz|Wymiary|rozmiaru/.test(error)) return 'The image exceeds the analysis limits. Use an image up to 16 million pixels and 16384 pixels per side.';
    return 'Could not analyze this image. Choose a valid static PNG or baseline JPEG; no estimate was produced.';
  }
  async function analyze(file, priorValue, operation, fetcher = fetch) {
    if (operation?.endpoint !== endpoint) throw new Error('Image analysis is unavailable on this API.');
    const prior = parsePrior(priorValue);
    const body = new FormData();
    body.append('file', file);
    body.append('prior_stego', String(prior));
    const response = await fetcher(endpoint, { method: 'POST', body, signal: AbortSignal.timeout(120000), redirect: 'error' });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(errorMessage(data, response.status));
    presentation(data);
    if (data.assumed_prior !== prior) throw new Error('The analysis API returned an invalid assumed prior.');
    return data;
  }
  return { discover, parsePrior, presentation, errorMessage, analyze };
})();
if (typeof module !== 'undefined') module.exports = StegoProbability;
