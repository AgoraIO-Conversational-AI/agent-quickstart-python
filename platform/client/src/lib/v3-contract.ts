// Pure helpers for the v3 API request shapes, shared by the Studio UI and tests.

export type ProviderKind = "asr" | "llm" | "tts";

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
