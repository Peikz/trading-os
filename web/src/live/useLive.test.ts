import { repeat } from "./useLive";

const hide = (hidden: boolean) => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  document.dispatchEvent(new Event("visibilitychange"));
};

describe("repeat", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => {
    hide(false);
    vi.useRealTimers();
  });

  it("asks as often as each answer says, and ends at null", async () => {
    const answers: (number | null)[] = [5, null];
    const ask = vi.fn(async () => answers.shift() ?? null);
    repeat(10, ask);
    await vi.advanceTimersByTimeAsync(9_900);
    expect(ask).toHaveBeenCalledTimes(0);
    await vi.advanceTimersByTimeAsync(200);
    expect(ask).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(ask).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(ask).toHaveBeenCalledTimes(2);
  });

  it("waits while the page is out of sight, asks at once when it is back, and stops", async () => {
    const ask = vi.fn(async () => 10);
    const stop = repeat(10, ask);
    hide(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(ask).toHaveBeenCalledTimes(0);
    hide(false);
    expect(ask).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(ask).toHaveBeenCalledTimes(2);
    stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(ask).toHaveBeenCalledTimes(2);
  });
});
