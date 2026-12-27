type Point = { x: number; y: number };

// Raw camera coordinates are unmirrored. Use the player's side in the preview.
export function splitPalms(hands: Point[][]) {
  const palms: { left?: Point; right?: Point } = {};
  for (const hand of hands) {
    if (hand.length < 21) continue;
    const base = [hand[0], hand[5], hand[9], hand[13], hand[17]];
    const x = 1 - base.reduce((s, p) => s + p.x, 0) / 5;
    const y = base.reduce((s, p) => s + p.y, 0) / 5;
    if (Math.abs(x - 0.5) < 0.045) continue;
    const side = x < 0.5 ? "left" : "right";
    const prior = palms[side];
    if (!prior || Math.abs(x - 0.5) > Math.abs(prior.x - 0.5))
      palms[side] = { x, y };
  }
  return palms;
}

export function heightFraction(y: number, span: number) {
  return Math.max(0, Math.min(1, 0.5 + (0.5 - y) / span));
}
