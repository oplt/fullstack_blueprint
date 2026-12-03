import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "./src/features/identity/AuthProvider";
import MemoryView from "./src/features/memory/MemoryView";
import "./src/index.css";
const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
createRoot(document.getElementById("root")!).render(<QueryClientProvider client={client}><AuthProvider><MemoryView /></AuthProvider></QueryClientProvider>);
