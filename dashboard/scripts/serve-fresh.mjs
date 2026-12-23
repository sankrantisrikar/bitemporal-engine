// Serve the demo from newly seeded data in a temporary folder, so tests and recordings always
// start from the same log and never touch the data in ../data.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [python, port] = process.argv.slice(2);
const data = mkdtempSync(join(tmpdir(), "bitemporal-engine-"));
const server = spawn(python, ["-m", "timemachine_api.demo"], {
  stdio: "inherit",
  env: {
    ...process.env,
    TM_DATA: data,
    TM_PORT: port,
    TM_STATIC: "dist",
    TM_BENCH: "../bench/results",
  },
});
const stop = () => server.kill();
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
server.on("exit", (code) => {
  rmSync(data, { recursive: true, force: true });
  process.exit(code ?? 0);
});
