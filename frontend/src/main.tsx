import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Toaster } from "sonner";
import { ApiError, setSessionLostHandler } from "@/api/client";
import { keys } from "@/api/queries";
import { makeRouter } from "@/app/router";
import "@/styles/index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      // A 4xx will not get better by asking again; a dropped connection might.
      retry: (count, error) => !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 2,
      refetchOnWindowFocus: true,
    },
  },
});
const router = makeRouter(queryClient);

// When the session cannot be renewed, show the login page (and come back here afterwards).
setSessionLostHandler(() => {
  queryClient.setQueryData(keys.session, null);
  void router.navigate({ to: "/login", search: { next: router.state.location.href, verified: undefined } });
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
      <Toaster position="bottom-right" richColors closeButton />
    </QueryClientProvider>
  </StrictMode>,
);
