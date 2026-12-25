import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { App } from "./App";
import { ApiDocs } from "./pages/ApiDocs";
import "./styles/admin.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      {location.pathname === "/api-docs" ? <ApiDocs /> : <App />}
    </BrowserRouter>
  </StrictMode>,
);
