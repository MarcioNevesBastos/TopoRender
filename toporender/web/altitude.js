const ALTITUDE_PRECISION = 10_000;

export function editableAltitudeRange(range) {
  if (!Array.isArray(range) || range.length !== 2 || !range.every(Number.isFinite)) return null;
  const lower = Math.ceil(range[0] * ALTITUDE_PRECISION) / ALTITUDE_PRECISION;
  const upper = Math.floor(range[1] * ALTITUDE_PRECISION) / ALTITUDE_PRECISION;
  if (Number.isFinite(lower) && Number.isFinite(upper) && lower < upper) return [lower, upper];
  return range;
}

function formatBound(value) {
  return Number.isInteger(value) ? value.toFixed(1) : String(value);
}

export function formatAltitudeRange(range) {
  const bounds = editableAltitudeRange(range);
  return bounds ? `${formatBound(bounds[0])} a ${formatBound(bounds[1])}` : "";
}
