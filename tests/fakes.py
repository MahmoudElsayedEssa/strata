import re


class FakeDevice:
    def __init__(self, settings=None, refuse=(), answers=None):
        self.settings = dict(settings or {})
        self.refuse = set(refuse)
        self.answers = dict(answers or {})
        self.log = []
        self.before = {}

    def on(self, command, action):
        self.before[command] = action

    def shell(self, command, timeout=30):
        self.log.append(command)
        if command in self.before:
            self.before[command]()
        if command in self.answers:
            return self.answers[command]
        get = re.fullmatch(r"settings get (\w+) (\S+)", command)
        if get:
            return self.settings.get(f"{get.group(1)} {get.group(2)}", "null")
        put = re.fullmatch(r"settings put (\w+) (\S+) (\S+)", command)
        if put:
            key = f"{put.group(1)} {put.group(2)}"
            if key not in self.refuse:
                self.settings[key] = put.group(3)
            return ""
        return ""
