"""Prepare a separate fast-start MP4 for Instagram, retaining encoded packets."""

from pathlib import Path
from tempfile import TemporaryDirectory
import av
from app.core.config import MEDIA


def prepare(name: str) -> Path:
    original = MEDIA / name
    if (
        not original.is_file()
        or original.is_symlink()
        or original.parent != MEDIA
        or original.suffix != ".mp4"
    ):
        raise ValueError("Invalid source")
    target = MEDIA / "reels" / name
    target.parent.mkdir(exist_ok=True)
    if target.is_file() and target.stat().st_mtime_ns >= original.stat().st_mtime_ns:
        return target
    with TemporaryDirectory(dir=target.parent) as folder:
        work = Path(folder) / "reel.mp4"
        with av.open(str(original), format="mov", options={"enable_drefs": "0"}) as src:
            video = src.streams.video[0]
            if video.codec_context.name not in ("h264", "hevc"):
                raise ValueError("Use H.264 or HEVC")
            if src.streams.audio and src.streams.audio[0].codec_context.name != "aac":
                raise ValueError("Use AAC audio")
            tracks = [video, *src.streams.audio[:1]]
            duration = src.duration
            with av.open(
                str(work),
                "w",
                format="mp4",
                options={"movflags": "+faststart", "use_editlist": "0"},
            ) as dst:
                mapping = {s.index: dst.add_stream_from_template(s) for s in tracks}
                for pkt in src.demux(*tracks):
                    if pkt.dts is None:
                        continue
                    pkt.stream = mapping[pkt.stream.index]
                    dst.mux(pkt)
        with av.open(str(work)) as result:
            if (
                len(result.streams) != len(tracks)
                or not result.duration
                or (duration and abs(duration - result.duration) > 250000)
                or next(result.decode(video=0), None) is None
            ):
                raise ValueError("Remux validation failed")
        work.replace(target)
    return target
