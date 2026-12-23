import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("../miniapp/app/live.js", import.meta.url), "utf8");
const start = source.indexOf("function workspaceView()");
const end = source.indexOf("function adminView()", start);
assert.ok(start >= 0 && end > start, "workspace and admin views must exist");
const workspace = source.slice(start, end);

test("organizer workspace uses real template interpolation", () => {
  assert.match(workspace, /\$\{canOrganize\?`/);
  assert.match(workspace, /\$\{events\.map\(x=>/);
  assert.match(workspace, /data-action="event-registration-decision"/);
  assert.match(workspace, /data-action="event-manual-attendance"/);
  assert.match(workspace, /data-action="event-no-show"/);
  assert.doesNotMatch(workspace, /\\+\$\{/);
  assert.doesNotMatch(workspace, /\\+`/);
});

test("venue and member-pass controls remain wired", () => {
  assert.match(workspace, /data-action="create-venue"/);
  assert.match(workspace, /data-action="create-branch"/);
  assert.match(workspace, /data-action="create-privilege"/);
  assert.match(workspace, /data-action="scan-member-pass"/);
  assert.match(workspace, /data-action="redeem-privilege"/);
});
