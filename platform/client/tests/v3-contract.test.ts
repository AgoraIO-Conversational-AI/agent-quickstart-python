import { describe, expect, test } from "bun:test";

import {
  campaignContactPhone,
  campaignContactsFromText,
  diffAgentPatch,
  mergePatch,
  sessionMatchesAgent,
} from "../src/lib/v3-contract";
import {
  sessionIsFinal,
  sessionStatus,
} from "../src/components/v3-api";
import { TTS_VOICE_FIELD_PATHS, TTS_VOICE_URLS } from "../src/data/tts-voice-catalogs";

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

describe("sessionMatchesAgent", () => {
  test("never misattributes ephemeral sessions (agent_id: null) to same-name saved agents", () => {
    expect(sessionMatchesAgent({ agent_id: "a1", agent_name: "Old Name" }, "a1", "Support")).toBe(true);
    expect(sessionMatchesAgent({ agent_id: "a2", agent_name: "Support" }, "a1", "Support")).toBe(false);
    expect(sessionMatchesAgent({ agent_id: null, agent_name: "Support" }, "a1", "Support")).toBe(false);
    expect(sessionMatchesAgent({ agent_name: "Support" }, "a1", "Support")).toBe(true);
  });
});

describe("campaign contacts (GA CampaignContact.phone)", () => {
  test("accepts E.164 numbers and non-E.164 SIP users", () => {
    expect(campaignContactPhone("+15555550123")).toBe("+15555550123");
    expect(campaignContactPhone(" +1 (555) 555-0123 ")).toBe("+15555550123");
    expect(campaignContactPhone("alice")).toBe("alice");
    expect(campaignContactPhone("ext.1001_front-desk")).toBe("ext.1001_front-desk");
  });

  test("rejects values outside the GA pattern or 30-character cap", () => {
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
      "CSV row 2 has an invalid phone_number.",
    );
  });
});

describe("GA session status", () => {
  test("treats lowercase and legacy uppercase terminal statuses as final", () => {
    for (const status of ["stopped", "failed", "STOPPED", "FAILED"]) {
      expect(sessionIsFinal(status)).toBe(true);
    }
    for (const status of ["idle", "starting", "running", "stopping", undefined, null]) {
      expect(sessionIsFinal(status)).toBe(false);
    }
    expect(sessionStatus("RUNNING")).toBe("running");
  });
});

describe("retired TTS vendors", () => {
  test("humeai is no longer offered", () => {
    expect("humeai" in TTS_VOICE_URLS).toBe(false);
    expect("humeai" in TTS_VOICE_FIELD_PATHS).toBe(false);
  });
});
