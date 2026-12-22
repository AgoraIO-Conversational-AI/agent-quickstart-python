import { expect, test } from "bun:test";

import {
  buildProviderParams,
  defaultProviderValues,
  providerValuesFromParams,
  withManagedModel,
} from "../src/components/provider-config-fields";

test("Generic HTTP TTS needs only its URL and defaults to 24000 Hz", () => {
  const values = providerValuesFromParams("tts", "generic_http", { url: "https://tts.example.com" });
  expect(buildProviderParams("tts", "generic_http", values)).toEqual({
    url: "https://tts.example.com",
    sample_rate: 24000,
    response_format: "pcm",
  });
});

test("providers start with the settings the API requires", () => {
  expect(defaultProviderValues("tts", "sarvam")).toMatchObject({ model: "bulbul:v3", speaker: "shubh" });
  expect(defaultProviderValues("asr", "amazon")).toMatchObject({ region: "us-east-1" });
  expect(defaultProviderValues("tts", "amazon")).toMatchObject({ region_name: "us-east-1" });
});

test("an emptied field is removed and settings without a field are kept", () => {
  const saved = { keywords: ["Agora"], other: 1 };
  expect(buildProviderParams("asr", "ares", { keywords: "" }, "en-US", saved)).toEqual({ other: 1 });
  expect(buildProviderParams("asr", "ares", { keywords: "Agora, ConvoAI," }, "en-US", saved)).toEqual({
    keywords: ["Agora", "ConvoAI"],
    other: 1,
  });
});

test("Agora managed credentials switch to a model they allow", () => {
  expect(withManagedModel("tts", "openai", { model: "gpt-4o-mini-tts" }).model).toBe("tts-1");
  expect(withManagedModel("tts", "openai", { model: "tts-1" }).model).toBe("tts-1");
});
