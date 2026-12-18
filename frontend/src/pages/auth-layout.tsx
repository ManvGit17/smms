import { Outlet } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { Card } from "@/components/ui/feedback";

/** The frame around every page a logged-out visitor can see. */
export function AuthLayout({ children }: { children?: ReactNode }) {
  return (
    <div className="grid min-h-dvh place-items-center px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-2 text-xl font-semibold tracking-tight">
          <span className="grid size-8 place-items-center rounded-lg bg-primary text-primary-fg" aria-hidden>
            S
          </span>
          SMMS
        </div>
        <Card className="p-6 sm:p-8">
          <main id="main">{children ?? <Outlet />}</main>
        </Card>
      </div>
    </div>
  );
}
