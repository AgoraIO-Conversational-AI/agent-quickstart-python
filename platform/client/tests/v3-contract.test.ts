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
  checkTtsStage,
  credentialFieldName,
  diffAgentPatch,
  llmVendorFromSaved,
  requiresOwnKey,
  SPEAK_MAX_BYTES,
  ttsFormParams,
  ttsStage,
  utf8ByteLength,
  withoutEndpoints,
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

describe("agent updates", () => {
  type Body = Record<string, any>;
  const same = (actual: unknown, expected: unknown) => expect(actual).toEqual(expected);

  const speechDefaults = {
    turn_detection: { start_of_speech: { type: "vad", prefix_padding_ms: 800 } },
    silence_config: { enabled: true, action: "think", content: "still there?", timeout_ms: 10000 },
  };
  const managed = { mode: "managed" };
  const ownKey = (field: string, reference = "$secrets.providers.key") => ({
    mode: "byok",
    fields: { [field]: reference },
  });
  // The form body for a saved agent: no tools, MCP servers, turn detection or other hidden settings.
  const form = (stages: Body = {}): Body => ({
    agent_name: "Support",
    instructions: "Be concise.",
    greeting: { mode: "text", text: "Hello" },
    variables: { outcome: { type: "str", extract: true, required: true, description: "Outcome" } },
    pipeline: {
      mode: "cascaded",
      asr: { vendor: "ares", language: "en-US", credential: managed },
      llm: { vendor: "openai", params: { model: "gpt-4o-mini" }, max_history: 10, credential: managed },
      tts: { vendor: "minimax", params: { voice_setting: { voice_id: "v", speed: 1 } }, credential: managed },
      ...stages,
    },
  });
  const savedAgent = (stages: Body = {}): Body => {
    const body = form(stages);
    return {
      ...body,
      messages: [{ role: "user", content: "Hi" }],
      pipeline: {
        ...body.pipeline,
        llm: { tools: [{ name: "lookup" }], mcp_servers: [{ name: "crm" }], ...body.pipeline.llm },
        tts: { model: "speech-2.8-turbo", ...body.pipeline.tts },
        turn_detection: { speech_threshold: 0.7 },
      },
    };
  };
  const update = (saved: Body, baseline: Body, next: Body): Body => agentUpdatePatch({ saved, baseline, next, speechDefaults });
  const without = (stage: Body, ...keys: string[]): Body =>
    Object.fromEntries(Object.entries(stage).filter(([key]) => !keys.includes(key)));
  const keep = (stage: Body) => without(stage, "credential");

  test("an update holds only what changed", () => {
    const saved = savedAgent();
    same(update(saved, form(), form()), {});
    same(update(saved, form(), { ...form(), agent_name: "Billing" }), { agent_name: "Billing" });
    const llm = { ...form().pipeline.llm, params: { model: "gpt-4.1" } };
    same(update(saved, form(), form({ llm })), {
      pipeline: { llm: { params: { model: "gpt-4.1" } } },
    });
    const tts = { ...form().pipeline.tts, params: { voice_setting: { voice_id: "w", speed: 1 } } };
    same(update(saved, form(), form({ tts })), {
      pipeline: { tts: { params: { voice_setting: { voice_id: "w" } } } },
    });
    // A null pipeline is rejected by the API, so it is left out.
    same(update(saved, form(), { ...form(), pipeline: null }), {});
  });

  test("removed values become null and variable flags become false", () => {
    same(
      diffAgentPatch(form(), { ...form(), greeting: null, variables: { outcome: { type: "str", description: "Outcome" } } }),
      { greeting: null, variables: { outcome: { extract: false, required: false } } },
    );
    same(diffAgentPatch(form(), { ...form(), variables: {} }), { variables: { outcome: null } });
    // `credential` is only special on a pipeline stage.
    same(diffAgentPatch({ variables: { credential: { type: "str" } } }, { variables: {} }), {
      variables: { credential: null },
    });
  });

  test("a kept own key is never sent or cleared, and a new one is sent whole", () => {
    const stage = { vendor: "deepgram", language: "en-US", params: {} };
    const saved = savedAgent({ asr: { ...stage, credential: { mode: "byok" } } });
    const baseline = form({ asr: stage });
    same(update(saved, baseline, { ...baseline, agent_name: "B" }), { agent_name: "B" });
    same(update(saved, baseline, form({ asr: { ...stage, credential: ownKey("api_key") } })), {
      pipeline: { asr: { credential: ownKey("api_key") } },
    });
  });

  test("switching to managed credentials clears the saved endpoint", () => {
    const url = "https://llm.example.com/v1";
    const llm = { ...form().pipeline.llm, url, credential: { mode: "byok" } };
    const patch = update(savedAgent({ llm }), form({ llm: keep(llm) }), form());
    same(patch, { pipeline: { llm: { url: null, credential: managed } } });

    // The TTS form does not show the stage URL, but it still has to go.
    const tts = { ...form().pipeline.tts, url, params: { base_url: url, voice: "a" }, credential: { mode: "byok" } };
    const shown = without(tts, "credential", "url");
    same(
      update(savedAgent({ tts }), form({ tts: shown }), form({ tts: { ...withoutEndpoints(shown), credential: managed } })),
      { pipeline: { tts: { url: null, params: { base_url: null }, credential: managed } } },
    );
    same(withoutEndpoints({ vendor: "x", url, params: { url, uri: url, ws_url: url, base_url: url, model: "m" } }), {
      vendor: "x",
      params: { model: "m" },
    });
  });

  test("changing the vendor clears the old provider's settings but keeps tools", () => {
    const llm = {
      vendor: "openai",
      url: "https://api.openai.com/v1/chat/completions",
      model: "gpt-4o-mini",
      params: { model: "gpt-4o-mini", reasoning_effort: "low" },
      credential: { mode: "byok" },
    };
    const next = { vendor: "gemini", style: "gemini", url: "https://g.example.com", params: { model: "g" }, credential: ownKey("api_key") };
    const shown = without(llm, "credential", "model");
    const patch = update(savedAgent({ llm }), form({ llm: { ...shown, params: { model: "gpt-4o-mini" } } }), form({ llm: next }));
    same(patch.pipeline.llm, {
      vendor: "gemini",
      style: "gemini",
      url: "https://g.example.com",
      model: null,
      params: { model: "g", reasoning_effort: null },
      headers: null,
      credential: ownKey("api_key"),
    });

    const tts = { vendor: "elevenlabs", params: { voice_id: "a" }, credential: { mode: "byok" } };
    const openai = { vendor: "openai", params: { voice: "coral" }, credential: ownKey("api_key") };
    same(update(savedAgent({ tts }), form({ tts: keep(tts) }), form({ tts: openai })).pipeline.tts, {
      vendor: "openai",
      params: { voice: "coral", voice_id: null },
      headers: null,
      // The API rejects null credential fields, so only the new one is sent.
      credential: ownKey("api_key"),
    });
  });

  test("choosing a key again sends only the new field", () => {
    const tts = { ...form().pipeline.tts, credential: { mode: "byok" } };
    const patch = update(savedAgent({ tts }), form({ tts: keep(tts) }), form({ tts: { ...tts, credential: ownKey("key") } }));
    same(patch.pipeline.tts.credential, ownKey("key"));
  });

  test("an edited LLM saved as `google` moves to `vertexai`", () => {
    const llm = { vendor: "google", style: "gemini", url: "https://v.example.com", params: { model: "a" }, credential: { mode: "byok" } };
    const shown = { ...keep(llm), vendor: "vertexai" };
    const saved = savedAgent({ llm });
    same(update(saved, form({ llm: shown }), form({ llm: shown })), {});
    same(update(saved, form({ llm: shown }), form({ llm: { ...shown, params: { model: "b" } } })), {
      pipeline: { llm: { vendor: "vertexai", params: { model: "b" } } },
    });
  });

  test("a realtime agent switches to cascaded only when its pipeline is edited", () => {
    const saved = {
      ...form(),
      pipeline: {
        mode: "realtime",
        mllm: { vendor: "openai", credential: { mode: "byok" } },
        turn_detection: { type: "server_vad", threshold: 0.5 },
        avatar: { vendor: "anam" },
      },
    };
    same(update(saved, form(), { ...form(), agent_name: "B" }), { agent_name: "B" });
    const next = form({ llm: { ...form().pipeline.llm, max_history: 20 } });
    same(update(saved, form(), next), { pipeline: { ...next.pipeline, ...speechDefaults } });
    const silent = { ...saved, pipeline: { ...saved.pipeline, silence_config: { enabled: false } } };
    same("silence_config" in update(silent, form(), next).pipeline, false);
  });

  test("Generic HTTP TTS sends its endpoint as the stage URL and needs an own key", () => {
    const url = "https://tts.example.com/v1/audio/speech";
    const values = { url, model: "tts-1", voice: "alloy", response_format: "pcm", sample_rate: 24000 };
    const { url: _url, ...params } = values;
    const stage = ttsStage("generic_http", values);
    same(stage, { vendor: "generic_http", url: _url, params });
    same(ttsFormParams(stage), values); // loading gives the form its values back
    const minimax = { vendor: "minimax", params: { url } };
    same(ttsStage("minimax", { url }), minimax);
    same(ttsFormParams({ ...minimax, url: "https://other.example.com" }), { url });

    checkTtsStage({ ...stage, credential: ownKey("api_key") });
    checkTtsStage(stage); // a kept saved key is not repeated
    expect(() => checkTtsStage({ ...stage, credential: managed })).toThrow(/stored secret/);
    for (const bad of [undefined, "http://tts.example.com"]) {
      expect(() => checkTtsStage({ ...stage, url: bad })).toThrow(/HTTPS endpoint/);
    }

    // Edit the endpoint, then switch away.
    const saved = savedAgent({ tts: { ...stage, credential: { mode: "byok" } } });
    const baseline = form({ tts: stage });
    same(update(saved, baseline, form({ tts: { ...stage, url: `${url}/v2` } })), {
      pipeline: { tts: { url: `${url}/v2` } },
    });
    const openai = { vendor: "openai", params: { voice: "coral" }, credential: ownKey("api_key") };
    same(update(saved, baseline, form({ tts: openai })).pipeline.tts, {
      ...openai,
      params: { voice: "coral", model: null, response_format: null, sample_rate: null },
      url: null,
      headers: null,
    });
  });

  test("a stage the agent does not have yet is sent whole", () => {
    const { asr, ...rest } = savedAgent().pipeline;
    const next = { ...asr, language: "fr-FR" };
    same(update({ ...savedAgent(), pipeline: rest }, form(), form({ asr: next })), { pipeline: { asr: next } });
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

describe("Generic HTTP TTS fields", () => {
  test("need only the URL and default to 24000 Hz", () => {
    const values = providerValuesFromParams("tts", "generic_http", { url: "https://tts.example.com" });
    expect(buildProviderParams("tts", "generic_http", values)).toEqual({
      url: "https://tts.example.com",
      sample_rate: 24000,
      response_format: "pcm",
    });
    expect(requiresOwnKey("tts", "generic_http")).toBe(true);
    expect(requiresOwnKey("tts", "minimax")).toBe(false);
    expect(credentialFieldName("tts", "generic_http")).toBe("api_key");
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
    const managed = { vendor: "ares", language: "en-US", params: {}, credential: { mode: "managed" } };
    expect(stage({}, "")).toEqual(managed);
    expect(stage({}, " , ")).toEqual(managed);
    expect(stage({}, "Agora, ConvoAI,")).toEqual({
      ...managed,
      params: { keywords: ["Agora", "ConvoAI"] },
    });
  });

  test("clearing the only saved setting removes the keywords, not the whole params", () => {
    const saved = agent(stage({}, "Agora"));
    const next = agent(stage({}, ""));
    expect(agentUpdatePatch({ saved, baseline: saved, next, speechDefaults: {} })).toEqual({
      pipeline: { asr: { params: { keywords: null } } },
    });
  });

  test("load into the form, and clearing the field removes them", () => {
    const saved = { keywords: ["Agora", "ConvoAI"], other: 1 };
    const { keywords } = providerValuesFromParams("asr", "ares", saved);
    expect(keywords).toBe("Agora, ConvoAI");
    const baseline = agent(stage(saved, String(keywords)));
    const loaded = agent({ ...stage(saved, ""), params: saved });
    const patch = (next: Record<string, unknown>) =>
      agentUpdatePatch({ saved: loaded, baseline, next, speechDefaults: {} });
    expect(patch(agent(stage(saved, String(keywords))))).toEqual({});
    expect(patch(agent(stage(saved, "")))).toEqual({
      pipeline: { asr: { params: { keywords: null } } },
    });
    expect(patch(agent(stage(saved, "Agora")))).toEqual({
      pipeline: { asr: { params: { keywords: ["Agora"] } } },
    });
  });
});
