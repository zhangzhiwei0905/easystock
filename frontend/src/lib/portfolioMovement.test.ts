import assert from "node:assert/strict";
import test from "node:test";
import { derivePortfolioMovement, type MovementSnapshot } from "./portfolioMovement.ts";

const prev = (
  price: number,
  marketValue: number,
  direction: MovementSnapshot["direction"] = "flat",
  streak = 0
): MovementSnapshot => ({
  price,
  marketValue,
  direction,
  streak,
});

test("derivePortfolioMovement marks first refresh as neutral", () => {
  const result = derivePortfolioMovement([{ code: "600519", price: 100, marketValue: 1000 }], new Map());

  assert.equal(result.movements.get("600519")?.direction, "flat");
  assert.equal(result.movements.get("600519")?.streak, 0);
  assert.equal(result.movements.get("600519")?.hasPrevious, false);
  assert.equal(result.nextSnapshot.get("600519")?.price, 100);
});

test("derivePortfolioMovement increments same-direction streaks", () => {
  const previous = new Map<string, MovementSnapshot>([["600519", prev(100, 1000, "up", 1)]]);
  const result = derivePortfolioMovement([{ code: "600519", price: 102, marketValue: 1020 }], previous);

  assert.equal(result.movements.get("600519")?.direction, "up");
  assert.equal(result.movements.get("600519")?.streak, 2);
  assert.equal(result.movements.get("600519")?.hasPrevious, true);
  assert.equal(result.movements.get("600519")?.marketValueDelta, 20);
});

test("derivePortfolioMovement resets streaks when direction changes", () => {
  const previous = new Map<string, MovementSnapshot>([
    ["600519", { price: 100, marketValue: 1000, direction: "up", streak: 3 }],
  ]);
  const result = derivePortfolioMovement([{ code: "600519", price: 99, marketValue: 990 }], previous);

  assert.equal(result.movements.get("600519")?.direction, "down");
  assert.equal(result.movements.get("600519")?.streak, 1);
});
