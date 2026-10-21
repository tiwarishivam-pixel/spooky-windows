"""
Runs a function on the Qt main thread from any background thread.

Qt widgets, QScreen.grabWindow and QPixmap may only be touched from the main
thread, but the response pipeline, hotkey listener and websocket all run on
their own threads. This is the bridge between them.
"""

import threading
from concurrent.futures import Future
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot


class MainThreadInvoker(QObject):
    _function_queued = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.main_thread_identifier = threading.get_ident()
        self._function_queued.connect(self._run_queued_function, Qt.ConnectionType.QueuedConnection)

    def run_later(self, function_to_run: Callable[[], Any]) -> None:
        """Fire-and-forget: queue the function on the main thread."""
        self._function_queued.emit((function_to_run, None))

    def run_and_wait(self, function_to_run: Callable[[], Any], timeout_seconds: float = 10.0) -> Any:
        """Run the function on the main thread and block until it returns its result."""
        if threading.get_ident() == self.main_thread_identifier:
            return function_to_run()
        result_future: Future = Future()
        self._function_queued.emit((function_to_run, result_future))
        return result_future.result(timeout=timeout_seconds)

    @Slot(object)
    def _run_queued_function(self, function_and_future: tuple) -> None:
        function_to_run, result_future = function_and_future
        try:
            function_result = function_to_run()
        except Exception as error:
            if result_future is None:
                raise
            result_future.set_exception(error)
            return
        if result_future is not None:
            result_future.set_result(function_result)
