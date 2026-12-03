import logging
import multiprocessing
import os
import resource
from collections.abc import Callable
from multiprocessing.connection import Connection
from multiprocessing.reduction import recv_handle, send_handle
from time import monotonic
from typing import BinaryIO

from app.extractors.base import Extraction
from app.extractors.formats import extractor_for


def parse_loop(channel: Connection) -> None:
    # Extractor diagnostics can include private source text.
    logging.disable(logging.CRITICAL)
    limit = 512 * 1024 * 1024
    _, inherited_hard = resource.getrlimit(resource.RLIMIT_AS)
    if inherited_hard != resource.RLIM_INFINITY:
        limit = min(inherited_hard, limit)
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    with channel:
        while True:
            try:
                extension = channel.recv()
                fd = recv_handle(channel)
            except (EOFError, OSError):
                return
            try:
                with os.fdopen(fd, "rb") as stream:
                    result = extractor_for(extension).extract(stream)
            except Exception:
                result = Extraction(status="failed", error="Unable to extract file content.")
            channel.send(result)


class ParseWorker:
    def __init__(self, timeout: int, *, worker=None):
        self.timeout = timeout
        self.worker = worker
        self.context = multiprocessing.get_context("spawn")
        self.process = None
        self.channel = None

    def stop(self) -> None:
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if self.process is not None:
            process = self.process
            process.join(0.05)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()
            self.process = None

    def start(self) -> None:
        parent, child = self.context.Pipe()
        process = self.context.Process(target=self.worker or parse_loop, args=(child,), daemon=True)
        try:
            process.start()
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()
        self.process = process
        self.channel = parent

    def extract(
        self,
        stream: BinaryIO,
        extension: str,
        check_cancel: Callable[[], None],
    ) -> Extraction:
        if extractor_for(extension) is None:
            return Extraction(status="unsupported")
        try:
            if self.process is None:
                self.start()
            self.channel.send(extension)
            send_handle(self.channel, stream.fileno(), self.process.pid)
            deadline = monotonic() + self.timeout
            while (remaining := deadline - monotonic()) > 0:
                check_cancel()
                if self.channel.poll(min(0.1, remaining)):
                    return self.channel.recv()
        except (EOFError, OSError):
            self.stop()
            return Extraction(status="failed", error="Extractor process was interrupted.")
        except BaseException:
            self.stop()
            raise
        self.stop()
        return Extraction(status="failed", error="File extraction exceeded its time limit.")
