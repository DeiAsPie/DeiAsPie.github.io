// Runs the fast checks listed in scripts/fast-checks.json, in order.
// Usage: node scripts/run_fast_checks.js [path/to/checks.json] [path/to/root]
// Stops at the first failing check, names it, and exits with its exit code.
// The pre-push hook and mise run this file; CI keeps its own named steps and
// a workflow test checks that they match the list.
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const root = process.argv[3]
  ? path.resolve(process.argv[3])
  : path.resolve(__dirname, "..");
const listPath = process.argv[2]
  ? path.resolve(process.argv[2])
  : path.join(__dirname, "fast-checks.json");
const checks = JSON.parse(fs.readFileSync(listPath, "utf8"));

for (const { name, command } of checks) {
  console.log(`==> ${name}: ${command}`);
  const result = spawnSync(command, {
    cwd: root,
    shell: true,
    stdio: "inherit",
  });
  if (result.status !== 0) {
    const code = result.status ?? 1;
    console.error(`Fast check failed: ${name} (exit ${code}).`);
    process.exit(code);
  }
}
console.log(`All ${checks.length} fast checks passed.`);
