// "1 session", "2 sessions": a count with its noun in the right number.
export const plural = (n: number, noun: string, many = `${noun}s`) =>
  `${n.toLocaleString()} ${n === 1 ? noun : many}`;
