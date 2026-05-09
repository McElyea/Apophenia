const fs = require("fs");
const path = require("path");

const extensionRoot = path.resolve(__dirname, "..");
const source = path.join(extensionRoot, "node_modules", "@mozilla", "readability", "Readability.js");
const targetDir = path.join(extensionRoot, "vendor");
const target = path.join(targetDir, "readability.js");

if (!fs.existsSync(source)) {
  throw new Error("Run npm install before npm run bundle.");
}

fs.mkdirSync(targetDir, { recursive: true });
fs.copyFileSync(source, target);
console.log(`wrote ${path.relative(extensionRoot, target)}`);
