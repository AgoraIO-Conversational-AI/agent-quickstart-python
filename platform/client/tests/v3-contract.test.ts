import { describe, expect, test } from "bun:test";

import { TTS_VOICE_FIELD_PATHS, TTS_VOICE_URLS } from "../src/data/tts-voice-catalogs";
import {
  buildProviderParams,
  providerValuesFromParams,
  withoutFormFields,
} from "../src/components/provider-config-fields";
import {
  agentUpdatePatch,
  aresStage,
  campaignContactPhone,
  campaignContactsFromText,
  credentialFieldName,
  diffAgentPatch,
  isHttpEndpoint,
  llmVendorFromSaved,
  mergePatch,
  requiresOwnKey,
  SPEAK_MAX_BYTES,
  ttsFormParams,
  ttsStage,
  utf8ByteLength,
} from "../src/lib/v3-contract";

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

describe("mergePatch (PATCH /agents/{id})", () => {
  test("resets removed variable booleans to false instead of null", () => {
    const previous = {
      variables: {
        outcome: { type: "str", extract: true, required: true, options: ["a", "b"] },
        dropped: { type: "bool", extract: true },
      },
    };
    const patch = mergePatch(previous, { variables: { outcome: { type: "str" } } });
    expect(patch.variables).toEqual({
      outcome: { type: "str", extract: false, required: false, options: null },
      dropped: null,
    });
  });

  test("sends managed credentials as { mode: managed } without fields", () => {
    const previous = {
      pipeline: {
        mode: "cascaded",
        llm: { vendor: "openai", credential: { mode: "byok", fields: {} } },
      },
    };
    const patch = mergePatch(previous, {
      pipeline: { mode: "cascaded", llm: { vendor: "openai", credential: { mode: "managed" } } },
    });
    expect(patch).toEqual({
      pipeline: { mode: "cascaded", llm: { vendor: "openai", credential: { mode: "managed" } } },
    });
  });

  test("never echoes or clears the read-only TTS model", () => {
    const previous = {
      pipeline: {
        mode: "cascaded",
        tts: { vendor: "minimax", model: "speech-2.8-turbo", params: { voice_setting: { voice_id: "a" } } },
      },
    };
    const patch = mergePatch(previous, {
      pipeline: { mode: "cascaded", tts: { vendor: "minimax", params: { voice_setting: { voice_id: "b" } } } },
    });
    expect((patch.pipeline as { tts: Record<string, unknown> }).tts).toEqual({
      vendor: "minimax",
      params: { voice_setting: { voice_id: "b" } },
    });
  });

  test("replaces the pipeline variant when the mode switches", () => {
    const previous = {
      pipeline: {
        mode: "realtime",
        mllm: { vendor: "openai" },
        turn_detection: { type: "server_vad", threshold: "high" },
        silence_config: { enabled: true, timeout_ms: 5000, action: "speak", content: "Hi?" },
      },
    };
    const next = {
      pipeline: {
        mode: "cascaded",
        llm: { vendor: "openai" },
        tts: { vendor: "minimax" },
        turn_detection: { end_of_speech: { type: "vad", silence_duration_ms: 480 } },
      },
    };
    expect(mergePatch(previous, next)).toEqual(next);
  });

  test("never sends pipeline: null when the agent had no pipeline", () => {
    const patch = mergePatch(
      { agent_name: "a", pipeline: null },
      { agent_name: "b", pipeline: { mode: "cascaded" } },
    );
    expect(patch).toEqual({ agent_name: "b", pipeline: { mode: "cascaded" } });
  });

  test("clears removed nested cascaded fields with null", () => {
    expect(mergePatch(
      { pipeline: { mode: "cascaded", turn_detection: { speech_threshold: 0.5, interruption: { mode: "start_of_speech" } } } },
      { pipeline: { mode: "cascaded", turn_detection: { interruption: { mode: "start_of_speech" } } } },
    )).toEqual({
      pipeline: { mode: "cascaded", turn_detection: { speech_threshold: null, interruption: { mode: "start_of_speech" } } },
    });
  });

  test("diffAgentPatch sends only agent_name on rename and preserves unmanaged tools, mcp_servers, and VAD", () => {
    const baseline = {
      agent_name: "Support",
      instructions: "Be concise.",
      greeting: { mode: "text", text: "Hello" },
      variables: { outcome: { type: "str", extract: true, description: "Outcome" } },
      pipeline: {
        mode: "cascaded",
        asr: { vendor: "ares", language: "en-US", credential: { mode: "managed" } },
        llm: { vendor: "openai", model: "gpt-4o-mini", max_history: 10, credential: { mode: "managed" } },
        tts: { vendor: "minimax", params: { voice_setting: { voice_id: "v", speed: 1 } }, credential: { mode: "managed" } },
      },
    };
    expect(diffAgentPatch(baseline, { ...baseline, agent_name: "Billing Support" })).toEqual({
      agent_name: "Billing Support",
    });
    expect(
      diffAgentPatch(baseline, {
        ...baseline,
        pipeline: { ...baseline.pipeline, llm: { ...baseline.pipeline.llm, model: "gpt-4.1" } },
      }),
    ).toEqual({
      pipeline: { llm: { model: "gpt-4.1" } },
    });
    expect(
      diffAgentPatch(baseline, {
        ...baseline,
        greeting: null,
        variables: { outcome: { type: "str", description: "Outcome" } },
      }),
    ).toEqual({
      greeting: null,
      variables: { outcome: { extract: false } },
    });
  });
});

