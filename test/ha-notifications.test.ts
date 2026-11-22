import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import { env } from "../src/env.js";
import { sendHaNotification } from "../src/ha-notifications.js";

// fetch is replaced, so nothing here reaches a real HA
let posted: { url: string; body: any }[];

beforeEach(() => {
  posted = [];
  env.HA_TOKEN = "test";
  env.HA_BASE_URL = "http://127.0.0.1:1";
  env.HA_NOTIFY_SERVICE = "mobile_app_robins_oneplus_13";

  mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    posted.push({ url, body: JSON.parse(init.body as string) });
    return new Response("[]", { status: 200 });
  });
});

afterEach(() => mock.restoreAll());

test("an alert goes to the phone's Reminders channel, to be delivered at once", async () => {
  assert.equal(await sendHaNotification("HA is down"), true);

  assert.deepEqual(posted, [{
    url: "http://127.0.0.1:1/api/services/notify/mobile_app_robins_oneplus_13",
    body: {
      message: "HA is down",
      data: { channel: "Reminders", importance: "high", priority: "high", ttl: 0 }
    }
  }]);
});
