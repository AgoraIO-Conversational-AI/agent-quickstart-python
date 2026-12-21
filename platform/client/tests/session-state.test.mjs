import assert from "node:assert/strict";
import test from "node:test";

import {
  canSpeak,
  failureText,
  sessionCanStop,
  sessionIsFinal,
  sessionMatchesAgent,
  utf8ByteLength,
} from "../src/components/session-state.mjs";

test("sessions match by agent ID, and by name only when the ID is absent", () => {
  for (const status of ["stopped", "failed", "STOPPED", "FAILED"]) assert.ok(sessionIsFinal(status));
  for (const status of ["running", "stopping", undefined]) assert.equal(sessionIsFinal(status), false);
  const matches = (session) => sessionMatchesAgent(session, "a", "Support");
  assert.ok(matches({ agent_id: "a", agent_name: "Before rename" }));
  assert.ok(matches({ labels: { agent_id: "a" } }));
  assert.ok(matches({ agent_name: "Support" }));
  assert.equal(matches({ agent_id: "b", agent_name: "Support" }), false);
  assert.equal(matches({ agent_id: null, agent_name: "Support" }), false);
});

test("a session can end only while it is live, and failures are explained", () => {
  for (const status of ["idle", "starting", "running", "RUNNING"]) assert.ok(sessionCanStop(status), status);
  for (const status of ["stopping", "STOPPING", "stopped", "failed", undefined]) {
    assert.equal(sessionCanStop(status), false, String(status));
  }
  assert.equal(failureText({ code: "runtime_error", provider: "openai", message: "Bad key" }), "runtime_error (openai): Bad key");
  assert.equal(failureText({ code: "runtime_error", message: "Failed" }), "runtime_error: Failed");
  assert.equal(failureText(null), "");
});

test("the Speak limit counts UTF-8 bytes", () => {
  assert.equal(utf8ByteLength("é"), 2);
  assert.ok(canSpeak("é".repeat(256)));
  assert.equal(canSpeak("é".repeat(257)), false);
  assert.equal(canSpeak("  "), false);
});
