import { useState } from "react";
import { RouterProvider } from "react-router-dom";
import { AppProviders } from "@/app/providers";
import { createAppRouter } from "@/app/router";

interface AppProps {
  router?: ReturnType<typeof createAppRouter>;
}

export function App({ router }: AppProps = {}) {
  const [defaultRouter] = useState(() => router ?? createAppRouter());

  return (
    <AppProviders>
      <RouterProvider router={router ?? defaultRouter} />
    </AppProviders>
  );
}
