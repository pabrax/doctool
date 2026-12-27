/**
 * Every option the generic tool form shows must have a Spanish text.
 *
 * The option schemas are read from src/test/tool-schemas.json. When the repo's Python venv exists,
 * that fixture is also compared with the tool code, so it cannot go stale unnoticed.
 * Regenerate it (from web/): npx vitest run src/components/toolTranslations.test.ts -u
 */
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import es from "@/i18n/es";

interface Option {
  enum?: (string | number)[];
  description?: string;
}
type SchemaProp = Option & { anyOf?: (Option & { type?: string })[] };
type Schemas = Record<string, Record<string, Option>>;

/** Tools with their own page instead of the generic form (ToolPage redirects them). */
const OWN_PAGE = ["organize"];
/** Font and paper size names, shown as they are in every language. */
const PROPER_NOUNS = ["a4", "A4", "Helvetica", "Helvetica-Bold", "Times-Roman", "Courier"];

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../../..");
const fixture = resolve(here, "../test/tool-schemas.json");
const python = [".venv/Scripts/python.exe", ".venv/bin/python"].map((p) => resolve(repo, p)).find(existsSync);

// Reads Params rather than params_schema(), which drops options whose engine is not installed.
const DUMP_SCHEMAS = [
  "import json, doctool.tools",
  "from doctool.tools.base import registry",
  "tools = sorted(registry.all(), key=lambda t: t.id)",
  "print(json.dumps({t.id: t.Params.model_json_schema().get('properties', {}) for t in tools}))",
].join("\n");

/** Keep only what needs a translation; Optional fields carry it inside `anyOf`. */
function translatable(prop: SchemaProp): Option {
  const merged = { ...prop.anyOf?.find((o) => o.type !== "null"), ...prop };
  return { enum: merged.enum, description: merged.description };
}

function schemasFromCode(interpreter: string): Schemas {
  const out = execFileSync(interpreter, ["-c", DUMP_SCHEMAS], {
    encoding: "utf-8",
    env: { ...process.env, PYTHONPATH: resolve(repo, "api"), PYTHONIOENCODING: "utf-8" },
  });
  const tools = JSON.parse(out) as Record<string, Record<string, SchemaProp>>;
  return Object.fromEntries(
    Object.entries(tools).map(([id, props]) => [
      id,
      Object.fromEntries(Object.entries(props).map(([name, prop]) => [name, translatable(prop)])),
    ]),
  );
}

function requiredKeys(schemas: Schemas): string[] {
  const keys = Object.entries(schemas)
    .filter(([toolId]) => !OWN_PAGE.includes(toolId))
    .flatMap(([toolId, props]) =>
      Object.entries(props).flatMap(([name, option]) => [
        `params.${name}`,
        ...(option.description ? [`hints.${toolId}.${name}`] : []),
        ...(option.enum ?? [])
          .filter((v): v is string => typeof v === "string" && !PROPER_NOUNS.includes(v))
          .map((v) => `values.${v}`),
      ]),
    );
  return [...new Set(keys)];
}

function hasText(dictionary: object, key: string): boolean {
  const text = key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], dictionary);
  return typeof text === "string" && text.length > 0;
}

describe("tool option translations", () => {
  it.skipIf(!python)(
    "has a fixture that matches the Python tool schemas",
    async () => {
      await expect(`${JSON.stringify(schemasFromCode(python!), null, 2)}\n`).toMatchFileSnapshot(fixture);
    },
    30_000,
  );

  it("has a Spanish text for every option label, hint and value", () => {
    const schemas = JSON.parse(readFileSync(fixture, "utf-8")) as Schemas;
    expect(requiredKeys(schemas).filter((key) => !hasText(es, key))).toEqual([]);
  });
});
