export const DEFAULT_PRIMARY_COLOR = "#c2410c";

export function normalizePrimaryColor(value) {
  return typeof value === "string" && value.length === 7 && /^#[0-9a-f]{6}$/i.test(value)
    ? value.toLowerCase()
    : null;
}

function mixWith(channels, target, amount) {
  return channels.map((channel) => Math.round(channel + (target - channel) * amount));
}

function toHex(channels) {
  return "#" + channels.map((channel) => channel.toString(16).padStart(2, "0")).join("");
}

function luminance(channels) {
  const [red, green, blue] = channels.map((channel) => {
    const value = channel / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

export function chatThemeStyle(value) {
  const primary = normalizePrimaryColor(value);
  if (!primary) return undefined;

  const colors = [1, 3, 5].map((offset) => parseInt(primary.slice(offset, offset + 2), 16));
  const light = luminance(colors) >= 0.179;
  const hover = mixWith(colors, light ? 0 : 255, 0.18);
  const hoverKeepsContrast = luminance(hover) >= 0.179 === light;
  // Darken the focus ring until it stands out against both chat surfaces.
  let ring = colors;
  while (luminance(ring) > 0.25) ring = mixWith(ring, 0, 0.25);

  return {
    "--primary": primary,
    "--primary-foreground": light ? "#000000" : "#ffffff",
    "--primary-hover": toHex(hoverKeepsContrast ? hover : mixWith(colors, light ? 255 : 0, 0.18)),
    "--ring": toHex(ring),
    "--chat-visitor-background": toHex(mixWith(colors, 255, 0.82)),
    "--chat-send-border": toHex(ring),
  };
}
