#!/usr/bin/env python3
"""Walks through whole live calls on an emulator (docs/LIVE-CALL.md, "Android"):
no model, no microphone, no loudspeaker, no payment. `ios/scripts/call_server.js`
is the server and the transcription, and the app plays sound files as the person.

  node ios/scripts/call_server.js <folder> 5092 &
  android/scripts/call_walk.py --folder <folder> --shots <folder for pictures> \\
      [--serial emulator-5554] [--theme light] [--font 2.0] [--side] whole states last-words …

The emulator runs with `-no-audio` and has the debug build. The state of a call is
read from its notification, which every walk checks that way; the rest from the
screen. The first thing that is not as it should be ends a walk and is said; the
others go on. Not in CI.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.request
import xml.etree.ElementTree as ElementTree

APP = "org.loore.app"
ADB = os.path.join(os.environ.get("ANDROID_HOME", os.path.expanduser("~/Library/Android/sdk")), "platform-tools/adb")


class Wrong(Exception):
    pass


class Walk:
    def __init__(self, args):
        self.args = args
        self.origin = f"http://127.0.0.1:{args.port}"
        self.name = ""
        self.shots = 0
        self.places = {}

    # The phone

    def adb(self, *words, check=True, raw=False, timeout=60):
        done = subprocess.run([ADB, "-s", self.args.serial, *words], capture_output=True, timeout=timeout)
        if check and done.returncode:
            raise Wrong(f"adb {' '.join(words)[:120]}: {done.stderr.decode(errors='replace')[:300]}")
        return done.stdout if raw else done.stdout.decode(errors="replace")

    def shell(self, command, **more):
        return self.adb("shell", command, **more)

    def picture(self, name):
        self.shots += 1
        look = "-".join(filter(None, [self.args.theme, self.args.font and "large", self.args.side and "side"]))
        path = os.path.join(self.args.shots, f"{look}-{self.name}-{self.shots:02d}-{name}.png")
        with open(path, "wb") as file:
            file.write(self.adb("exec-out", "screencap", "-p", raw=True))

    def screen(self, tries=6):
        """What is on the screen: [{id, text, says, box, on}]."""
        for _ in range(tries):
            text = self.adb("exec-out", "uiautomator dump /dev/tty", check=False)
            end = text.rfind("</hierarchy>")
            if end > 0:
                root = ElementTree.fromstring(text[text.index("<?xml"):end + 12])
                return [
                    {"id": n.get("resource-id", "").split("/")[-1], "text": n.get("text", ""), "says": n.get("content-desc", ""),
                     "box": [int(x) for x in re.findall(r"\d+", n.get("bounds", ""))], "on": n.get("enabled") == "true"}
                    for n in root.iter("node")
                ]
        raise Wrong("the screen could not be read")

    def find(self, what, screen=None):
        for node in screen or self.screen():
            if what in (node["id"], node["text"], node["says"]) and len(node["box"]) == 4:
                return node
        return None

    def tap(self, what, wait=20):
        """A button of the call stays where it is, so its place is looked up once."""
        if what not in self.places:
            node = self.until(f"{what} is on the screen", lambda: self.find(what), wait)
            left, top, right, bottom = node["box"]
            place = ((left + right) // 2, (top + bottom) // 2)
            if what.startswith("call."):
                self.places[what] = place
        else:
            place = self.places[what]
        self.shell(f"input tap {place[0]} {place[1]}")

    def until(self, what, is_true, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            found = is_true()
            if found:
                return found
            time.sleep(0.15)
        self.picture("failed")
        raise Wrong(f"not in {seconds} s: {what} (the call says {self.state()!r})")

    def expect(self, what, is_true):
        if not is_true:
            self.picture("failed")
            raise Wrong(what)

    # The call's notification

    def card(self):
        """(state, [buttons]) of the call's notification, or None."""
        said = self.shell("dumpsys notification --noredact")
        for record in said.split("NotificationRecord(")[1:]:
            if f"pkg={APP} " in record[:300] and "channel=live-call" in record:
                word = re.search(r"android\.text=String \((.*?)\)\n", record)
                return (word.group(1) if word else "", re.findall(r'\[\d+\] "([^"]+)" ->', record))
        return None

    def state(self):
        card = self.card()
        return card[0] if card else None

    def says(self, *words, seconds=20):
        self.until(f"the call says {' or '.join(words)}", lambda: self.state() in words, seconds)

    # The server

    def server(self, mode=None):
        data = None if mode is None else json.dumps(mode).encode()
        with urllib.request.urlopen(urllib.request.Request(self.origin + "/test", data=data), timeout=10) as answer:
            return json.load(answer)

    def happened(self, what, since=0):
        return [e for e in self.server()["events"][since:] if e["what"] == what]

    def fresh(self, liveCall=True, **more):  # noqa: N803 - the server's name
        """The app from its start, signed in, on the Voice screen (or a route)."""
        self.server({"down": False, "start": None, "turn": None, "signedOut": False, "aiUsage": "chat", "firstWord": 900,
                     "liveCall": liveCall, "startTakes": 0})
        self.since = len(self.server()["events"])
        self.places = {}
        self.shell(f"am force-stop {APP}")
        self.shell(f"run-as {APP} sh -c 'mkdir -p no_backup && touch no_backup/debug-launch-options'")
        extras = {
            "environment": "local", "localBackend": self.origin, "sessionCookie": "ines", "route": "/voice",
            "theme": self.args.theme, "skipUpdates": "true", "callSound": os.path.basename(self.args.folder), **more,
        }
        words = " ".join(f"--es loore.{name} '{value}'" for name, value in extras.items() if value)
        self.shell(f"am start -W -n {APP}/.MainActivity {words}")

    def start(self):
        self.tap("voice.startCall", 40)

    # The walks

    def whole(self):
        """The whole conversation: the first explanation, every state, End, the thread, the Log."""
        self.shell(f"pm clear {APP}")
        self.prepare()
        self.fresh()
        self.until("Start a call on the Voice screen", lambda: self.find("voice.startCall"), 40)
        self.picture("voice")
        self.start()
        self.until("the first time a call is explained", lambda: self.find("call.start"))
        time.sleep(1)
        self.picture("before")
        self.tap("call.start")
        self.says("Listening")
        time.sleep(0.3)
        self.picture("listening")
        seen, last = 0, None
        end = time.time() + 260
        while time.time() < end:
            now = self.state()
            if now != last:
                last, seen = now, seen + 1
                time.sleep(1.8)
                if seen <= 14:
                    self.picture((self.state() or "none").lower())
            turns = self.happened("turn", self.since)
            if turns and turns[-1]["text"].endswith("the spring.") and now == "Speaking":
                break
            time.sleep(0.2)
        else:
            raise Wrong("the conversation did not come to its end")
        self.says("Listening", seconds=40)
        time.sleep(1)
        self.expect("they interrupted Loore", self.happened("stop", self.since))
        self.tap("call.end")
        self.until("the thread opens", lambda: self.find("thread.focal"), 20)
        time.sleep(1)
        self.picture("thread")
        self.until("the recordings are sent", lambda: self.happened("recording", self.since), 20)
        self.until("the notification is gone", lambda: self.card() is None, 20)
        self.expect("no wrong address", not [e for e in self.happened("not found", self.since) if "call" in e["path"]])
        self.tap("tab.log")
        time.sleep(2)
        self.picture("log")
        # What both said, as the phone would have played it: to compare with the files.
        name = os.path.basename(self.args.folder)
        with open(os.path.join(self.args.folder, "call.wav"), "wb") as file:
            file.write(self.adb("exec-out", f"run-as {APP} cat files/debug-audio/{name}/call.wav", raw=True))

    def states(self):
        """Mute, the places, a phone call, a lost connection, another app, the phone on its side."""
        self.fresh()
        self.start()
        self.says("Listening", seconds=30)
        self.until("words", lambda: self.find("call.words"), 30)
        time.sleep(2)
        self.picture("words")
        self.server({"firstWord": 5000})
        self.says("Thinking", seconds=60)
        self.picture("thinking")
        self.server({"firstWord": 900})
        self.says("Speaking", seconds=20)
        time.sleep(1)
        self.picture("speaking")

        self.tap("call.mute")
        time.sleep(1)
        self.picture("muted-while-Loore-speaks")
        self.until("Unmute on the card", lambda: (self.card() or ("", []))[1] == ["Unmute", "End"])
        self.tap("call.mute")
        self.until("Mute on the card", lambda: (self.card() or ("", []))[1] == ["Mute", "End"])

        if self.find("call.place")["on"]:
            self.tap("call.place")
            time.sleep(1)
            self.picture("places")
            self.tap("Phone")  # the menu is a window of its own, without the app's ids
            self.until("the sound at the ear", lambda: self.find("Sound: Phone"))
        else:
            print("states: this device has only a loudspeaker, the place's button is pale", flush=True)

        self.adb("emu", "gsm", "call", "5551234")
        time.sleep(3)
        self.picture("it-rings")
        self.expect("while it rings the call goes on", self.state() != "No microphone")
        self.adb("emu", "gsm", "accept", "5551234")
        self.says("No microphone")
        self.expect("Continue on the card", self.card()[1] == ["Continue", "End"])
        self.shell(f"am start -n {APP}/.MainActivity")
        time.sleep(2)
        self.picture("held")
        self.adb("emu", "gsm", "cancel", "5551234")
        self.until("it goes on by itself", lambda: self.state() not in ("No microphone", None))
        self.shell(f"am start -n {APP}/.MainActivity")
        time.sleep(1.5)
        self.picture("goes-on")

        self.server({"down": True})
        self.says("Reconnecting")
        time.sleep(1)
        self.picture("reconnecting")
        self.server({"down": False})
        self.until("it is back", lambda: self.state() not in ("Reconnecting", None), 40)
        self.picture("back")

        self.shell("input keyevent KEYCODE_HOME")
        time.sleep(4)
        self.expect("the call goes on behind another app", self.state() is not None)
        self.shell(f"am start -n {APP}/.MainActivity")
        time.sleep(1.5)
        if not self.args.side:
            self.shell("settings put system user_rotation 1")
            time.sleep(3)
            self.picture("on-its-side")
            self.expect("turned on its side the call goes on", self.state() is not None)
            self.shell("settings put system user_rotation 0")
            time.sleep(2)
        self.shell("input keyevent KEYCODE_BACK")
        time.sleep(1)
        self.expect("Back does nothing in a call", self.find("call.end"))
        self.tap("call.mute")
        self.says("Muted", seconds=40)
        self.picture("muted")
        self.tap("call.end")
        self.until("the thread opens", lambda: self.find("thread.focal"), 20)

    def last_words(self):
        """The connection is gone when the call ends: the words stand on the screen until they are saved."""
        self.fresh()
        self.start()
        self.until("words", lambda: self.find("call.words"), 40)
        time.sleep(2)
        self.server({"down": True})
        time.sleep(1)
        self.tap("call.end")
        time.sleep(0.4)
        self.picture("ending")
        self.until("the words that are not saved", lambda: self.find("call.unsaved"), 30)
        self.picture("not-saved-yet")
        self.expect("it still tries", not self.find("call.startAgain"))
        self.server({"down": False})
        self.until("saved, and the thread opens", lambda: self.find("thread.focal"), 40)
        self.picture("saved")
        self.expect("the server has the end", self.happened("end", self.since))

    def refusals(self):
        """Why a call does not start; and the sign-in that ends during one."""
        self.fresh()
        for reason in ("none", "hour", "limit", "thread"):
            self.until("the Voice screen", lambda: self.find("voice.startCall"), 40)
            self.server({"start": reason})
            self.start()
            self.until(reason, lambda: self.find("call.problem"))
            time.sleep(0.5)
            self.picture(f"refused-{reason}")
            self.expect("it can be tried again", self.find("call.start")["on"])
            self.shell("input keyevent KEYCODE_BACK")
        self.until("the Voice screen", lambda: self.find("voice.startCall"))
        self.server({"start": None, "down": True})
        self.start()
        self.until("no connection", lambda: self.find("call.problem"), 30)
        self.picture("refused-no-connection")
        self.server({"down": False})
        self.tap("call.start")
        self.says("Listening", seconds=30)
        self.until("words", lambda: self.find("call.words"), 40)
        time.sleep(3)
        self.server({"signedOut": True})
        self.until("the sign-in is over", lambda: self.find("call.why"), 60)
        time.sleep(0.5)
        self.picture("signed-out")
        self.expect("what they said last can be copied", self.find("call.unsaved") or self.find("call.signIn"))
        self.tap("call.signIn")
        self.until("the sign-in screen", lambda: not self.find("call.why"))
        time.sleep(1.5)
        self.picture("sign-in")

    def lock_screen(self):
        """The screen goes off: the call goes on, and the card works on the locked phone (it asks for a PIN)."""
        self.shell("locksettings set-disabled false; locksettings set-pin 1234; settings put secure lock_screen_lock_after_timeout 0")
        try:
            self.locked()
        finally:
            self.shell("locksettings clear --old 1234; locksettings set-disabled true", check=False)

    def is_locked(self):
        return "mDreamingLockscreen=true" in self.shell("dumpsys window") or self.find("lockscreen_clock_view") is not None

    def locked(self):
        self.fresh()
        self.start()
        self.until("words", lambda: self.find("call.words"), 40)
        self.shell("input keyevent KEYCODE_SLEEP")
        before = len(self.happened("understood", self.since))
        time.sleep(1)
        self.until("what they say is understood with the screen off",
                   lambda: len(self.happened("understood", self.since)) > before, 60)
        self.shell("input keyevent KEYCODE_WAKEUP")
        time.sleep(2)
        self.expect("the phone is locked", self.is_locked())
        self.picture("lock-screen")
        self.places = {}
        self.tap("Mute", 15)
        self.until("Unmute on the locked phone", lambda: (self.card() or ("", []))[1] == ["Unmute", "End"], 15)
        time.sleep(1)
        self.picture("lock-screen-muted")
        self.tap("End", 15)
        self.until("the notification goes with the call", lambda: self.card() is None, 30)
        self.picture("lock-screen-after")
        self.expect("the phone is still locked", self.is_locked())
        self.shell("wm dismiss-keyguard")
        time.sleep(2)
        self.shell("input text 1234; input keyevent KEYCODE_ENTER")
        self.until("the thread is open", lambda: self.find("thread.focal"), 20)

    def swipe(self, picture=None):
        """Loore is swiped away from Recents."""
        self.shell("input keyevent KEYCODE_APP_SWITCH")
        time.sleep(2)
        size = [int(x) for x in re.findall(r"\d+", self.shell("wm size"))[-2:]]
        if picture:
            self.picture(picture)
        self.shell(f"input swipe {size[0] // 2} {size[1] // 2} {size[0] // 2} 0 200")

    def swiped_away(self):
        """The app is swiped away from Recents: the call ends, and what was said last is sent."""
        self.fresh()
        self.start()
        self.until("words", lambda: self.find("call.words"), 40)
        time.sleep(2)
        self.swipe("recents")
        self.until("the server has the end", lambda: self.happened("end", self.since) or self.happened("turn", self.since), 30)
        self.until("the notification is gone", lambda: self.card() is None, 60)

    def saved(self):
        """The words the server has got, each time they came."""
        return [e["text"] for e in self.server()["events"][self.since:] if e["what"] in ("turn", "end") and e.get("text")]

    def swiped_offline(self):
        """
        Swiped away without a connection: "Ending" stays until the words are saved. And swiped
        away after "End", when the connection has just come back: they are saved once.
        """
        for is_ended in (False, True):
            self.fresh()
            self.start()
            self.until("words", lambda: self.find("call.words"), 40)
            time.sleep(1.5)
            self.server({"down": True})
            time.sleep(0.5)
            if is_ended:
                self.tap("call.end")
                self.until("the words that are not saved", lambda: self.find("call.unsaved"), 30)
                time.sleep(13)  # the next try is up to twenty seconds away
                self.server({"down": False})
            self.swipe()
            if not is_ended:
                time.sleep(8)
                self.expect("the notification stays with Ending", self.card() == ("Ending", []))
                self.expect("nothing has arrived", not self.saved())
                self.shell("cmd statusbar expand-notifications")
                time.sleep(1.5)
                self.picture("swiped-without-a-connection")
                self.shell("cmd statusbar collapse")
                self.server({"down": False})
            self.until("the notification goes when they are saved", lambda: self.card() is None, 40)
            time.sleep(10)
            self.expect(f"saved once, not {self.saved()}", len(self.saved()) == 1)

    def blocked_microphone(self):
        """The phone's own switch for the microphone (Quick Settings) is off when the call starts."""
        self.fresh(callSound=None)
        self.until("the Voice screen", lambda: self.find("voice.startCall"), 40)
        self.shell("cmd sensor_privacy enable 0 microphone")
        try:
            self.start()
            self.says("No microphone")
            if not self.find("call.state"):  # Android's own question lies over the page
                self.picture("android-asks")
                self.shell("input keyevent KEYCODE_BACK")
            self.until("the page says so", lambda: self.find("No microphone") and self.find("call.explanation"))
            time.sleep(1)
            self.picture("no-microphone-from-the-start")
        finally:
            self.shell("cmd sensor_privacy disable 0 microphone")
        self.says("Listening")
        self.until("the page, too", lambda: self.find("Listening"))
        self.tap("call.end")
        self.until("the notification goes", lambda: self.card() is None, 30)

    def slow_start(self):
        """The server is slow: "Mute" and "End" on the notification while the call only starts."""
        def press(button):
            self.shell("cmd statusbar expand-notifications")
            time.sleep(1.5)
            self.picture(f"starting-{button.lower()}")
            self.places = {}
            self.tap(button)

        for button in ("Mute", "End"):
            self.fresh(callSound=None)
            self.until("the Voice screen", lambda: self.find("voice.startCall"), 40)
            self.server({"startTakes": 15_000})
            self.start()
            self.until("it starts", lambda: self.card() == ("Starting", ["Mute", "End"]))
            self.until("the microphone is on", self.is_recording, 10)
            press(button)
            self.until("the microphone is off", lambda: not self.is_recording(), 10)
            self.expect("before the server has answered", not self.happened("start", self.since))
            if button == "End":
                self.until("the notification goes", lambda: self.card() is None, 5)
                self.shell("cmd statusbar collapse")
                self.until("the Voice screen is back", lambda: self.find("voice.startCall"))
                self.until("the server answers", lambda: self.happened("start", self.since), 30)
                time.sleep(3)
                self.expect("the call doesn't begin", self.card() is None and not self.is_recording())
                self.picture("ended-while-it-started")
                continue
            self.expect("the card offers Unmute", self.card() == ("Starting", ["Unmute", "End"]))
            self.shell("cmd statusbar collapse")
            self.says("Muted", seconds=30)
            self.until("the page says so", lambda: self.find("Muted") and self.find("Unmute"))
            self.expect("the microphone is off", not self.is_recording())
            time.sleep(1)
            self.picture("begins-muted")
            self.tap("call.mute")
            self.says("Listening")
            self.until("the microphone is on again", self.is_recording, 10)
            self.tap("call.end")
            self.until("the notification goes", lambda: self.card() is None, 30)

    def next_call(self):
        """The last words of a call are not saved when its screen is left: they are saved while the next call is on."""
        self.fresh()
        self.start()
        self.until("words", lambda: self.find("call.words"), 40)
        time.sleep(2)
        self.server({"down": True})
        self.tap("call.end")
        self.until("the words that are not saved", lambda: self.find("call.unsaved"), 30)
        time.sleep(13)  # the next try is twenty seconds away
        self.shell("input keyevent KEYCODE_BACK")
        self.until("the Voice screen", lambda: self.find("voice.startCall"))
        self.server({"down": False})
        saved = len(self.happened("end", self.since) + self.happened("turn", self.since))
        self.start()
        self.says("Listening", seconds=30)
        self.until("the words are saved", lambda: len(self.happened("end", self.since) + self.happened("turn", self.since)) > saved, 40)
        time.sleep(3)
        self.picture("next-call")
        self.expect("the next call goes on", self.find("call.end") and self.state() not in ("Ending", None))
        self.tap("call.end")
        self.until("its own thread opens", lambda: self.find("thread.focal"), 30)

    def long_phone_call(self):
        """A phone call is taken while Loore speaks and lasts more than three minutes: the call ends."""
        self.fresh()
        self.start()
        self.says("Speaking", seconds=90)
        self.adb("emu", "gsm", "call", "5551234")
        time.sleep(3)
        self.adb("emu", "gsm", "accept", "5551234")
        self.says("No microphone")
        self.until("the call ends", lambda: self.card() is None, 230)
        self.adb("emu", "gsm", "cancel", "5551234")
        self.shell(f"am start -n {APP}/.MainActivity")
        self.until("why it ended", lambda: self.find("call.why"), 20)
        self.picture("held-too-long")

    def link(self):
        """A link to a call waits for its button; without live calls Voice opens."""
        self.fresh(route="/call?node=501")
        self.until("the call's screen", lambda: self.find("call.start"), 40)
        time.sleep(1)
        self.picture("link")
        self.expect("a link starts nothing", not self.happened("start", self.since))
        self.fresh(route="/call?node=501", liveCall=False)
        self.until("the Voice screen", lambda: self.find("voice.screen"), 40)
        time.sleep(1)
        self.picture("link-without-live-calls")
        self.expect("no call is offered", not self.find("call.start") and not self.find("voice.startCall"))

    def silence(self):
        """Nobody speaks for three minutes. The server's folder is one without clips."""
        self.fresh()
        self.start()
        self.says("Listening", seconds=30)
        time.sleep(15)
        self.picture("silence")
        self.until("the call ends", lambda: self.find("call.why"), 230)
        self.picture("silence-over")
        self.expect("nothing was said, so there is no thread", not self.find("call.openThread"))

    def real_sound(self):
        """Android's question, and the phone's own microphone and player (silent on this emulator)."""
        self.shell(f"pm revoke {APP} android.permission.RECORD_AUDIO", check=False)
        self.shell(f"pm clear {APP}")
        self.prepare(microphone=False)
        self.fresh(callSound=None)
        self.start()
        self.tap("call.start")
        time.sleep(2)
        self.picture("asks")
        screen = self.screen()
        allow = next((n for n in screen if n["id"].endswith("permission_allow_foreground_only_button")), None)
        self.expect("Android asks for the microphone", allow)
        self.tap(allow["id"])
        time.sleep(2)
        node = self.find("permission_allow_button")
        if node:
            self.picture("asks-for-notifications")
            self.tap("permission_allow_button")
        self.says("Listening", seconds=30)
        time.sleep(3)
        self.picture("real-sound")
        audio = self.shell("dumpsys audio")
        self.expect("the phone is in a call's mode", re.search(r"MODE_IN_COMMUNICATION", audio))
        self.expect("the microphone is open", self.is_recording())
        self.tap("call.mute")
        self.until("muted, the microphone is off", lambda: not self.is_recording(), 10)
        self.tap("call.mute")
        self.until("and on again", self.is_recording, 10)
        self.adb("emu", "gsm", "call", "5551234")
        time.sleep(3)
        self.expect("while it rings the call goes on", self.state() == "Listening" and self.is_recording())
        self.adb("emu", "gsm", "accept", "5551234")
        self.says("No microphone")
        time.sleep(2)
        self.adb("emu", "gsm", "cancel", "5551234")
        self.until("it goes on by itself", lambda: self.state() == "Listening" and self.is_recording(), 20)
        self.shell(f"am start -n {APP}/.MainActivity")
        self.tap("call.end")
        self.until("the microphone is off", lambda: not self.is_recording(), 10)
        time.sleep(2)
        self.expect("the phone's mode is given back", "Mode owner" not in self.shell("dumpsys audio") or not self.is_ours())
        self.picture("real-sound-over")

    def is_recording(self):
        """Android's own list of who uses the microphone."""
        ops = self.shell(f"cmd appops get {APP} RECORD_AUDIO", check=False)
        return "running" in ops.lower()

    def is_ours(self):
        audio = self.shell("dumpsys audio")
        mode = re.search(r"- Actual mode = (\w+)", audio) or re.search(r"mode: *(\w+)", audio)
        return bool(mode and mode.group(1) == "MODE_IN_COMMUNICATION")

    # Before the walks

    def prepare(self, microphone=True):
        """The app's rights and the sound files; nothing of the emulator reaches the computer but the stand-in server."""
        grants = ["ACCESS_LOCAL_NETWORK"] + (["RECORD_AUDIO", "POST_NOTIFICATIONS"] if microphone else [])
        for right in grants:
            self.shell(f"pm grant {APP} android.permission.{right}", check=False)
        folder = os.path.basename(self.args.folder)
        target = f"/data/local/tmp/{folder}"
        self.shell(f"rm -rf {target} && mkdir -p {target} && chmod 755 {target}")
        for name in sorted(os.listdir(self.args.folder)):
            if name.endswith(".wav") and name != "call.wav":
                self.adb("push", os.path.join(self.args.folder, name), f"{target}/{name}")
        self.shell(f"chmod -R a+rX {target}")
        self.shell(f"run-as {APP} sh -c 'rm -rf files/debug-audio/{folder}; mkdir -p files/debug-audio/{folder}'")
        self.shell(f"run-as {APP} sh -c 'cp {target}/*.wav files/debug-audio/{folder}/'", check=False)

    def set_up(self):
        self.adb("wait-for-device", timeout=300)
        self.until("the emulator is up", lambda: self.shell("getprop sys.boot_completed", check=False).strip() == "1", 300)
        self.adb("reverse", f"tcp:{self.args.port}", f"tcp:{self.args.port}")
        # A debug build without its launch extras would look for the computer's own local Loore.
        self.adb("root", check=False)
        time.sleep(2)
        self.adb("wait-for-device")
        self.shell("iptables -w 20 -C OUTPUT -d 10.0.2.2 -p tcp -j REJECT || iptables -w 20 -A OUTPUT -d 10.0.2.2 -p tcp -j REJECT")
        self.adb("reverse", f"tcp:{self.args.port}", f"tcp:{self.args.port}")
        self.shell(f"settings put system font_scale {self.args.font or 1.0}")
        self.shell("settings put system accelerometer_rotation 0")
        self.shell(f"settings put system user_rotation {1 if self.args.side else 0}")
        self.shell(f"cmd uimode night {'no' if self.args.theme == 'light' else 'yes'}")
        self.shell("settings put secure immersive_mode_confirmations confirmed")
        self.shell("settings put global hide_error_dialogs 1")  # "System UI isn't responding" while a slow computer starts it
        self.shell("svc power stayon true")
        self.shell("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard")
        self.prepare()

    def crashes(self):
        said = self.adb("logcat", "-d", "-b", "crash")
        return said if APP in said else ""

    def run(self, walks):
        self.set_up()
        wrong = 0
        for walk in walks:
            self.name, self.shots, began = walk, 0, time.time()
            self.adb("logcat", "-c", "-b", "crash", check=False)
            try:
                getattr(self, walk.replace("-", "_"))()
                crash = self.crashes()
                if crash:
                    raise Wrong("the app crashed:\n" + crash[:3000])
                print(f"{walk}: good, {time.time() - began:.0f} s", flush=True)
            except Exception as problem:  # noqa: BLE001 - said, and the next walk goes on
                wrong += 1
                print(f"{walk}: WRONG after {time.time() - began:.0f} s: {problem}", flush=True)
                if not isinstance(problem, Wrong):
                    traceback.print_exc()
                print(self.crashes()[:3000], flush=True)
                with open(os.path.join(self.args.shots, f"{walk}-server.json"), "w") as file:
                    json.dump(self.server(), file, indent=1)
            finally:
                self.adb("emu", "gsm", "cancel", "5551234", check=False)
                self.shell("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard", check=False)
                self.shell(f"am force-stop {APP}", check=False)
        return wrong


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("walks", nargs="+")
    parser.add_argument("--folder", required=True)
    parser.add_argument("--shots", required=True)
    parser.add_argument("--port", type=int, default=5092)
    parser.add_argument("--serial", default="emulator-5554")
    parser.add_argument("--theme", default="dark", choices=["dark", "light"])
    parser.add_argument("--font", default=None)
    parser.add_argument("--side", action="store_true")
    args = parser.parse_args()
    args.folder = os.path.abspath(args.folder)
    os.makedirs(args.shots, exist_ok=True)
    sys.exit(1 if Walk(args).run(args.walks) else 0)


if __name__ == "__main__":
    main()