describe("agentUpdatePatch", () => {
  const byok = { mode: "byok" };
  const managed = { mode: "managed" };
  const saved = (stages: Record<string, unknown>) => ({
    agent_name: "Support",
    pipeline: {
      mode: "cascaded",
      turn_detection: { speech_threshold: 0.4 },
      silence_config: { enabled: false },
      ...stages,
    },
  });
  const form = (stages: Record<string, unknown>) => ({
    agent_name: "Support",
    pipeline: { mode: "cascaded", ...stages },
  });

  test("an unchanged form sends nothing", () => {
    const agent = saved({ llm: { vendor: "openai", tools: [{}], mcp_servers: [{}], credential: managed } });
    const baseline = form({ llm: { vendor: "openai", params: { model: "gpt-4o-mini" }, credential: managed } });
    expect(agentUpdatePatch(agent, baseline, structuredClone(baseline))).toEqual({});
  });

  test("switching from your own key to managed clears the saved endpoint", () => {
    const agent = saved({ tts: { vendor: "minimax", url: "wss://tts.example.com", params: { url: "wss://a.example.com" }, credential: byok } });
    const patch = agentUpdatePatch(
      agent,
      form({ tts: { vendor: "minimax", params: { url: "wss://a.example.com", model: "m" } } }),
      form({ tts: { vendor: "minimax", params: { model: "m" }, credential: managed } }),
    );
    expect(patch).toEqual({
      pipeline: { tts: { params: { url: null }, credential: managed, url: null } },
    });
  });

  test("switching vendors clears the old settings, endpoint and credential names", () => {
    const agent = saved({
      asr: { vendor: "ares", language: "en-US", params: { keywords: ["Agora"] }, credential: managed },
      llm: { vendor: "openai", url: "https://llm.example.com", model: "m", params: { max_tokens: 5 }, tools: [{}], credential: byok },
      tts: { vendor: "openai", model: "read-only", params: { voice: "coral" }, credential: byok },
    });
    const baseline = form({
      asr: { vendor: "ares", language: "en-US", credential: managed },
      llm: { vendor: "openai", params: {} },
      tts: { vendor: "openai", params: { voice: "coral" } },
    });
    const next = form({
      asr: { vendor: "microsoft", language: "en-US", params: { language: "en-US" }, credential: { mode: "byok", fields: { key: "$secrets.a.b" } } },
      llm: { vendor: "openai", params: {} },
      tts: { vendor: "microsoft", params: { voice_name: "v" }, credential: { mode: "byok", fields: { key: "$secrets.a.b" } } },
    });
    expect(agentUpdatePatch(agent, baseline, next)).toEqual({
      pipeline: {
        asr: {
          vendor: "microsoft",
          language: "en-US",
          params: { language: "en-US", keywords: null },
          credential: { mode: "byok", fields: { key: "$secrets.a.b" } },
        },
        tts: {
          vendor: "microsoft",
          params: { voice_name: "v", voice: null },
          credential: { mode: "byok", fields: { api_key: null, key: "$secrets.a.b" } },
        },
      },
    });
    const llm = agentUpdatePatch(
      agent,
      baseline,
      form({ ...next.pipeline, llm: { vendor: "groq", url: "https://groq.example.com", params: { model: "g" } } }),
    ).pipeline as { llm: Record<string, unknown> };
    expect(llm.llm).toEqual({
      vendor: "groq",
      url: "https://groq.example.com",
      model: null,
      params: { model: "g", max_tokens: null },
    });
  });

  test("a stage the agent does not have yet is sent whole", () => {
    const asr = { vendor: "ares", language: "fr-FR", credential: managed };
    expect(
      agentUpdatePatch(saved({}), form({ asr: { ...asr, language: "en-US" } }), form({ asr })),
    ).toEqual({ pipeline: { asr } });
  });

  test("switching a realtime agent replaces the pipeline without nulls", () => {
    const next = form({ llm: { vendor: "openai" }, turn_detection: { end_of_speech: { type: "vad" } } });
    expect(
      agentUpdatePatch(
        { agent_name: "Support", pipeline: { mode: "realtime", mllm: { vendor: "openai" } } },
        { agent_name: "Support", pipeline: { mode: "realtime" } },
        next,
      ),
    ).toEqual({ pipeline: next.pipeline });
  });
});

