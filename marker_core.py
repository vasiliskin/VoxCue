from __future__ import annotations

import csv
import json
import re
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable
from xml.sax.saxutils import escape


TERMINAL_PUNCTUATION = re.compile(r'[.!?…]+[\"\'”’)\]]*$')
MARKER_LEAD_SECONDS = 0.5


@dataclass(frozen=True)
class SentenceMarker:
    index: int
    time: float
    end: float
    text: str
    confidence: float


def format_time(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02}.{milliseconds:03}"


def alignment_to_markers(result) -> list[SentenceMarker]:
    """Convert stable-ts word alignment into one marker per sentence."""
    groups: list[list] = []
    current: list = []

    for segment in result.segments:
        for word in segment.words or []:
            current.append(word)
            if TERMINAL_PUNCTUATION.search(word.word.strip()):
                groups.append(current)
                current = []
    if current:
        groups.append(current)

    markers: list[SentenceMarker] = []
    for group in groups:
        timed = [w for w in group if w.start is not None and w.end is not None]
        if not timed:
            continue
        text = "".join(w.word for w in group).strip()
        probabilities = [w.probability for w in timed if w.probability is not None]
        confidence = sum(probabilities) / len(probabilities) if probabilities else 0.0
        markers.append(SentenceMarker(
            index=len(markers) + 1,
            time=max(0.0, float(timed[0].start) - MARKER_LEAD_SECONDS),
            end=max(float(timed[0].start), float(timed[-1].end)),
            text=text,
            confidence=round(confidence, 4),
        ))

    if not markers:
        raise ValueError("Не удалось получить ни одного предложения с таймкодами.")
    return markers


def _riff_chunks(raw: bytes) -> tuple[list[tuple[bytes, bytes]], bytes]:
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("Поддерживаются только WAV-файлы формата RIFF/WAVE.")
    declared_end = 8 + struct.unpack_from("<I", raw, 4)[0]
    if declared_end > len(raw):
        raise ValueError("WAV-файл повреждён: неверный размер RIFF-контейнера.")

    chunks: list[tuple[bytes, bytes]] = []
    offset = 12
    while offset + 8 <= declared_end:
        chunk_id = raw[offset:offset + 4]
        size = struct.unpack_from("<I", raw, offset + 4)[0]
        payload_start = offset + 8
        payload_end = payload_start + size
        if payload_end > declared_end:
            raise ValueError("WAV-файл повреждён: неверный размер одного из блоков.")
        chunks.append((chunk_id, raw[payload_start:payload_end]))
        offset = payload_end + (size & 1)
    return chunks, raw[declared_end:]


def _chunk(chunk_id: bytes, payload: bytes) -> bytes:
    return chunk_id + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")


def _xmp_packet(markers: Iterable[SentenceMarker], sample_rate: int) -> bytes:
    items = []
    for marker in markers:
        sample = round(marker.time * sample_rate)
        name = f"{marker.index:03d}"
        items.append(f'''              <rdf:li rdf:parseType="Resource">
                <xmpDM:startTime>{sample}</xmpDM:startTime>
                <xmpDM:name>{escape(name)}</xmpDM:name>
                <xmpDM:comment>{escape(marker.text)}</xmpDM:comment>
                <xmpDM:type>Cue</xmpDM:type>
              </rdf:li>''')

    packet = f'''<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="WAV Sentence Marker 0.1">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description rdf:about=""
      xmlns:dc="http://purl.org/dc/elements/1.1/"
      xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/"
      dc:format="audio/x-wav">
      <xmpDM:Tracks>
        <rdf:Bag>
          <rdf:li rdf:parseType="Resource">
            <xmpDM:trackName>CuePoint Markers</xmpDM:trackName>
            <xmpDM:trackType>Cue</xmpDM:trackType>
            <xmpDM:frameRate>f{sample_rate}</xmpDM:frameRate>
            <xmpDM:markers>
              <rdf:Seq>
{chr(10).join(items)}
              </rdf:Seq>
            </xmpDM:markers>
          </rdf:li>
        </rdf:Bag>
      </xmpDM:Tracks>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>'''
    return packet.encode("utf-8")


