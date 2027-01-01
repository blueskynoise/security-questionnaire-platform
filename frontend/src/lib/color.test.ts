import { describe, expect, it } from "vitest";
import { hardToSee, mainColors, parseColor, type Rgb } from "./color";

const many = (c: Rgb, n: number): Rgb[] => Array.from({ length: n }, () => c);

describe("parseColor", () => {
  it.each([
    ["#2F5BD7", "#2f5bd7"],
    ["2f5bd7", "#2f5bd7"],
    [" #abc ", "#aabbcc"],
    ["rgb(228, 87, 46)", "#e4572e"],
    ["228 87 46", "#e4572e"],
  ])("reads %s", (given, hex) => expect(parseColor(given)).toBe(hex));
  it.each(["", "red", "#12", "#12345", "rgb(300, 0, 0)", "#fff;} body{}"])("rejects %j", (given) => expect(parseColor(given)).toBeNull());
});

describe("mainColors", () => {
  it("prefers vivid colors over black text, most used first", () => {
    expect(mainColors([...many([20, 20, 20], 800), ...many([228, 87, 46], 150), ...many([243, 167, 18], 50)])).toEqual(["#e4572e", "#f3a712"]);
  });
  it("offers black for a black logo and ignores stray pixels", () => {
    expect(mainColors([...many([0, 0, 0], 999), [255, 0, 0]])).toEqual(["#000000"]);
  });
  it("merges shades of one color", () => {
    expect(mainColors([...many([228, 87, 46], 50), ...many([220, 90, 50], 40)])).toHaveLength(1);
  });
});

describe("hardToSee", () => {
  const logo = [...many([27, 27, 30], 60), ...many([228, 87, 46], 40)];
  it("notices a name that vanishes even when the symbol stays visible", () => {
    expect(hardToSee(logo, "#ffffff", false)).toBe(false);
    expect(hardToSee(logo, "#101114", false)).toBe(true);
  });
  it("accounts for recoloring", () => expect(hardToSee(logo, "#101114", true)).toBe(false));
  it("says nothing about an image it couldn't read", () => expect(hardToSee([], "#000000", false)).toBe(false));
});
