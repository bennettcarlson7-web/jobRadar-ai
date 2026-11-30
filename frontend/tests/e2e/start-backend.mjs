// Starts the real backend on a fresh temporary database for end-to-end tests.
import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const backend = resolve(import.meta.dirname, "../../../backend");
const python = join(backend, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const dataDir = process.env.E2E_DATA_DIR || join(tmpdir(), "jobradar-e2e");
rmSync(dataDir, { recursive: true, force: true });
mkdirSync(dataDir, { recursive: true });

const env = {
  ...process.env,
  JOBRADAR_DATABASE_URL: `sqlite:///${join(dataDir, "e2e.db").split("\\").join("/")}`,
  JOBRADAR_DATA_DIR: dataDir,
  JOBRADAR_SCHEDULER_ENABLED: "false",
  JOBRADAR_AUTH_MODE: "local",
  JOBRADAR_LLM_PROVIDER: "none",
  JOBRADAR_PORT: "8010",
  JOBRADAR_LOG_LEVEL: "WARNING",
  JOBRADAR_STARTER_WATCHLIST: "false", // never reach real job boards from tests
  JOBRADAR_JOB_SCOPE: "all",
};

const mig = spawnSync(python, ["-m", "alembic", "upgrade", "head"], { cwd: backend, env, stdio: "inherit" });
if (mig.status !== 0) process.exit(mig.status ?? 1);

const server = spawn(python, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8010"], {
  cwd: backend,
  env,
  stdio: "inherit",
});
const stop = () => server.kill();
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
process.on("exit", stop);
server.on("exit", (code) => process.exit(code ?? 0));
