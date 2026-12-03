export type MovementDirection = "up" | "down" | "flat";

export interface MovementInput {
  code: string;
  price: number;
  marketValue: number;
}

export interface MovementSnapshot {
  price: number;
  marketValue: number;
  direction: MovementDirection;
  streak: number;
}

export interface MovementState extends MovementSnapshot {
  hasPrevious: boolean;
  priceDelta: number;
  marketValueDelta: number;
}

export function derivePortfolioMovement(
  rows: MovementInput[],
  previous: Map<string, MovementSnapshot>
): {
  movements: Map<string, MovementState>;
  nextSnapshot: Map<string, MovementSnapshot>;
} {
  const movements = new Map<string, MovementState>();
  const nextSnapshot = new Map<string, MovementSnapshot>();

  for (const row of rows) {
    const prev = previous.get(row.code);
    const marketValueDelta = prev ? roundDelta(row.marketValue - prev.marketValue) : 0;
    const priceDelta = prev ? roundDelta(row.price - prev.price) : 0;
    const direction = prev ? movementDirection(marketValueDelta || priceDelta) : "flat";
    const streak =
      prev && direction !== "flat" && direction === prev.direction ? prev.streak + 1 : direction === "flat" ? 0 : 1;

    const movement: MovementState = {
      price: row.price,
      marketValue: row.marketValue,
      hasPrevious: !!prev,
      priceDelta,
      marketValueDelta,
      direction,
      streak,
    };

    movements.set(row.code, movement);
    nextSnapshot.set(row.code, {
      price: row.price,
      marketValue: row.marketValue,
      direction,
      streak,
    });
  }

  return { movements, nextSnapshot };
}

function movementDirection(delta: number): MovementDirection {
  if (delta > 0) return "up";
  if (delta < 0) return "down";
  return "flat";
}

function roundDelta(value: number): number {
  return Math.round(value * 100) / 100;
}
