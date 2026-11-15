// Starts the real FastAPI backend for browser tests with a fresh temporary database.
// Python is taken from $SUPPLYMIND_PYTHON, else backend/.venv, else `python` on PATH (as in CI).
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const backend = resolve(here, "..", "..", "backend");
const tmp = join(here, ".tmp");
mkdirSync(tmp, { recursive: true });
const db = join(tmp, "e2e.db");
for (const f of [db, `${db}-journal`, `${db}-wal`, `${db}-shm`]) rmSync(f, { force: true });

const venvPython = process.platform === "win32" ? join(backend, ".venv", "Scripts", "python.exe") : join(backend, ".venv", "bin", "python");
const python = process.env.SUPPLYMIND_PYTHON ?? (existsSync(venvPython) ? venvPython : "python");
const port = process.env.E2E_API_PORT ?? "8101";

const child = spawn(python, ["-m", "uvicorn", "supplymind.main:app", "--host", "127.0.0.1", "--port", port, "--log-level", "warning"], {
  cwd: backend,
  env: { ...process.env, SUPPLYMIND_DB: `sqlite:///${db.replaceAll("\\", "/")}` },
  stdio: "inherit",
});
child.on("exit", (code) => process.exit(code ?? 0));
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill());
