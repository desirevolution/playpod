import { AsyncDirective, directive } from "lit/async-directive.js";

/** Only update the specific bound time label or range property, not the app. */
class ClockDirective extends AsyncDirective {
  private read = () => "";
  private value = "";
  private timer?: ReturnType<typeof setInterval>;

  render(read: () => string) {
    this.read = read;
    this.value = read();
    if (this.isConnected && this.timer === undefined) this.start();
    return this.value;
  }
  private start() {
    this.timer = setInterval(() => {
      const value = this.read();
      if (value !== this.value) {
        this.value = value;
        this.setValue(value);
      }
    }, 200);
  }
  protected disconnected() {
    clearInterval(this.timer);
    this.timer = undefined;
  }
  protected reconnected() {
    if (this.timer === undefined) this.start();
    this.value = this.read();
    this.setValue(this.value);
  }
}
export const clock = directive(ClockDirective);
