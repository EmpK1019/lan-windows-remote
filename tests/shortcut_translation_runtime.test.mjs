import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const html = readFileSync(new URL("../web/index.html", import.meta.url), "utf8");
function excerpt(start, end) {
  const from = html.indexOf(start);
  const to = html.indexOf(end, from);
  assert.ok(from !== -1 && to > from);
  return html.slice(from, to);
}
const source = [
  excerpt("    function isMac(", "    function platformIcon("),
  excerpt("    function crossPlatformSession(", "    function applyShortcutPreference("),
  excerpt("    const printableShortcutCode", "    function releaseRemoteKeys(")
].join("\n");

function keyboard(local, target, enabled) {
  const events = [];
  const state = {
    settings: {platform: local, translate_shortcuts: enabled},
    session: {device: {os: target}}, shortcutModifiers: new Map(), remotePressedKeys: new Map()
  };
  const context = vm.createContext({state, sendInput: e => events.push(e)});
  new vm.Script(source).runInContext(context);
  return {
    key(key, code, down, flags = {}) {context.forwardDesktopKey({key, code, ...flags}, down);},
    releaseModifiers() { context.releaseShortcutModifiers(); },
    codes() {return events.map(e => (e.type === "key_down" ? "+" : "-") + e.code);}
  };
}

for (const local of ["macOS", "Windows"]) {
  const mac = local === "macOS";
  const sourceKey = mac ? "Meta" : "Control";
  const oppositeKey = mac ? "Control" : "Meta";
  const flags = mac ? {metaKey: true} : {ctrlKey: true};
  for (const peer of ["Windows", "macOS"]) {
    for (const translate of [true, false]) {
      for (const explicit of [true, false]) {
        for (const code of ["KeyC", "KeyV", "KeyZ", "KeyL", "Digit2", "BracketLeft", "Equal"]) {
          const kb = keyboard(local, peer, translate);
          if (explicit) kb.key(sourceKey, sourceKey + "Left", true, flags);
          kb.key("c", code, true, flags);
          kb.key("c", code, false, flags);
          if (explicit) kb.key(sourceKey, sourceKey + "Left", false);
          const expected = (translate && peer !== local ? oppositeKey : sourceKey) + "Left";
          assert.deepEqual(kb.codes(), ["+" + expected, "+" + code, "-" + code, "-" + expected]);
        }
      }
    }
  }
  const peer = mac ? "Windows" : "macOS";
  const tab = keyboard(local, peer, true);
  tab.key(sourceKey, sourceKey + "Right", true, flags);
  tab.key("Tab", "Tab", true, flags);
  tab.key("Tab", "Tab", false, flags);
  tab.key(sourceKey, sourceKey + "Right", false);
  assert.deepEqual(tab.codes(), ["+" + sourceKey + "Right", "+Tab", "-Tab", "-" + sourceKey + "Right"]);

  const blur = keyboard(local, peer, true);
  blur.key(sourceKey, sourceKey + "Left", true, flags);
  blur.releaseModifiers();
  assert.deepEqual(blur.codes(), [], "losing focus must discard a pending modifier without tapping it");

  const drag = keyboard(local, peer, true);
  drag.key(sourceKey, sourceKey + "Left", true, flags);
  drag.key("Alt", "AltLeft", true, {...flags, altKey: true});
  drag.key("c", "KeyC", true, {...flags, altKey: true});
  assert.deepEqual(drag.codes(), ["+" + sourceKey + "Left", "+AltLeft", "+KeyC"]);
}

const implicitShift = keyboard("macOS", "Windows", true);
implicitShift.key("Z", "KeyZ", true, {metaKey: true, shiftKey: true});
implicitShift.key("Z", "KeyZ", false);
assert.deepEqual(implicitShift.codes(), ["+ShiftLeft", "+ControlLeft", "+KeyZ", "-KeyZ", "-ShiftLeft", "-ControlLeft"]);

const missingUp = keyboard("macOS", "Windows", true);
missingUp.key("Meta", "MetaLeft", true, {metaKey: true});
missingUp.key("c", "KeyC", true, {metaKey: true});
missingUp.key("Meta", "MetaLeft", false);
assert.deepEqual(missingUp.codes(), ["+ControlLeft", "+KeyC", "-KeyC", "-ControlLeft"]);

const win = keyboard("Windows", "macOS", true);
win.key("Meta", "MetaLeft", true, {metaKey: true});
win.key("l", "KeyL", true, {metaKey: true});
win.key("l", "KeyL", false, {metaKey: true});
win.key("Meta", "MetaLeft", false);
assert.deepEqual(win.codes(), ["+MetaLeft", "+KeyL", "-KeyL", "-MetaLeft"]);

// Settings and the control toolbar share an optimistic toggle and one serial
// save queue. Reads started before a click cannot overwrite a confirmed write.
const saveSource = excerpt("    function readShortcutPreference(", "    function applySettings(") +
  excerpt("    async function saveShortcutPreference(", '    $("settingTranslateShortcuts").addEventListener');
function preferenceHarness(replies) {
  const notices = [];
  const changes = [];
  const state = {savedShortcutPreference: true, shortcutSaveRevision: 0, shortcutSavePending: false,
    settingsSaveQueue: Promise.resolve(), displayed: true};
  const context = vm.createContext({state, setRemoteStatus() {}, showToast: text => notices.push(text),
    applyShortcutPreference: value => { changes.push(value); state.displayed = value; },
    fetch: async () => {
      const [status, data] = replies.shift();
      return {status, ok: status >= 200 && status < 300, json: async () => data};
    }});
  new vm.Script(saveSource).runInContext(context);
  return {state, changes, notices, save: context.saveShortcutPreference, read: context.readShortcutPreference};
}
const savedOff = [200, {ok: true, settings: {translate_shortcuts: false}}];
const diskError = [500, {ok: false, error: "磁盘空间不足"}];
{
  const h = preferenceHarness([savedOff, diskError]);
  const earlier = h.save(false);
  const latest = h.save(true);
  await Promise.all([earlier, latest]);
  assert.equal(h.state.displayed, false);
  assert.equal(h.state.savedShortcutPreference, false);
  assert.deepEqual(h.notices, ["快捷键转换未保存：磁盘空间不足"]);
  h.read(true, 0);
  assert.equal(h.state.displayed, false, "stale reads cannot overwrite the last saved state");
}
{
  const h = preferenceHarness([diskError, [200, {settings: {translate_shortcuts: true}}]]);
  await Promise.all([h.save(false), h.save(true)]);
  assert.deepEqual(h.changes, [false, true], "a failed older write should not roll back a later click");
  assert.deepEqual(h.notices, []);
}
{
  const h = preferenceHarness([diskError]);
  h.read(false, 0);
  await h.save(true);
  assert.equal(h.state.displayed, false, "restore the setting read from disk, including an existing false setting");
  assert.equal(h.state.shortcutSavePending, false);
}
console.log("SHORTCUT_TRANSLATION_RUNTIME_TESTS_OK");
