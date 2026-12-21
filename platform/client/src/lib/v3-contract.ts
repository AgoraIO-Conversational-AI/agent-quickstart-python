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

const ENDPOINT_PARAMS = ["url", "base_url", "ws_url", "uri"];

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

const asRecord = (value: unknown): Record<string, unknown> => (isRecord(value) ? value : {});

function deepEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, index) => deepEqual(item, b[index]));
  }
  if (!isRecord(a) || !isRecord(b)) return false;
  const keys = Object.keys(a);
  return (
    keys.length === Object.keys(b).length &&
    keys.every((key) => key in b && deepEqual(a[key], b[key]))
  );
}

// Agora-managed credentials always use Agora's own endpoint, so drop any custom one.
export function withoutEndpoints(stage: Record<string, unknown>): Record<string, unknown> {
  const result = { ...stage };
  delete result.url;
  if (isRecord(result.params)) {
    const params = { ...result.params };
    for (const key of ENDPOINT_PARAMS) delete params[key];
    result.params = params;
  }
  return result;
}

// JSON merge patch from one form snapshot to another: changed keys only, null for
// removed keys. A credential is sent whole and never cleared, because its saved
// values cannot be read back.
export function diffAgentPatch(
  old: Record<string, unknown>,
  next: Record<string, unknown>,
  path: string[] = [],
): Record<string, unknown> {
  const inStage = path.length === 2 && path[0] === "pipeline";
  const inVariable = path.length === 2 && path[0] === "variables";
  const patch: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(next)) {
    const previous = old[key];
    if (isRecord(previous) && isRecord(value) && !(inStage && key === "credential")) {
      const nested = diffAgentPatch(previous, value, [...path, key]);
      if (Object.keys(nested).length > 0) patch[key] = nested;
    } else if (!(key in old) || !deepEqual(previous, value)) {
      patch[key] = value;
    }
  }
  for (const [key, value] of Object.entries(old)) {
    if (key in next || value === null || value === undefined) continue;
    if (inStage && key === "credential") continue;
    // A variable's flags are booleans that default to false.
    patch[key] = inVariable && (key === "extract" || key === "required") ? false : null;
  }
  return patch;
}

// Clears what the form cannot see but the edit makes invalid: the old provider's
// settings after a vendor change, and a custom endpoint after a switch to managed
// credentials. The API rejects null inside credential.fields, so none is sent.
function finishStagePatch(
  stage: ProviderKind,
  patch: Record<string, unknown>,
  saved: Record<string, unknown>,
  next: Record<string, unknown>,
): Record<string, unknown> {
  const rawVendor = typeof saved.vendor === "string" ? saved.vendor : "";
  const savedVendor = stage === "llm" ? llmVendorFromSaved(rawVendor) : rawVendor;
  const result = { ...patch };
  if (rawVendor !== savedVendor) result.vendor = next.vendor;

  if (savedVendor && savedVendor !== next.vendor) {
    const params = diffAgentPatch(asRecord(saved.params), asRecord(next.params));
    if (Object.keys(params).length > 0) result.params = params;
    else delete result.params;
    if (saved.url != null && !("url" in next)) result.url = null;
    // The TTS stage's own model is read-only, so it is never sent.
    if (stage !== "tts" && saved.model != null && !("model" in next)) result.model = null;
    // Saved headers are never returned. Clear them so they don't reach the new provider.
    if (stage !== "asr" && !("headers" in next)) result.headers = null;
  }

  if (asRecord(next.credential).mode === "managed") {
    if (saved.url != null) result.url = null;
    const savedParams = asRecord(saved.params);
    const endpoints = ENDPOINT_PARAMS.filter((key) => savedParams[key] != null);
    if (endpoints.length > 0) {
      result.params = {
        ...asRecord(result.params),
        ...Object.fromEntries(endpoints.map((key) => [key, null])),
      };
    }
  }
  return result;
}

// The PATCH body for a saved agent. It holds only what the user changed, so
// settings the form does not show (tools, MCP servers, turn detection and so on)
// keep their saved values. `baseline` is the form right after loading `saved`, and
// `next` is the form now. `speechDefaults` is used only when the pipeline changes
// to cascaded, because turn detection has a different shape in each mode.
export function agentUpdatePatch({
  saved,
  baseline,
  next,
  speechDefaults,
}: {
  saved: Record<string, unknown>;
  baseline: Record<string, unknown>;
  next: Record<string, unknown>;
  speechDefaults: Record<string, unknown>;
}): Record<string, unknown> {
  const patch = diffAgentPatch(baseline, next);
  // The API rejects a null pipeline. Leaving it out keeps the saved one.
  if (!isRecord(patch.pipeline)) {
    delete patch.pipeline;
    return patch;
  }

  const savedPipeline = asRecord(saved.pipeline);
  const nextPipeline = asRecord(next.pipeline);
  if (savedPipeline.mode !== nextPipeline.mode) {
    // The API drops the old mode's stages itself, so send the new pipeline whole.
    const pipeline: Record<string, unknown> = { ...speechDefaults, ...nextPipeline };
    if (savedPipeline.silence_config != null) delete pipeline.silence_config;
    return { ...patch, pipeline };
  }

  const pipeline: Record<string, unknown> = { ...patch.pipeline };
  for (const stage of ["asr", "llm", "tts"] as const) {
    const changes = pipeline[stage];
    if (!isRecord(changes)) continue;
    // Without a saved stage, a partial change is not enough.
    pipeline[stage] = isRecord(savedPipeline[stage])
      ? finishStagePatch(stage, changes, savedPipeline[stage], asRecord(nextPipeline[stage]))
      : nextPipeline[stage];
  }
  return { ...patch, pipeline };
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

// Generic HTTP TTS runs on the user's own server, so Agora has no key for it.
export function checkTtsStage(stage: Record<string, unknown>): void {
  if (stage.vendor !== "generic_http") return;
  if (asRecord(stage.credential).mode === "managed") {
    throw new Error("Generic HTTP TTS needs a stored secret, not Agora managed credentials.");
  }
  if (typeof stage.url !== "string" || !stage.url.startsWith("https://")) {
    throw new Error("Generic HTTP TTS requires an HTTPS endpoint.");
  }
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
