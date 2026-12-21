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

// Agents saved before the Vertex AI vendor was renamed use "google".
export function llmVendorFromSaved(vendor: string): string {
  return vendor === "google" ? "vertexai" : vendor;
}
