// Run the Khronos glTF validator over every .glb and .gltf under a folder; fail on any error.
//
//   node tests/gltf_validate.js VALIDATOR_DIR FOLDER [--max-warnings N]
//
// VALIDATOR_DIR is the unpacked gltf-validator npm package (the Nix shells set SPINDLE_GLTF_VALIDATOR). External
// buffers and images of a .gltf are read from beside it. Any path with a "refusals" folder in it is skipped: the
// suites keep inputs that are broken on purpose there. Prints one line per file (errors, warnings, infos) and the
// messages of any file with errors; exits 1 on errors, 2 on bad usage or when no file was found.
"use strict";
const fs = require("fs");
const path = require("path");

const [validatorDir, folder] = process.argv.slice(2);
if (!validatorDir || !folder || !fs.existsSync(folder)) {
  console.error("usage: node tests/gltf_validate.js VALIDATOR_DIR FOLDER");
  process.exit(2);
}
const validator = require(path.resolve(validatorDir));

function walk(dir) {
  let found = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== "refusals") found = found.concat(walk(full));
    } else if (/\.(glb|gltf)$/i.test(entry.name)) {
      found.push(full);
    }
  }
  return found;
}

async function check(file) {
  const data = new Uint8Array(fs.readFileSync(file));
  return validator.validateBytes(data, {
    uri: path.basename(file),
    maxIssues: 0,
    externalResourceFunction: (uri) =>
      new Promise((resolve, reject) => {
        const target = path.resolve(path.dirname(file), decodeURIComponent(uri));
        if (path.dirname(target) !== path.dirname(path.resolve(file)) && !target.startsWith(path.dirname(path.resolve(file)) + path.sep)) {
          reject(new Error("outside the export folder: " + uri));
          return;
        }
        fs.readFile(target, (error, bytes) => (error ? reject(error) : resolve(new Uint8Array(bytes))));
      }),
  });
}

(async () => {
  const files = walk(folder);
  if (files.length === 0) {
    console.log(`gltf-validator ${validator.version()}: no glTF files under ${folder}`);
    process.exit(2);
  }
  let errors = 0;
  for (const file of files) {
    const report = await check(file);
    const issues = report.issues;
    errors += issues.numErrors;
    console.log(`gltf-validator: ${path.relative(folder, file)}: ${issues.numErrors} errors, ${issues.numWarnings} warnings, ${issues.numInfos} infos`);
    for (const message of issues.messages) {
      if (message.severity === 0 || process.env.SPINDLE_GLTF_VERBOSE) {
        console.log(`  ${["error", "warning", "info", "hint"][message.severity]} ${message.code} ${message.pointer || ""}: ${message.message}`);
      }
    }
  }
  console.log(`gltf-validator ${validator.version()}: ${files.length} files, ${errors} errors`);
  process.exit(errors ? 1 : 0);
})().catch((error) => {
  console.error("gltf-validator failed: " + error);
  process.exit(1);
});
