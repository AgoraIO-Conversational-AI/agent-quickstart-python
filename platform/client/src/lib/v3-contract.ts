// Pure helpers for the Clause GA v3 contract, shared by the Studio UI and tests.

export type CampaignContact = {
  phone: string;
  values?: Record<string, string>;
};

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// Response-only fields: GA `pipeline.tts.model` is read-only, so PATCH must
// never echo or clear it (the TTS patch schema rejects unknown keys).
const READ_ONLY_PATCH_PATHS = new Set(["pipeline.tts.model"]);
// Variable-definition booleans default to false and are not nullable in GA.
const VARIABLE_BOOLEAN_FIELDS = new Set(["extract", "required"]);

// JSON merge patch from the loaded agent to the edited one: keys that were
// removed become null (variable booleans become false). Write-only
// credentials are never cleared implicitly; a managed credential is sent as
// `{ mode: "managed" }` with no `fields`.
export function mergePatch(
  previous: unknown,
  next: Record<string, unknown>,
  path: string[] = [],
): Record<string, unknown> {
  const patch: Record<string, unknown> = { ...next };
  if (!isRecord(previous)) return patch;
  const location = path.join(".");
  // Switching `pipeline.mode` replaces the active variant (cascaded or
  // realtime) as a whole, so the other mode's stages are not nulled.
  if (location === "pipeline" && previous.mode !== next.mode) return patch;
  const inVariable = path.length === 2 && path[0] === "variables";
  for (const [key, value] of Object.entries(previous)) {
    if (key === "credential") continue;
    const childPath = [...path, key];
    if (READ_ONLY_PATCH_PATHS.has(childPath.join("."))) continue;
    const nextValue = next[key];
    if (!(key in next)) {
      if (value === null || value === undefined) continue;
      patch[key] =
        inVariable && VARIABLE_BOOLEAN_FIELDS.has(key) ? false : null;
    } else if (isRecord(value) && isRecord(nextValue)) {
      patch[key] = mergePatch(value, nextValue, childPath);
    }
  }
  return patch;
}

const PIPELINE_STAGES = new Set(["asr", "llm", "tts", "mllm", "avatar"]);

function deepEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a !== typeof b || a === null || b === null) return false;
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((item, index) => deepEqual(item, b[index]));
  }
  if (typeof a === "object") {
    const recA = a as Record<string, unknown>;
    const recB = b as Record<string, unknown>;
    const keysA = Object.keys(recA);
    const keysB = Object.keys(recB);
    if (keysA.length !== keysB.length) return false;
    return keysA.every(
      (key) => Object.prototype.hasOwnProperty.call(recB, key) && deepEqual(recA[key], recB[key]),
    );
  }
  return false;
}

// Build a minimal JSON merge patch by diffing only the form-managed baseline
// snapshot against the edited form body, preserving untouched server fields
// (such as `pipeline.llm.tools`, `mcp_servers`, `turn_detection`, `silence_config`).
export function diffAgentPatch(
  baseline: Record<string, unknown>,
  next: Record<string, unknown>,
  path: string[] = [],
): Record<string, unknown> {
  const location = path.join(".");
  const stage = path.length === 2 && path[0] === "pipeline" && PIPELINE_STAGES.has(path[1]);
  const inVariable = path.length === 2 && path[0] === "variables";

  if (
    location === "pipeline" &&
    baseline.mode !== undefined &&
    next.mode !== undefined &&
    baseline.mode !== next.mode
  ) {
    return mergePatch(baseline, next, path);
  }
  if (
    stage &&
    baseline.vendor !== undefined &&
    next.vendor !== undefined &&
    baseline.vendor !== next.vendor
  ) {
    const stagePatch = mergePatch(baseline, next, path);
    if (location === "pipeline.tts") delete stagePatch.model;
    if (isRecord(stagePatch.credential) && stagePatch.credential.mode === "managed") {
      stagePatch.credential = { mode: "managed" };
    }
    return stagePatch;
  }

  const sanitizedNext =
    location === "" && (!isRecord(next.pipeline) || Object.keys(next.pipeline).length === 0)
      ? Object.fromEntries(Object.entries(next).filter(([key]) => key !== "pipeline"))
      : next;

  const patch: Record<string, unknown> = {};
  for (const [key, rawNext] of Object.entries(sanitizedNext)) {
    const childPath = [...path, key];
    if (READ_ONLY_PATCH_PATHS.has(childPath.join("."))) continue;
    const nextVal =
      stage && key === "credential" && isRecord(rawNext) && rawNext.mode === "managed"
        ? { mode: "managed" }
        : rawNext;
    if (!(key in baseline)) {
      patch[key] = nextVal;
    } else if (deepEqual(baseline[key], nextVal)) {
      continue;
    } else if (isRecord(baseline[key]) && isRecord(nextVal) && !(stage && key === "credential")) {
      const nested = diffAgentPatch(baseline[key] as Record<string, unknown>, nextVal, childPath);
      if (Object.keys(nested).length > 0) patch[key] = nested;
    } else {
      patch[key] = nextVal;
    }
  }

  for (const [key, oldVal] of Object.entries(baseline)) {
    if (stage && key === "credential") continue;
    const childPath = [...path, key];
    if (READ_ONLY_PATCH_PATHS.has(childPath.join("."))) continue;
    if (location === "" && key === "pipeline") continue;
    if (!(key in sanitizedNext)) {
      if (oldVal === null || oldVal === undefined) continue;
      patch[key] = inVariable && VARIABLE_BOOLEAN_FIELDS.has(key) ? false : null;
    }
  }

  if (location === "" && "pipeline" in patch && (!isRecord(patch.pipeline) || Object.keys(patch.pipeline).length === 0)) {
    delete patch.pipeline;
  }
  return patch;
}

