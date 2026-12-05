import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import "../styles/tokens.css";
import "./app.css";

createRoot(document.getElementById("root")!).render(
  <BrowserRouter basename="/chat/react"><App /></BrowserRouter>
);

