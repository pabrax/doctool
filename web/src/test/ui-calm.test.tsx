import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { doc, mockFetch, renderApp, rotateTool, version } from "@/test/utils";

const wordTool = { ...rotateTool, id: "word2pdf", title: "Word to PDF", group: "office", accepts: "office" as const };

describe("UI wave 1", () => {
  it("offers a PDF document only the tools that take a PDF (F4)", async () => {
    mockFetch({
      "GET /tools": { body: [rotateTool, wordTool] },
      "GET /documents/d1": { body: doc() },
      "GET /documents/d1/versions": { body: [version()] },
    });
    const { container } = renderApp("/library/d1");
    await screen.findByDisplayValue("report.pdf");
    const actions = container.querySelector<HTMLElement>('[aria-labelledby="actions-h"]')!;
    await waitFor(() => expect(actions.querySelectorAll("button").length).toBeGreaterThan(0));
    expect(actions.textContent).not.toMatch(/word/i);
  });

  it("opens the file picker from anywhere in the drop zone, once (F5)", async () => {
    mockFetch({ "GET /tools": { body: [] }, "GET /documents": { body: [] } });
    renderApp("/");
    const input = await screen.findByTestId("file-input");
    const opened = vi.spyOn(input as HTMLInputElement, "click");
    fireEvent.click(screen.getByText(/drop files here|suelta/i));
    expect(opened).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: /select files|elegir archivos|seleccionar/i }));
    expect(opened).toHaveBeenCalledTimes(2);
  });

  it("keeps focus on the card menu after a cancelled delete", async () => {
    mockFetch({ "GET /tools": { body: [] }, "GET /documents": { body: [doc()] } });
    vi.spyOn(window, "confirm").mockReturnValue(false);
    renderApp("/");
    const more = await screen.findByRole("button", { name: /(more actions|más acciones): report\.pdf/i });
    await userEvent.click(more);
    await userEvent.click(screen.getByRole("button", { name: /(delete|eliminar): report\.pdf/i }));
    expect(more).toHaveFocus();
  });

  it("puts card delete inside a menu that Escape closes (F16)", async () => {
    mockFetch({ "GET /tools": { body: [] }, "GET /documents": { body: [doc()] } });
    renderApp("/");
    const more = await screen.findByRole("button", { name: /(more actions|más acciones): report\.pdf/i });
    const remove = () => screen.queryByRole("button", { name: /(delete|eliminar): report\.pdf/i });
    expect(remove()).not.toBeInTheDocument();
    await userEvent.click(more);
    expect(remove()).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(remove()).not.toBeInTheDocument();
    expect(more).toHaveFocus();
  });
});
