import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// adresa fixa: trebuie sa fie aceeasi cu WEB_ORIGIN din .env-ul API-ului
// strictPort: pe alt port browserul ar bloca raspunsurile API-ului
const server = { host: "127.0.0.1", port: 5173, strictPort: true };

export default defineConfig({
  plugins: [react()],
  server,
  preview: server,
});