describe("campaign contacts", () => {
  test("accepts E.164 numbers and non-E.164 SIP usernames", () => {
    expect(campaignContactPhone("+15555550123")).toBe("+15555550123");
    expect(campaignContactPhone(" +1 (555) 555-0123 ")).toBe("+15555550123");
    expect(campaignContactPhone("alice")).toBe("alice");
    expect(campaignContactPhone("ext.1001_front-desk")).toBe("ext.1001_front-desk");
  });

  test("rejects values that are neither, or are too long", () => {
    expect(campaignContactPhone("")).toBeNull();
    expect(campaignContactPhone("+")).toBeNull();
    expect(campaignContactPhone("John Smith")).toBeNull();
    expect(campaignContactPhone("_leading")).toBeNull();
    expect(campaignContactPhone("sip:alice@example.com")).toBeNull();
    expect(campaignContactPhone(`+${"1".repeat(30)}`)).toBeNull();
    expect(campaignContactPhone("a".repeat(31))).toBeNull();
    expect(campaignContactPhone("a".repeat(30))).toBe("a".repeat(30));
  });

  test("parses CSV with a phone_number column and contact values", () => {
    const contacts = campaignContactsFromText(
      "phone_number,Customer_Name\n+1 555 555 0123,Ada\nfront-desk,\n",
    );
    expect(contacts).toEqual([
      { phone: "+15555550123", values: { customer_name: "Ada" } },
      { phone: "front-desk" },
    ]);
  });

  test("parses free-form name,number and number,note rows", () => {
    expect(
      campaignContactsFromText("John Smith,+15555550123\n+15555550124,vip\nAda,alice\nbob"),
    ).toEqual([
      { phone: "+15555550123", values: { contact_name: "John Smith" } },
      { phone: "+15555550124" },
      { phone: "alice", values: { contact_name: "Ada" } },
      { phone: "bob" },
    ]);
  });

  test("reports the failing row", () => {
    expect(() => campaignContactsFromText("phone_number\nnot valid")).toThrow(
      "CSV row 2 has an invalid phone number or SIP username.",
    );
  });
});

