import { describe, expect, test } from "bun:test";

import { TTS_VOICE_FIELD_PATHS, TTS_VOICE_URLS } from "../src/data/tts-voice-catalogs";
import { credentialFieldName, llmVendorFromSaved } from "../src/lib/v3-contract";

describe("provider credentials", () => {
  test("uses each vendor's own field name", () => {
    expect(credentialFieldName("asr", "deepgram")).toBe("api_key");
    expect(credentialFieldName("asr", "google")).toBe("adc_credentials_string");
    expect(credentialFieldName("asr", "microsoft")).toBe("key");
    expect(credentialFieldName("asr", "speechmatics")).toBe("key");
    expect(credentialFieldName("llm", "vertexai")).toBe("api_key");
    expect(credentialFieldName("tts", "google")).toBe("credentials");
    for (const vendor of ["elevenlabs", "microsoft", "minimax"]) {
      expect(credentialFieldName("tts", vendor)).toBe("key");
    }
    expect(credentialFieldName("tts", "sarvam")).toBe("api_subscription_key");
    expect(credentialFieldName("tts", "openai")).toBe("api_key");
  });

  test("loads an agent saved with the old Vertex AI vendor name", () => {
    expect(llmVendorFromSaved("google")).toBe("vertexai");
    expect(llmVendorFromSaved("openai")).toBe("openai");
  });

  test("Hume AI is no longer offered", () => {
    expect("humeai" in TTS_VOICE_URLS).toBe(false);
    expect("humeai" in TTS_VOICE_FIELD_PATHS).toBe(false);
  });
});
