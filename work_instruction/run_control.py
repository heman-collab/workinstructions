"""Cooperative controls: never interrupt a native owner halfway through a write."""
import threading

ACTIVE={'uploading','queued','running','pause_requested','paused','stopping','waiting_for_input'}

class RunStopped(BaseException):
    pass

class RunControl:
    def __init__(self, notify):
        self.condition=threading.Condition()
        self.notify=notify
        self.paused=False
        self.stopped=False
        self.finished=False
        self.waiting_owner=None
        self.answers=None

    def wait_for_answers(self, owner):
        with self.condition:
            if self.stopped:raise RunStopped()
            self.waiting_owner=owner
            self.notify('waiting_for_input')
            while self.answers is None and not self.stopped:self.condition.wait()
            if self.stopped:raise RunStopped()
            answers=self.answers;self.answers=None;self.waiting_owner=None
            self.notify('running')
        self.checkpoint()
        return answers

    def command(self, action):
        with self.condition:
            if self.finished:raise ValueError('This process has already finished.')
            if self.stopped:raise ValueError('Stop is already requested.')
            if self.waiting_owner and action in {'pause','resume'}:
                raise ValueError('This stage is waiting for answers. Submit answers to continue, or stop the run.')
            if action=='pause':self.paused=True;status='pause_requested'
            elif action=='resume':self.paused=False;status='running'
            elif action=='stop':self.stopped=True;self.paused=False;status='stopping'
            else:raise ValueError('Unknown process action.')
            self.notify(status)
            self.condition.notify_all()

    def checkpoint(self):
        with self.condition:
            if self.stopped:raise RunStopped()
            if self.paused:self.notify('paused')
            while self.paused and not self.stopped:self.condition.wait()
            if self.stopped:raise RunStopped()

    def finish(self, publish):
        # Linearize completion against pause/stop requests.
        self.checkpoint()
        with self.condition:
            if self.stopped:raise RunStopped()
            while self.paused and not self.stopped:
                self.notify('paused')
                self.condition.wait()
            if self.stopped:raise RunStopped()
            publish()
            self.finished=True
