import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { mockApi } from "../test/mockApi";
import { TickerInput } from "./stockSearch";
import { resetSymbols } from "./symbols";

const A = "WZQW";
const B = "WZQX";
let entered = 0;

function Box({ many = false, start = "" }: { many?: boolean; start?: string }) {
  const [text, setText] = useState(start);
  return <TickerInput label="Ticker" placeholder="Ticker" value={text} onChange={setText} many={many} onEnter={() => (entered += 1)} />;
}

describe("A box that takes a ticker", () => {
  beforeEach(() => {
    entered = 0;
    resetSymbols();
    mockApi({
      "GET /api/symbols": { asof: "x", symbols: [[A, "Wizard Holdings"], [B, "Wizard Works Inc."]] },
      "GET /api/chart/picks": [],
      "GET /api/chart-lists/hits": { id: "hits", label: "Today's hits", rows: [] },
      "GET /api/known/ETFZ": { ticker: "ETFZ", known: true },
      "GET /api/known/NOPEZ": { ticker: "NOPEZ", known: false },
    });
  });
  const type = (value: string) => {
    const input = screen.getByLabelText("Ticker");
    fireEvent.change(input, { target: { value } });
    return input;
  };

  it("drops down the stocks that match, and a tap writes the ticker", async () => {
    render(<Box />);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    const input = type("wizard");
    fireEvent.click(await screen.findByRole("option", { name: /WZQX/ }));
    expect(input).toHaveValue(B);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("picks with the arrows and Enter; Enter without a pick is the form's own", async () => {
    render(<Box />);
    const input = type("wz");
    await screen.findByRole("option", { name: /WZQW/ });
    fireEvent.keyDown(input, { key: "Enter" });
    expect([entered, (input as HTMLInputElement).value]).toEqual([1, "wz"]);
    type("wzq");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect([entered, (input as HTMLInputElement).value]).toEqual([1, A]);
  });

  it("fills in only the last ticker of a row of them", async () => {
    render(<Box many />);
    const input = type(`${A}, wzqx`);
    fireEvent.click(await screen.findByRole("option", { name: /WZQX/ }));
    expect(input).toHaveValue(`${A}, ${B} `);
  });

  it("finds a ticker only the daily bars have, and says when none matches", async () => {
    render(<Box />);
    type("etfz");
    expect(await screen.findByRole("option", { name: /ETFZ/ })).toHaveTextContent("In the data repo");
    type("nopez");
    expect(await screen.findByText("No stock matches")).toBeInTheDocument();
  });
});
