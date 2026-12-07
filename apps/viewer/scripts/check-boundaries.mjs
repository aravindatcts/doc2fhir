#!/usr/bin/env node
/**
 * Architecture fitness function for `apps/viewer`.
 *
 * Enforces:
 * 1. `shared/` never imports from `features/`, `pages/`, or `app/`.
 * 2. `features/<A>/` never imports internals of another `features/<B>/`.
 * 3. Direct `fetch(` calls are restricted to `shared/api/` and `api/`.
 */

import fs from "node:fs";
import path from "node:path";

const SRC_ROOT = path.resolve(import.meta.dirname, "..", "src");

function walk(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__") continue;
      out.push(...walk(full));
    } else if (/\.(ts|tsx)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

const IMPORT_RE = /(?:import|export)\s+(?:type\s+)?[\s\S]*?\s+from\s+["']([^"']+)["']|import\(\s*["']([^"']+)["']\s*\)/g;
const FETCH_RE = /\bfetch\s*\(/;

function resolveImport(fromFile, spec) {
  if (!spec.startsWith(".")) return null;
  const resolved = path.resolve(path.dirname(fromFile), spec);
  return path.relative(SRC_ROOT, resolved).replaceAll("\\", "/");
}

function featureName(relPath) {
  const match = /^features\/([^/]+)\//.exec(relPath);
  return match ? match[1] : null;
}

const violations = [];
for (const file of walk(SRC_ROOT)) {
  const rel = path.relative(SRC_ROOT, file).replaceAll("\\", "/");
  const text = fs.readFileSync(file, "utf8");

  if (FETCH_RE.test(text) && !rel.startsWith("shared/api/") && !rel.startsWith("api/")) {
    violations.push(`${rel}: direct fetch() call outside shared/api or api`);
  }

  for (const match of text.matchAll(IMPORT_RE)) {
    const spec = match[1] || match[2];
    if (!spec) continue;
    const target = resolveImport(file, spec);
    if (!target) continue;

    if (rel.startsWith("shared/") && /^(features|pages|app)\//.test(target)) {
      violations.push(`${rel}: shared module must not import ${target}`);
    }

    const srcFeature = featureName(rel);
    const dstFeature = featureName(target);
    if (srcFeature && dstFeature && srcFeature !== dstFeature) {
      violations.push(`${rel}: cross-feature import from features/${srcFeature} to ${target}`);
    }
  }
}

if (violations.length > 0) {
  console.error("Frontend architecture boundary violations found:");
  for (const v of violations) console.error(`  - ${v}`);
  process.exit(1);
}

console.log("Frontend architecture boundaries OK.");
