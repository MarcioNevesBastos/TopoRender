"""Single render slot. FIFO within each priority, latest preview per tab."""
import threading
from contextlib import contextmanager
from time import monotonic


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, key, preview, client):
        self.key = key
        self.preview = preview
        self.client = client
        self.cancelled = False
        self.status = {"stage": "Na fila", "percent": 0}
        self.started = None

    def checkpoint(self, index):
        if self.cancelled:
            raise Cancelled("Cancelado")
        labels = ("Terreno", "Geometria", "Luz", "Materiais", "Nuvens", "Codificação", "Finalizando")
        self.started = self.started or monotonic()
        elapsed = monotonic() - self.started
        eta = round(elapsed * (6 - index) / index) if index >= 2 and elapsed > 2 else None
        self.status = dict(stage=labels[index], percent=index * 100 // 6, eta=eta)


class Queue:
    def __init__(self):
        self.jobs = {}
        self.active = None
        self.condition = threading.Condition()

    def cancel(self, key):
        with self.condition:
            if key in self.jobs:
                self.jobs[key].cancelled = True
                self.condition.notify_all()

    def _register(self, job):
        if job.key in self.jobs or len(self.jobs) >= 32:
            raise ValueError("Fila cheia ou identificador repetido")
        if job.preview and job.client:
            for other in self.jobs.values():
                if other.preview and other.client == job.client:
                    other.cancelled = True
        self.jobs[job.key] = job
        self.condition.notify_all()

    def _ready(self, job):
        if job.cancelled:
            raise Cancelled("Cancelado")
        return self.active is None and min(self.jobs.values(), key=lambda j: j.preview) is job

    @contextmanager
    def slot(self, job):
        with self.condition:
            self._register(job)
        try:
            with self.condition:
                self.condition.wait_for(lambda: self._ready(job))
                self.active = job
            yield job
        finally:
            with self.condition:
                del self.jobs[job.key]
                if self.active is job:
                    self.active = None
                self.condition.notify_all()
