/** Independent polling slots: slow/failing auxiliary requests never block the player. */
export class Polling {
  private slots = new Map<
    string,
    { epoch: number; started: number; active: boolean }
  >();
  private now: () => number;
  constructor(now = () => performance.now()) {
    this.now = now;
  }

  async run(
    key: string,
    interval: number,
    epoch: number,
    task: () => Promise<void>,
    force = false,
  ) {
    const old = this.slots.get(key);
    if (
      old?.epoch === epoch &&
      (old.active || (!force && old.started + interval > this.now()))
    )
      return;
    const slot = { epoch, started: this.now(), active: true };
    this.slots.set(key, slot);
    try {
      await task();
    } finally {
      slot.active = false;
    }
  }
}