describe("Speak text limit", () => {
  test("counts UTF-8 bytes", () => {
    expect(utf8ByteLength("a".repeat(512))).toBe(SPEAK_MAX_BYTES);
    expect(utf8ByteLength("é".repeat(257))).toBe(514);
    expect(utf8ByteLength("👋")).toBe(4);
  });
});

describe("Generic HTTP TTS", () => {
  const stage = {
    vendor: "generic_http",
    url: "https://tts.example.com/v1/audio/speech",
    params: { model: "tts-1", voice: "alloy" },
  };
  const agent = (tts: Record<string, unknown>) => ({ pipeline: { mode: "cascaded", tts } });

  test("sends the endpoint as the stage url and loads it back", () => {
    const form = ttsFormParams(stage);
    expect(form).toEqual({ ...stage.params, url: stage.url });
    expect(ttsStage("generic_http", form)).toEqual(stage);
  });

  test("needs an HTTP endpoint and your own key", () => {
    for (const url of [undefined, "", "wss://tts.example.com", "tts.example.com"]) {
      expect(isHttpEndpoint(url)).toBe(false);
    }
    expect(isHttpEndpoint(stage.url)).toBe(true);
    expect(requiresOwnKey("tts", "generic_http")).toBe(true);
    expect(requiresOwnKey("tts", "minimax")).toBe(false);
    expect(credentialFieldName("tts", "generic_http")).toBe("api_key");
  });

  test("editing sends only the change, and switching away clears the endpoint", () => {
    const saved = agent({ ...stage, credential: { mode: "byok" } });
    const moved = { ...stage, url: "https://new.example.com/speech" };
    expect(agentUpdatePatch(saved, agent(stage), agent(moved))).toEqual({
      pipeline: { tts: { url: moved.url } },
    });
    const minimax = { vendor: "minimax", params: { model: "m" }, credential: { mode: "managed" } };
    expect(agentUpdatePatch(saved, agent(stage), agent(minimax))).toEqual({
      pipeline: { tts: { ...minimax, url: null, params: { model: "m", voice: null } } },
    });
  });

  test("other vendors keep their endpoint in params", () => {
    const params = { base_url: "https://api.openai.com/v1" };
    expect(ttsFormParams({ vendor: "openai", params })).toEqual(params);
    expect(ttsStage("openai", params)).toEqual({ vendor: "openai", params });
  });
});

describe("ARES keywords", () => {
  // The same steps the editor takes with the saved params and the form values.
  const stage = (saved: Record<string, unknown>, keywords: string) =>
    aresStage("en-US", {
      ...withoutFormFields("asr", "ares", saved),
      ...buildProviderParams("asr", "ares", { keywords }, "en-US"),
    });
  const agent = (asr: Record<string, unknown>) => ({ pipeline: { mode: "cascaded", asr } });

  test("are optional and stay Agora managed", () => {
    const managed = { vendor: "ares", language: "en-US", credential: { mode: "managed" } };
    expect(stage({}, "")).toEqual(managed);
    expect(stage({}, " , ")).toEqual(managed);
    expect(stage({}, "Agora, ConvoAI,")).toEqual({
      ...managed,
      params: { keywords: ["Agora", "ConvoAI"] },
    });
  });

  test("load into the form, and clearing the field removes them", () => {
    const saved = { keywords: ["Agora", "ConvoAI"], other: 1 };
    const { keywords } = providerValuesFromParams("asr", "ares", saved);
    expect(keywords).toBe("Agora, ConvoAI");
    const baseline = agent(stage(saved, String(keywords)));
    const loaded = agent({ ...stage(saved, ""), params: saved });
    expect(agentUpdatePatch(loaded, baseline, agent(stage(saved, String(keywords))))).toEqual({});
    expect(agentUpdatePatch(loaded, baseline, agent(stage(saved, "")))).toEqual({
      pipeline: { asr: { params: { keywords: null } } },
    });
    expect(agentUpdatePatch(loaded, baseline, agent(stage(saved, "Agora")))).toEqual({
      pipeline: { asr: { params: { keywords: ["Agora"] } } },
    });
  });
});