def _cue_payload(markers: Iterable[SentenceMarker], sample_rate: int) -> bytes:
    marker_list = list(markers)
    payload = [struct.pack("<I", len(marker_list))]
    for marker in marker_list:
        sample = round(marker.time * sample_rate)
        payload.append(struct.pack(
            "<II4sIII", marker.index, sample, b"data", 0, 0, sample
        ))
    return b"".join(payload)


def _adtl_payload(markers: Iterable[SentenceMarker]) -> bytes:
    labels = []
    for marker in markers:
        short_text = marker.text if len(marker.text) <= 80 else marker.text[:77] + "..."
        label = f"{marker.index:03d} | {short_text}".encode("utf-8") + b"\0"
        labl = struct.pack("<I", marker.index) + label
        labels.append(_chunk(b"labl", labl))
    return b"adtl" + b"".join(labels)


def write_marked_wav(source: Path, destination: Path, markers: list[SentenceMarker]) -> None:
    """Copy WAV audio and replace cue/XMP marker chunks; audio bytes stay untouched."""
    raw = source.read_bytes()
    chunks, trailing = _riff_chunks(raw)
    fmt = next((payload for chunk_id, payload in chunks if chunk_id == b"fmt "), None)
    if fmt is None or len(fmt) < 8:
        raise ValueError("В WAV-файле отсутствует корректный блок fmt.")
    if not any(chunk_id == b"data" for chunk_id, _ in chunks):
        raise ValueError("В WAV-файле отсутствуют звуковые данные.")

    sample_rate = struct.unpack_from("<I", fmt, 4)[0]
    if not sample_rate:
        raise ValueError("Не удалось определить частоту дискретизации WAV.")

    kept = [
        (chunk_id, payload) for chunk_id, payload in chunks
        if chunk_id not in {b"_PMX", b"cue "}
        and not (chunk_id == b"LIST" and payload[:4] == b"adtl")
    ]
    kept.extend([
        (b"cue ", _cue_payload(markers, sample_rate)),
        (b"LIST", _adtl_payload(markers)),
        (b"_PMX", _xmp_packet(markers, sample_rate)),
    ])
    body = b"WAVE" + b"".join(_chunk(chunk_id, payload) for chunk_id, payload in kept)
    if len(body) > 0xFFFFFFFF:
        raise ValueError("Файл больше 4 ГБ требует RF64; эта версия поддерживает только RIFF.")
    destination.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body + trailing)


def write_sidecars(destination: Path, markers: list[SentenceMarker], source: Path, text_path: Path,
                   language: str, model: str) -> tuple[Path, Path, Path]:
    json_path = destination.with_suffix(".markers.json")
    csv_path = destination.with_suffix(".markers.csv")
    jsx_path = destination.with_suffix(".jsx")

    payload = {
        "source_audio": str(source),
        "source_text": str(text_path),
        "language": language,
        "model": model,
        "marker_count": len(markers),
        "markers": [
            {**asdict(marker), "timecode": format_time(marker.time)}
            for marker in markers
        ],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["Номер", "Секунды", "Таймкод", "Конец", "Уверенность", "Текст"])
        for marker in markers:
            writer.writerow([
                marker.index, f"{marker.time:.3f}", format_time(marker.time),
                f"{marker.end:.3f}", f"{marker.confidence:.4f}", marker.text,
            ])

    jsx_markers = [
        {"time": marker.time, "name": f"{marker.index:03d}", "text": marker.text}
        for marker in markers
    ]
    jsx = f'''// WAV Sentence Marker — маркеры композиции After Effects
(function () {{
    var comp = app.project.activeItem;
    if (!comp || !(comp instanceof CompItem)) {{
        alert("Откройте или создайте композицию, затем запустите скрипт снова.");
        return;
    }}
    var markers = {json.dumps(jsx_markers, ensure_ascii=False)};
    app.beginUndoGroup("Добавить маркеры предложений");
    for (var i = 0; i < markers.length; i++) {{
        var item = markers[i];
        comp.markerProperty.setValueAtTime(
            Number(item.time),
            new MarkerValue(item.name + " | " + item.text)
        );
    }}
    app.endUndoGroup();
    alert("Добавлено маркеров: " + markers.length);
}})();
'''
    jsx_path.write_text(jsx, encoding="utf-8-sig")
    return json_path, csv_path, jsx_path
