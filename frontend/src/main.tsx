import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import { App } from "./App";
import { TooltipProvider } from "./components/ui/Overlay";
import { ToastProvider } from "./components/ui/Toast";
import { ApiError } from "./lib/api";
import { SESSION_KEY } from "./lib/session";
import { watchSystemTheme } from "./lib/theme";
import "./styles/index.css";

watchSystemTheme();

// When the server says the session is gone (idle expiry, revocation, rotation elsewhere), refresh the
// session query so the app returns to sign-in instead of showing "Sign in to continue" on every page.
function onApiError(err: unknown) {
  if (err instanceof ApiError && err.status === 401 && err.code === "unauthenticated") {
    void queryClient.invalidateQueries({ queryKey: SESSION_KEY });
  }
}

const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onApiError }),
  mutationCache: new MutationCache({ onError: onApiError }),
  defaultOptions: {
    queries: {
      retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
});

// A data router (one catch-all route; App keeps its own <Routes>) so pages can block navigation,
// including the browser's Back and Forward buttons, while an edit can't be saved (M2 closeout).
const router = createBrowserRouter([{ path: "*", element: <App /> }]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
);
