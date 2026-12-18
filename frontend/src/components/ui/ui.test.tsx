import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Button } from "./button";
import { ErrorState } from "./feedback";
import { Field, Input } from "./form";

describe("Field", () => {
  it("connects the label, the control and the error for screen readers", () => {
    render(<Field label="Email" error="Enter a valid email">{(p) => <Input {...p} />}</Field>);
    const input = screen.getByLabelText("Email");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Enter a valid email");
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a valid email");
  });
});

describe("Button", () => {
  it("is disabled and busy while loading, and does not fire", async () => {
    const onClick = vi.fn();
    render(<Button loading onClick={onClick}>Save</Button>);
    const button = screen.getByRole("button", { name: "Save" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    await userEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe("ErrorState", () => {
  it("says what failed and offers a retry", async () => {
    const retry = vi.fn();
    render(<ErrorState message="We could not load that." onRetry={retry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("We could not load that.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
