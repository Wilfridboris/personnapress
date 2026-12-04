import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { Field } from "@/components/ui/Field";
import { FieldError } from "@/components/ui/FieldError";
import { Input } from "@/components/ui/Input";

describe("Field", () => {
  it("labels the control with visible text and sets its id", () => {
    render(
      <Field id="title" label="Title">
        <Input />
      </Field>
    );
    const input = screen.getByLabelText("Title");
    expect(input).toHaveAttribute("id", "title");
    expect(input).not.toHaveAttribute("aria-invalid");
    expect(input).not.toHaveAttribute("aria-describedby");
  });

  it("adds (required) to the label text and aria-required to the control", () => {
    render(
      <Field id="name" label="Name" required>
        <Input />
      </Field>
    );
    const input = screen.getByLabelText("Name (required)");
    expect(input).toHaveAttribute("aria-required", "true");
  });

  it("describes the control by hint, counter and error, in that order", () => {
    render(
      <Field id="body" label="Post" hint="At least 20 characters." error="Enter the post text." counter={{ value: 312, max: 2200 }}>
        <textarea aria-describedby="outside" />
      </Field>
    );
    const textarea = screen.getByLabelText("Post");
    expect(textarea).toHaveAttribute("aria-describedby", "outside body-hint body-counter body-error");
    expect(textarea).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText("312 / 2,200")).toHaveAttribute("id", "body-counter");
  });

  it("keeps the error out of live regions", () => {
    render(
      <Field id="t" label="Title" error="Enter a title.">
        <Input />
      </Field>
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveAccessibleDescription("Enter a title.");
  });

  it("turns the counter danger at 95% by default", () => {
    const { rerender } = render(
      <Field id="c" label="Post" counter={{ value: 94, max: 100 }}>
        <textarea />
      </Field>
    );
    expect(screen.getByText("94 / 100").className).toContain("text-graphite");
    rerender(
      <Field id="c" label="Post" counter={{ value: 95, max: 100 }}>
        <textarea />
      </Field>
    );
    expect(screen.getByText("95 / 100").className).toContain("text-danger");
  });

  it("honours a custom warnAt", () => {
    render(
      <Field id="c" label="Post" counter={{ value: 80, max: 100, warnAt: 0.8 }}>
        <textarea />
      </Field>
    );
    expect(screen.getByText("80 / 100").className).toContain("text-danger");
  });

  it("says how many characters over the limit", () => {
    render(
      <Field id="c" label="Post" counter={{ value: 2212, max: 2200 }}>
        <textarea />
      </Field>
    );
    expect(screen.getByText("12 characters over").className).toContain("text-danger");
  });

  it("uses the singular for one character over", () => {
    render(
      <Field id="c" label="Post" counter={{ value: 101, max: 100 }}>
        <textarea />
      </Field>
    );
    expect(screen.getByText("1 character over")).toBeInTheDocument();
  });
});

describe("FieldError", () => {
  it("renders danger text with a hidden icon and no live role", () => {
    render(<FieldError id="e">Enter a title.</FieldError>);
    const el = screen.getByText("Enter a title.").closest("p")!;
    expect(el).toHaveAttribute("id", "e");
    expect(el.className).toContain("text-danger");
    expect(el).not.toHaveAttribute("role");
    expect(el).not.toHaveAttribute("aria-live");
    expect(el.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });
});
