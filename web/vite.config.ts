import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Keep the archive on GitHub. Only the newest three entries ship to browsers.
const notes = readFileSync(new URL("./CHANGELOG.md", import.meta.url), "utf8")
  .split(/^## /m)
  .slice(1, 4)
  .map((entry) => {
    const [heading, summary, detail] = entry.trim().split(/\r?\n\s*\r?\n/);
    const [version, date] = heading.split(" · ");
    if (!date || !summary || !detail)
      throw new Error("Incomplete web release: " + heading);
    return { version, date, summary, detail };
  });
const version = readFileSync(
  new URL("./VERSION", import.meta.url),
  "utf8",
).trim();
if (notes[0]?.version !== version)
  throw new Error("Update web/CHANGELOG.md for " + version);

export default defineConfig({
  define: { __RECENT_RELEASES__: JSON.stringify(notes) },
  plugins: [react()],
  build: {
    outDir: process.env.CLUSTERX_WEB_OUT_DIR || "dist",
    emptyOutDir: true,
  },
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
});
