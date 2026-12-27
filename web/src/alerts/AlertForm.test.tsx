// The alert form: conditions added, changed and taken away, what is sent, a refusal that keeps
// what was typed, and a dashboard whose program is from before the conditions.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { Alerts } from "../api";
import { AlertForm, bodyOf, EMPTY } from "./AlertForm";
import { sideFor } from "./useAlerts";

const T = "WZQW";
const menu: Alerts = {
  directions: ["above", "below"], alerts: [], fired: [], max_conditions: 2,
  conditions: [
    { kind: "rvol", name: "RVOL", sides: [{ side: "above", text: "at least" }], default: 2, unit: "×", choices: null, hint: "Late." },
    { kind: "ma", name: "Moving average", sides: [{ side: "above", text: "above" }, { side: "below", text: "below" }], default: 20, unit: "day MA", choices: [10, 20, 50], hint: "" },
    { kind: "vwap", name: "VWAP", sides: [{ side: "above", text: "above" }, { side: "below", text: "below" }], default: null, unit: "", choices: null, hint: "" },
    { kind: "time", name: "Time", sides: [{ side: "above", text: "from" }], default: "10:30", unit: "", choices: null, hint: "" },
  ],
};
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("AlertForm", () => {
  it("sends the price with every condition, how often and the last day", async () => {
    const sent = vi.fn().mockResolvedValue(null);
    render(<AlertForm menu={menu} submit="Add alert" onSubmit={sent} />);
    type("Ticker", T);
    type("Price", "12.5");
    type("Add a condition", "rvol");
    type("RVOL: value", "2.5");
    type("Add a condition", "ma");
    type("Moving average: side", "below");
    type("Moving average: value", "50");
    expect(screen.queryByLabelText("Add a condition")).toBeNull(); // two is the most here
    type("How often", "daily");
    type("Last day", "2026-12-31");
    fireEvent.click(screen.getByRole("button", { name: "Add alert" }));
    await waitFor(() =>
      expect(sent).toHaveBeenCalledWith({
        ticker: T, level: 12.5, direction: "above", note: "", repeat: "daily", until: "2026-12-31", line: null,
        conditions: [{ kind: "rvol", side: "above", value: 2.5 }, { kind: "ma", side: "below", value: 50 }],
      }),
    );
  });

  it("sends no price when it is empty, a time as typed, and keeps the form when it is refused", async () => {
    const sent = vi.fn().mockRejectedValue(new Error("give a price or a condition"));
    render(<AlertForm menu={menu} initial={{ ...EMPTY, ticker: T }} submit="Add alert" onSubmit={sent} />);
    type("Add a condition", "vwap");
    expect(screen.queryByLabelText("VWAP: value")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Remove the condition VWAP" }));
    type("Add a condition", "time");
    fireEvent.click(screen.getByRole("button", { name: "Add alert" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("give a price or a condition");
    expect(sent.mock.calls[0][0]).toMatchObject({ level: null, conditions: [{ kind: "time", side: "above", value: "10:30" }] });
    expect(screen.getByLabelText("Time: value")).toHaveValue("10:30");
  });

  it("shows a stored alert's conditions, and none to an older program", () => {
    const stored = { alert_id: "a", ticker: T, level: null, direction: "above", note: "", conditions: [{ kind: "ma", side: "below", value: 50 }], repeat: "daily", until: "" };
    const { unmount } = render(<AlertForm menu={menu} initial={bodyOf(stored)} submit="Save alert" onSubmit={vi.fn()} />);
    const [row] = within(screen.getByRole("list", { name: "Conditions" })).getAllByRole("listitem");
    expect(within(row).getByLabelText("Moving average: value")).toHaveValue("50");
    expect(screen.getByLabelText("How often")).toHaveValue("daily");
    unmount();
    render(<AlertForm menu={{ ...menu, conditions: undefined }} submit="Add alert" onSubmit={vi.fn()} />);
    expect(screen.queryByLabelText("Add a condition")).toBeNull();
    expect(screen.queryByLabelText("How often")).toBeNull();
  });

  it("an alert over the last price waits for a rise, under it for a fall", () => {
    expect([sideFor(12, 10), sideFor(9, 10), sideFor(9, null), sideFor(9, null, "below")]).toEqual(["above", "below", "above", "below"]);
  });
});
