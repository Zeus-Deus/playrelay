export type Key = "up" | "down" | "left" | "right" | "interact" | "menu" | "restart";
export type Driver = "agent" | "human" | "local";
export interface Entity {
  id: string;
  in_range?: boolean;
  available?: boolean;
  blocked?: boolean;
  [field: string]: unknown;
}
export interface View {
  self: Record<string, unknown>;
  entities: readonly Entity[];
  objective: string;
  ui?: { menu?: boolean };
}
export type Outcome = { kind: string } | { error: string };
export type Action = {
  name: string;
  mechanic: string;
  version: number;
  precondition: string;
  completion?: string;
} & (
  | { target: true; run: (id: string) => Outcome }
  | { target: false; run: () => Outcome }
);
export interface Game {
  game: string;
  engine: string;
  rate: number;
  keys: readonly Key[];
  actions: readonly Action[];
  observe(): View;
  step(seconds: number, keys: readonly Key[]): void | { kind: string; target?: string };
  stop(): void;
}
export class Relay {
  constructor(game: Game);
  readonly connected: boolean;
  readonly driver: Driver;
  readonly paused: boolean;
  connect(pair: string): void;
  tick(localKeys?: readonly Key[]): void;
  local(): void;
  handback(): void;
  pause(value: boolean): void;
  disconnect(): void;
  dispose(): void;
}
