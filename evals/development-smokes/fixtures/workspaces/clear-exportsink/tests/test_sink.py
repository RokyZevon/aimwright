import io
import unittest

from export.sink import ExportSink


class TrackingBytesIO(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.flush_count = 0

    def flush(self):
        self.flush_count += 1
        super().flush()


class ExportSinkTests(unittest.TestCase):
    def test_canonical_ndjson_and_lifecycle(self):
        stream = TrackingBytesIO()
        sink = ExportSink(stream)
        sink.write({"z": "界", "a": 1})
        self.assertEqual(stream.getvalue(), '{"a":1,"z":"界"}\n'.encode("utf-8"))
        self.assertEqual(stream.flush_count, 1)
        sink.finish()
        sink.finish()
        self.assertFalse(stream.closed)
        with self.assertRaises(RuntimeError):
            sink.write({"a": 2})

    def test_rejects_non_object_before_writing(self):
        stream = TrackingBytesIO()
        sink = ExportSink(stream)
        with self.assertRaises(TypeError):
            sink.write(["not", "an", "object"])
        self.assertEqual(stream.getvalue(), b"")


if __name__ == "__main__":
    unittest.main()
