import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import "./styles/app.css";

const App =
  import.meta.env.VITE_ATLAS_DEMO === "1"
    ? lazy(async () => {
        const invite = new URLSearchParams(location.hash.slice(1)).get("invite");
        if (invite !== null) history.replaceState(history.state, "", location.pathname + location.search);
        const { DemoApp } = await import("./features/DemoApp");
        return { default: () => <DemoApp initialInvite={invite ?? ""} /> };
      })
    : lazy(() => import("./App").then(({ App }) => ({ default: App })));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Suspense
      fallback={
        <div className="state-panel" role="status">
          正在打开…
        </div>
      }
    >
      <App />
    </Suspense>
  </StrictMode>,
);
