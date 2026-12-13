import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace

from marker_core import (
    _riff_chunks,
    alignment_to_markers,
    format_time,
    write_marked_wav,
    write_sidecars,
)


class MarkerCoreTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.source = self.root / "source.wav"
        with wave.open(str(self.source), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(48000)
            handle.writeframes(b"\0\0" * 48000)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_alignment_to_markers(self):
        words = [
            SimpleNamespace(word="First", start=0.1, end=0.3, probability=0.9),
            SimpleNamespace(word=" sentence.", start=0.3, end=0.6, probability=0.8),
            SimpleNamespace(word="Second", start=1.0, end=1.2, probability=0.7),
            SimpleNamespace(word=" sentence!", start=1.2, end=1.5, probability=0.6),
        ]
        result = SimpleNamespace(segments=[SimpleNamespace(words=words)])
        markers = alignment_to_markers(result)
        self.assertEqual(len(markers), 2)
        self.assertEqual(markers[0].time, 0.0)
        self.assertEqual(markers[1].time, 0.5)
        self.assertEqual(markers[1].text, "Second sentence!")
        self.assertEqual(format_time(1.5), "00:00:01.500")

    def test_wav_audio_and_markers(self):
        markers = alignment_to_markers(SimpleNamespace(segments=[SimpleNamespace(words=[
            SimpleNamespace(word="Test.", start=0.75, end=1.0, probability=1.0),
        ])]))
        destination = self.root / "marked.wav"
        write_marked_wav(self.source, destination, markers)
        write_sidecars(destination, markers, self.source, self.root / "source.txt", "en", "tiny")

        source_chunks, _ = _riff_chunks(self.source.read_bytes())
        marked_chunks, _ = _riff_chunks(destination.read_bytes())
        source_data = next(data for name, data in source_chunks if name == b"data")
        marked_data = next(data for name, data in marked_chunks if name == b"data")
        self.assertEqual(source_data, marked_data)

        cue = next(data for name, data in marked_chunks if name == b"cue ")
        self.assertEqual(struct.unpack_from("<I", cue, 0)[0], 1)
        self.assertEqual(struct.unpack_from("<I", cue, 8)[0], 12000)
        self.assertTrue(any(name == b"_PMX" for name, _ in marked_chunks))

        report = json.loads(destination.with_suffix(".markers.json").read_text(encoding="utf-8"))
        self.assertEqual(report["marker_count"], 1)
        self.assertEqual(report["markers"][0]["time"], 0.25)
        self.assertEqual(report["markers"][0]["language"] if "language" in report["markers"][0] else report["language"], "en")


if __name__ == "__main__":
    unittest.main()
