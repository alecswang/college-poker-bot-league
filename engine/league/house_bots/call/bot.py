from pokerbot import Bot, call, check, run
class CallBot(Bot):
    def act(self, s):
        return call() if s.to_call else check()
run(CallBot())
