import { describe, expect, it } from "vitest";
import { chatThemeStyle } from "./chatTheme";

function luminance(hex) {
  const [red, green, blue] = hex
    .slice(1)
    .match(/../g)
    .map((channel) => parseInt(channel, 16) / 255)
    .map((channel) => (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4));
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrast(first, second) {
  const [darker, lighter] = [luminance(first), luminance(second)].sort((a, b) => a - b);
  return (lighter + 0.05) / (darker + 0.05);
}

describe("chat theme", () => {
  it.each([null, undefined, "", "#123456\n", "#abcdef; color:red", "rebeccapurple"])(
    "uses the existing palette for %s",
    (value) => expect(chatThemeStyle(value)).toBeUndefined(),
  );

  it.each(["#ffffff", "#fff3aa", "#000000", "#15112e", "#757575", "#777777", "#7C3AED"])(
    "uses readable colors for %s",
    (color) => {
      const theme = chatThemeStyle(color);
      expect(theme["--primary"]).toBe(color.toLowerCase());
      expect(theme["--primary-hover"]).not.toBe(theme["--primary"]);
      expect(contrast(theme["--primary-foreground"], theme["--primary"])).toBeGreaterThanOrEqual(
        4.5,
      );
      expect(
        contrast(theme["--primary-foreground"], theme["--primary-hover"]),
      ).toBeGreaterThanOrEqual(4.5);
      expect(contrast(theme["--ring"], "#faf7f2")).toBeGreaterThanOrEqual(3);
      expect(contrast(theme["--ring"], "#ffffff")).toBeGreaterThanOrEqual(3);
      expect(contrast(theme["--chat-visitor-background"], "#1f1b16")).toBeGreaterThanOrEqual(4.5);
    },
  );
});
