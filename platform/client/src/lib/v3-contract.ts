// Pure helpers for the v3 API request shapes, shared by the Studio UI and tests.

export type ProviderKind = "asr" | "llm" | "tts";

export type CampaignContact = {
  phone: string;
  values?: Record<string, string>;
};

// Names inside credential.fields for your own provider key. Vendors that are
// not listed use api_key.
const CREDENTIAL_FIELDS: Record<ProviderKind, Record<string, string>> = {
  asr: { google: "adc_credentials_string", microsoft: "key", speechmatics: "key" },
  llm: {},
  tts: {
    elevenlabs: "key",
    google: "credentials",
    microsoft: "key",
    minimax: "key",
    sarvam: "api_subscription_key",
  },
};

export function credentialFieldName(kind: ProviderKind, vendor: string): string {
  return CREDENTIAL_FIELDS[kind][vendor] || "api_key";
}

// Amazon takes more than one field, so all of its names are listed here.
const AMAZON_CREDENTIAL_FIELDS: Record<ProviderKind, string[]> = {
  asr: ["access_key_id", "secret_access_key"],
  llm: ["api_key", "access_key", "secret_key"],
  tts: ["aws_access_key_id", "aws_secret_access_key"],
};

function credentialFieldNames(kind: ProviderKind, vendor: string): string[] {
  return vendor === "amazon"
    ? AMAZON_CREDENTIAL_FIELDS[kind]
    : [credentialFieldName(kind, vendor)];
}

// Vendors that never work with Agora-managed credentials.
export function requiresOwnKey(kind: ProviderKind, vendor: string): boolean {
  return kind === "tts" && vendor === "generic_http";
}

// Agents saved before the Vertex AI vendor was renamed use "google".
export function llmVendorFromSaved(vendor: string): string {
  return vendor === "google" ? "vertexai" : vendor;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// `pipeline.tts.model` is only returned in responses, so an update must never
// send or clear it.
const READ_ONLY_PATCH_PATHS = new Set(["pipeline.tts.model"]);
// These variable settings are reset with false, their default, instead of null.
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

const PIPELINE_STAGES = new Set(["asr", "llm", "tts"]);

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

// Compares the form as it was loaded with the form as edited, and returns a JSON
// merge patch of the differences. Settings the form does not show (tools, MCP
// servers, turn detection and so on) are in neither, so they are left alone.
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

// The merge patch for a saved agent. `saved` is the agent the API returned,
// `baseline` is the form built from it, and `next` is the edited form.
export function agentUpdatePatch(
  saved: Record<string, unknown>,
  baseline: Record<string, unknown>,
  next: Record<string, unknown>,
): Record<string, unknown> {
  const patch = diffAgentPatch(baseline, next);
  if (
    !isRecord(saved.pipeline) ||
    !isRecord(baseline.pipeline) ||
    !isRecord(next.pipeline) ||
    !isRecord(patch.pipeline) ||
    baseline.pipeline.mode !== next.pipeline.mode
  ) {
    return patch;
  }
  for (const kind of ["asr", "llm", "tts"] as const) {
    const change = patch.pipeline[kind];
    const nextStage = next.pipeline[kind];
    const savedStage = saved.pipeline[kind];
    const baselineStage = baseline.pipeline[kind];
    if (!isRecord(change) || !isRecord(nextStage)) continue;
    if (!isRecord(savedStage)) {
      // The agent has no such stage yet, so a partial change is not enough.
      patch.pipeline[kind] = nextStage;
      continue;
    }
    let stage = change;
    if (isRecord(baselineStage) && baselineStage.vendor !== nextStage.vendor) {
      // Settings of the previous vendor must not reach the new one.
      const { url, model, params } = savedStage;
      stage = mergePatch({ url, model, params }, change, ["pipeline", kind]);
      patch.pipeline[kind] = stage;
    }
    if (!isRecord(stage.credential)) continue;
    if (stage.credential.mode === "managed") {
      // A custom endpoint is only allowed with your own provider key.
      if (typeof savedStage.url === "string") stage.url = null;
    } else if (isRecord(savedStage.credential) && savedStage.credential.mode === "byok") {
      // Saved field names are not returned. Clear the previous vendor's names.
      const previous = credentialFieldNames(kind, String(savedStage.vendor ?? ""));
      stage.credential = {
        ...stage.credential,
        fields: {
          ...Object.fromEntries(previous.map((name) => [name, null])),
          ...(isRecord(stage.credential.fields) ? stage.credential.fields : {}),
        },
      };
    }
  }
  return patch;
}

function parseCsvRows(value: string): string[][] {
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

// A campaign contact is a +number or a SIP username, at most 30 characters.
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
        throw new Error(`CSV row ${index + 2} has an invalid phone number or SIP username.`);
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
      throw new Error(`Recipient row ${index + 1} has an invalid phone number or SIP username.`);
    }
    return fromSecond && first
      ? { phone, values: { contact_name: first } }
      : { phone };
  });
}

// The Speak limit is counted in UTF-8 bytes, not characters.
export const SPEAK_MAX_BYTES = 512;

export function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

// Generic HTTP TTS keeps its endpoint in the stage url. The form edits it next
// to the params, so these two functions move it in and out.
export function ttsFormParams(stage: Record<string, unknown>): Record<string, unknown> {
  const params = isRecord(stage.params) ? stage.params : {};
  return stage.vendor === "generic_http" && typeof stage.url === "string"
    ? { ...params, url: stage.url }
    : params;
}

export function ttsStage(
  vendor: string,
  formParams: Record<string, unknown>,
): Record<string, unknown> {
  if (vendor !== "generic_http") return { vendor, params: formParams };
  const { url, ...params } = formParams;
  return { vendor, ...(url ? { url } : {}), params };
}

export function isHttpEndpoint(url: unknown): boolean {
  return typeof url === "string" && /^https?:\/\/[^/]/i.test(url);
}

export const ARES_MAX_KEYWORDS = 128;

// ARES always uses Agora-managed credentials. Its optional keywords go in params.
export function aresStage(
  language: string,
  params: Record<string, unknown>,
): Record<string, unknown> {
  return {
    vendor: "ares",
    language,
    credential: { mode: "managed" },
    ...(Object.keys(params).length > 0 ? { params } : {}),
  };
}
