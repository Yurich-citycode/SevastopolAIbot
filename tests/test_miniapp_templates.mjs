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


test("creator application has its own page and privacy contains only privacy controls", () => {
  const creatorStart = source.indexOf("function creatorView()");
  const settingsStart = source.indexOf("function settingsView()");
  const moreStart = source.indexOf("function moreView()");
  assert.ok(settingsStart >= 0 && creatorStart > settingsStart && moreStart > creatorStart);
  const settings = source.slice(settingsStart, creatorStart);
  assert.doesNotMatch(settings, /Заявка автора|creator-apply/);
  assert.match(source, /creator:creatorView/);
  assert.match(source, /data-action="creator-apply"/);
  assert.match(source, /Статус заявки/);
});

test("passport hides internal role keys and activity event codes", () => {
  assert.match(source, /ROLE_LABELS/);
  assert.match(source, /filter\(r=>r\.role!=='user'\)/);
  assert.match(source, /function activityView\(\)/);
  assert.match(source, /activityLabel\(x\.event_type\)/);
  assert.doesNotMatch(source, /XP · не деньги и не токен/);
  assert.doesNotMatch(source, /Actions variables/);
});

test("public Suggest remains separate from member contributions", () => {
  assert.match(source, /https:\/\/yurich-citycode\.github\.io\/YuRichHUB\/suggest\.html/);
  assert.match(source, /function contributionView\(\)/);
  assert.match(source, /История моих предложений/);
  assert.match(source, /contributionTargetOptions\('location'\)/);
});
