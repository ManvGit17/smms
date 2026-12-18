import { Link } from "@tanstack/react-router";
import { buttonStyles } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/feedback";

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-lg px-4 py-20">
      <EmptyState
        title="We could not find that page"
        action={
          <Link to="/" className={buttonStyles()}>
            Go to the dashboard
          </Link>
        }
      >
        The link may be old, or the page may have moved.
      </EmptyState>
    </div>
  );
}
