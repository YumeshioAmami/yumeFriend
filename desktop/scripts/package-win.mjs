import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const desktop = path.resolve(import.meta.dirname, "..");
const backend = path.join(desktop, "backend");
const output = path.join(desktop, "build");
const java = path.join(output, "java");

fs.mkdirSync(output, { recursive: true });
fs.rmSync(java, { recursive: true, force: true });
execFileSync("jlink", [
  "--add-modules", "java.se,jdk.crypto.ec,jdk.unsupported",
  "--strip-debug", "--no-header-files", "--no-man-pages", "--compress=2",
  "--output", java,
], { stdio: "inherit" });
execFileSync(path.join(backend, ".venv", "Scripts", "python.exe"), [
  "-m", "PyInstaller", "--noconfirm", "--onedir",
  "--name", "yumefriend-backend", "--paths", backend,
  "--distpath", output, "--workpath", path.join(output, "pyinstaller"),
  "--specpath", output, "--collect-submodules", "uvicorn",
  path.join(backend, "yumefriend", "main.py"),
], { cwd: backend, stdio: "inherit" });
