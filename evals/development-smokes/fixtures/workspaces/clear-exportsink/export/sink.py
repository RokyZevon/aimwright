class ExportSink:
    def __init__(self, stream):
        self._stream = stream

    def write(self, record):
        raise NotImplementedError

    def finish(self):
        raise NotImplementedError
