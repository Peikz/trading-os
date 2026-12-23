// The formula box: checked while you type, a number can't be a filter, examples fill it in.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { mockApi } from "../test/mockApi";
import { FormulaMenu } from "./FormulaMenu";

const help = {
  examples: [
    { name: "Inside day", text: "H < H1 AND L > L1", yes_no: true },
    { name: "Change over 5 days, in %", text: "100 * (C / C5 - 1)", yes_no: false },
  ],
  words: [["C1", "One bar ago"]],
};
const routes = {
  "GET /api/formula/help": help,
  "GET /api/formula/check": (url: string) => {
    const text = new URLSearchParams(url.split("?")[1]).get("text")!;
    if (text.includes("&&")) return { ok: false, yes_no: false, message: "Write AND instead of &&.", at: 2 };
    return { ok: true, yes_no: /[<>]/.test(text), message: null, at: null };
  },
};

function setup() {
  mockApi(routes);
  const filter = vi.fn();
  const column = vi.fn();
  render(
    <FormulaMenu
      button="+ Formula"
      dialog="Add a formula"
      named
      actions={[{ label: "Use as filter", yesNo: true, run: filter }, { label: "Add as column", run: column }]}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "+ Formula" }));
  return { filter, column, box: screen.getByLabelText("Formula") };
}

describe("FormulaMenu", () => {
  it("says what is wrong and only lets a readable formula through", async () => {
    const { box, filter } = setup();
    const use = screen.getByRole("button", { name: "Use as filter" });
    expect(use).toBeDisabled();
    fireEvent.change(box, { target: { value: "C > O && V > 1" } });
    expect(await screen.findByText("Write AND instead of &&.")).toBeInTheDocument();
    expect(box).toHaveAttribute("aria-invalid", "true");
    expect(use).toBeDisabled();
    fireEvent.change(box, { target: { value: " C > O " } });
    expect(use).toBeDisabled(); // not checked yet
    await waitFor(() => expect(use).toBeEnabled());
    fireEvent.click(use);
    expect(filter).toHaveBeenCalledWith("C > O", "");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("offers a number as a column only, with the example's name", async () => {
    const { column } = setup();
    fireEvent.click(await screen.findByRole("button", { name: /Change over 5 days/ }));
    const add = screen.getByRole("button", { name: "Add as column" });
    await waitFor(() => expect(add).toBeEnabled());
    expect(screen.getByRole("button", { name: "Use as filter" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Gives a number");
    fireEvent.click(add);
    expect(column).toHaveBeenCalledWith("100 * (C / C5 - 1)", "Change over 5 days, in %");
  });
});
