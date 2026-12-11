import { describe, it, expect, vi } from "vitest";
import { useState } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Tabs, TabPanel, tabId, tabPanelId } from "@/components/ui";
import type { TabItem } from "@/components/ui";

type Value = "article" | "media" | "x";
const TABS: TabItem<Value>[] = [
  { value: "article", label: "Article" },
  { value: "media", label: "Media" },
  { value: "x", label: "X" },
];

function Harness({ initial = "article" as Value, onChange }: { initial?: Value; onChange?: (v: Value) => void }) {
  const [value, setValue] = useState<Value>(initial);
  return (
    <>
      <Tabs
        label="Campaign sections"
        idBase="t"
        tabs={TABS}
        value={value}
        onChange={(v) => {
          setValue(v);
          onChange?.(v);
        }}
      />
      {TABS.map((tab) => (
        <TabPanel key={tab.value} idBase="t" value={tab.value} selected={value === tab.value}>
          <input aria-label={`${tab.label} field`} defaultValue="" />
        </TabPanel>
      ))}
    </>
  );
}

const tab = (name: string) => screen.getByRole("tab", { name });

describe("Tabs (kit)", () => {
  it("draws a named tablist with tabs linked to their panels", () => {
    render(<Harness />);
    expect(screen.getByRole("tablist", { name: "Campaign sections" })).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Article", "Media", "X"]);
    expect(tab("Article")).toHaveAttribute("id", tabId("t", "article"));
    expect(tab("Article")).toHaveAttribute("aria-controls", tabPanelId("t", "article"));
    expect(tab("Article")).toHaveAttribute("aria-selected", "true");
    expect(tab("Media")).toHaveAttribute("aria-selected", "false");
    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveAttribute("id", "t-panel-article");
    expect(panel).toHaveAttribute("aria-labelledby", "t-tab-article");
  });

  it("makes every tab at least 44px tall", () => {
    render(<Harness />);
    for (const t of screen.getAllByRole("tab")) expect(t).toHaveClass("min-h-11");
  });

  it("uses a roving tabindex", () => {
    render(<Harness />);
    expect(tab("Article")).toHaveAttribute("tabindex", "0");
    expect(tab("Media")).toHaveAttribute("tabindex", "-1");
    expect(tab("X")).toHaveAttribute("tabindex", "-1");
  });

  it("moves and selects with the arrow keys, wrapping, and with Home and End", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    tab("Article").focus();

    fireEvent.keyDown(tab("Article"), { key: "ArrowLeft" });
    expect(tab("X")).toHaveFocus();
    expect(tab("X")).toHaveAttribute("aria-selected", "true");
    expect(tab("X")).toHaveAttribute("tabindex", "0");
    expect(tab("Article")).toHaveAttribute("tabindex", "-1");

    fireEvent.keyDown(tab("X"), { key: "ArrowRight" });
    expect(tab("Article")).toHaveFocus();

    fireEvent.keyDown(tab("Article"), { key: "End" });
    expect(tab("X")).toHaveFocus();
    fireEvent.keyDown(tab("X"), { key: "Home" });
    expect(tab("Article")).toHaveFocus();
    expect(onChange).toHaveBeenLastCalledWith("article");
  });

  it("selects on click", () => {
    render(<Harness />);
    fireEvent.click(tab("Media"));
    expect(tab("Media")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("id", "t-panel-media");
  });

  it("keeps hidden panels mounted, so their state survives a switch", () => {
    render(<Harness />);
    const field = screen.getByLabelText("Article field") as HTMLInputElement;
    fireEvent.change(field, { target: { value: "kept" } });
    fireEvent.click(tab("X"));
    const hidden = document.getElementById("t-panel-article")!;
    expect(hidden).toHaveAttribute("hidden");
    expect(hidden).toContainElement(field);
    fireEvent.click(tab("Article"));
    expect(screen.getByLabelText("Article field")).toHaveValue("kept");
  });

  it("lets several tabs control one panel", () => {
    render(
      <Tabs
        label="Sections"
        idBase="m"
        tabs={[
          { value: "x", label: "X", panelId: "posts" },
          { value: "linkedin", label: "LinkedIn", panelId: "posts" },
        ]}
        value="x"
        onChange={() => {}}
      />,
    );
    expect(tab("X")).toHaveAttribute("aria-controls", "posts");
    expect(tab("LinkedIn")).toHaveAttribute("aria-controls", "posts");
  });

  it("fades only the side that has more tabs out of view", () => {
    render(<Harness />);
    const list = screen.getByRole("tablist");
    expect(list).toHaveClass("overflow-x-auto");
    const size = { scrollWidth: 600, clientWidth: 300, scrollLeft: 0 };
    for (const key of Object.keys(size) as (keyof typeof size)[]) {
      Object.defineProperty(list, key, { configurable: true, get: () => size[key] });
    }
    const fade = (side: string) => document.querySelector(`[data-tabs-fade="${side}"]`);

    act(() => {
      fireEvent.scroll(list);
    });
    expect(fade("start")).toBeNull();
    expect(fade("end")).not.toBeNull();

    size.scrollLeft = 150;
    act(() => {
      fireEvent.scroll(list);
    });
    expect(fade("start")).not.toBeNull();
    expect(fade("end")).not.toBeNull();

    size.scrollLeft = 300;
    act(() => {
      fireEvent.scroll(list);
    });
    expect(fade("start")).not.toBeNull();
    expect(fade("end")).toBeNull();
  });

  it("shows no fades when the tabs fit", () => {
    render(<Harness />);
    act(() => {
      fireEvent.scroll(screen.getByRole("tablist"));
    });
    expect(document.querySelector("[data-tabs-fade]")).toBeNull();
  });

  it("scrolls the selected tab into view, without smooth scrolling under reduced motion", () => {
    window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as unknown as typeof window.matchMedia;
    try {
      render(<Harness />);
      const list = screen.getByRole("tablist");
      Object.defineProperty(list, "scrollWidth", { configurable: true, get: () => 600 });
      Object.defineProperty(list, "clientWidth", { configurable: true, get: () => 200 });
      Object.defineProperty(tab("X"), "offsetLeft", { configurable: true, get: () => 400 });
      Object.defineProperty(tab("X"), "offsetWidth", { configurable: true, get: () => 100 });
      const scrollTo = vi.fn();
      list.scrollTo = scrollTo as unknown as typeof list.scrollTo;
      fireEvent.click(tab("X"));
      expect(scrollTo).toHaveBeenCalledWith({ left: 300, behavior: "auto" });
    } finally {
      // @ts-expect-error jsdom has no matchMedia of its own.
      delete window.matchMedia;
    }
  });
});