export function sessionMatchesAgent(
  session: { agent_id?: string | null; agent_name?: string; labels?: Record<string, string> },
  agentId: string,
  agentName: string,
): boolean {
  // Explicit null marks an ephemeral session; never fall back to name matching.
  if (session.agent_id !== undefined) return session.agent_id === agentId;
  if (session.labels?.agent_id) return session.labels.agent_id === agentId;
  return Boolean(agentName) && session.agent_name === agentName;
}

export function parseCsvRows(value: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;

  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (character === '"') {
      if (quoted && value[index + 1] === '"') {
        field += '"';
        index += 1;
      } else {
        quoted = !quoted;
      }
    } else if (character === "," && !quoted) {
      row.push(field.trim());
      field = "";
    } else if ((character === "\n" || character === "\r") && !quoted) {
      if (character === "\r" && value[index + 1] === "\n") index += 1;
      row.push(field.trim());
      if (row.some(Boolean)) rows.push(row);
      row = [];
      field = "";
    } else {
      field += character;
    }
  }

  row.push(field.trim());
  if (row.some(Boolean)) rows.push(row);
  return rows;
}

// GA `CampaignContact.phone`: an E.164-style `+digits` number or a SIP
// user/extension (`[A-Za-z0-9][A-Za-z0-9_.-]*`), at most 30 characters.
const CAMPAIGN_CONTACT_PATTERN = /^(?:\+[0-9]+|[A-Za-z0-9][A-Za-z0-9_.-]*)$/;
const CAMPAIGN_CONTACT_MAX_LENGTH = 30;

export function campaignContactPhone(value: string): string | null {
  const trimmed = value.trim();
  // Strip readable separators from +numbers only; SIP users are sent as typed.
  const candidate = trimmed.startsWith("+")
    ? trimmed.replace(/[\s().-]/g, "")
    : trimmed;
  return candidate.length <= CAMPAIGN_CONTACT_MAX_LENGTH &&
    CAMPAIGN_CONTACT_PATTERN.test(candidate)
    ? candidate
    : null;
}

export function campaignContactsFromText(value: string): CampaignContact[] {
  const rows = parseCsvRows(value);
  if (rows.length === 0) return [];

  const headers = rows[0].map((header) =>
    header.replace(/^\uFEFF/, "").trim(),
  );
  const normalizedHeaders = headers.map((header) => header.toLowerCase());
  const phoneIndex = normalizedHeaders.indexOf("phone_number");

  if (phoneIndex >= 0) {
    return rows.slice(1).map((values, index) => {
      const phone = campaignContactPhone(values[phoneIndex] || "");
      if (!phone) {
        throw new Error(`CSV row ${index + 2} has an invalid phone_number.`);
      }
      // Extra columns become per-contact values for the agent's declared variables.
      const contactValues = Object.fromEntries(
        headers.flatMap((header, columnIndex) => {
          const cell = values[columnIndex]?.trim();
          return header && cell && columnIndex !== phoneIndex
            ? [[normalizedHeaders[columnIndex], cell]]
            : [];
        }),
      );
      return Object.keys(contactValues).length > 0
        ? { phone, values: contactValues }
        : { phone };
    });
  }

  return rows.map((values, index) => {
    const first = values[0]?.trim() || "";
    const second = values[1]?.trim() || "";
    const firstPhone = campaignContactPhone(first);
    const secondPhone = second ? campaignContactPhone(second) : null;
    // Prefer a +number column ("name,number" or "number,note"); otherwise a
    // "name,contact" row carries the SIP user second.
    const fromSecond =
      secondPhone !== null &&
      (secondPhone.startsWith("+") || !firstPhone?.startsWith("+"));
    const phone = fromSecond ? secondPhone : firstPhone;
    if (!phone) {
      throw new Error(`Recipient row ${index + 1} has an invalid phone number.`);
    }
    return fromSecond && first
      ? { phone, values: { contact_name: first } }
      : { phone };
  });
}
