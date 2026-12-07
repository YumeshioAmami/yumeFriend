import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const productRoot = path.resolve(import.meta.dirname, "../..");
const version = "0.2.0";
const release = `https://github.com/YumeshioAmami/yumeCore/releases/download/v${version}`;
const force = process.argv.includes("--force");

async function prepare(directory, name, expectedHash) {
  const target = path.join(directory, name);
  const sha256 = (data) => createHash("sha256").update(data).digest("hex");
  if (!force && fs.existsSync(target) && sha256(fs.readFileSync(target)) === expectedHash) return target;

  const response = await fetch(`${release}/${name}`);
  if (!response.ok) throw new Error(`下载 ${name} 失败：HTTP ${response.status}`);
  const data = Buffer.from(await response.arrayBuffer());
  if (sha256(data) !== expectedHash) throw new Error(`${name} 的 SHA-256 与发布版本不符`);
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(target, data);
  return target;
}

if (process.argv[2] === "android") {
  const build = path.join(productRoot, "android", "build");
  const zip = await prepare(build, `yumeCore-maven-${version}.zip`,
    "feeba18a9e5b754e1d503ee68041457d9a735251f44057659b9f8b43d18271e7");
  const repository = path.join(build, "yumeCore-maven");
  fs.mkdirSync(repository, { recursive: true });
  execFileSync("jar", ["xf", zip], { cwd: repository, stdio: "inherit" });
} else {
  await prepare(path.join(productRoot, "desktop", "resources"), "yumeCoreHost.jar",
    "19562e030e692191f37282687b4a96bc045082f11a88aa7b424a4395766eaffa");
}
